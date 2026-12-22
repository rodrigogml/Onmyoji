"""Autorizações do catálogo Web de Google e Spotify pelo RPC local de Callbacks."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

from ..public_hosts.oauth import callback_origin
from ..rpc import RpcError, call
from ..supervisor import endpoint
from .configuration import McpConfiguration, ProfileCatalogError, profile_catalog_revision
from .oauth_broker import oauth_callback_urls
from .profile_oauth import ENDPOINTS


FIELDS = {"active": set(), "start": {"confirm", "callback_url"}, "status": {"session_id"},
          "cancel": {"confirm", "session_id"}}
CONSENT_FIELDS = {"client_id", "response_type", "redirect_uri", "scope", "state", "code_challenge_method", "code_challenge"}
STATES = ("creating", "awaiting", "processing", "completed", "cancelled", "denied", "expired", "failed", "interrupted")
ERRORS = {
    "callback_changed": "O endereço de retorno mudou. Atualize a página e confira a URL cadastrada no provedor.",
    "authorization_active": "Já existe uma autorização em curso. Consulte o estado para continuar ou cancelar.",
    "oauth_active": "A entrada KeePass já tem uma autorização em curso. Aguarde ou cancele a solicitação anterior.",
    "invalid_vault_credentials": "Confira a entrada KeePass e os campos do cliente OAuth.",
    "invalid_vault_notes": "As notas da entrada Google não contêm um registro OAuth válido.",
    "service_unavailable": "Inicie o serviço Callbacks no configurador e confira o host de retorno.",
    "oauth_refresh_missing": "O provedor não enviou a credencial de renovação. Revise o consentimento e tente novamente.",
    "oauth_session_invalid": "O perfil ou a entrada KeePass mudou. Inicie uma nova autorização.",
    "oauth_exchange_failed": "O provedor recusou a troca do código. Confira o cliente OAuth e a URL cadastrada.",
}


def callback_url(root: Path, integration: str) -> str | None:
    """Mostra a URI disponível sem consultar credenciais nem iniciar uma sessão."""
    origin = callback_origin(root)
    return oauth_callback_urls(integration, (origin,))[0] if origin else None


def _check(condition, code="invalid_response", message="Resposta de autorização inválida. Confira o serviço Callbacks."):
    if not condition:
        raise ProfileCatalogError(code, message)


def _session(result: dict, integration: str, name: str, action: str, form: dict) -> dict:
    """Expõe o link somente ao iniciar e restringe a navegação ao provedor solicitado."""
    _check(isinstance(result, dict) and result.get("status") in STATES)
    identifier = result.get("sessionId" if action == "start" else "id")
    _check(isinstance(identifier, str) and re.fullmatch(r"[a-f0-9]{32}", identifier))
    data = {"sessionId": identifier, "status": result["status"]}
    if action == "start":
        url = result.get("authorizationUrl")
        _check(isinstance(url, str) and len(url) <= 16000 and url.partition("?")[0] == ENDPOINTS[integration][1]
               and "#" not in url and not any(char.isspace() for char in url))
        params = parse_qs(urlsplit(url).query, keep_blank_values=True)
        allowed = CONSENT_FIELDS | {"access_type", "prompt"} if integration == "google" else CONSENT_FIELDS
        _check(CONSENT_FIELDS <= params.keys() <= allowed and all(len(v) == 1 and v[0] for v in params.values())
               and result["status"] == "awaiting" and result.get("callbackUrl") == form["callback_url"]
               and params["redirect_uri"] == [form["callback_url"]] and params["response_type"] == ["code"]
               and params["code_challenge_method"] == ["S256"])
        data["authorizationUrl"] = url
    else:
        _check(result.get("integration") == integration and result.get("profile") == name
               and identifier == form.get("session_id", identifier))
        if isinstance(result.get("errorCode"), str) and result["errorCode"] in ERRORS:
            data["detail"] = ERRORS[result["errorCode"]]
    return data


def dispatch(root: Path, integration: str, action: str, form: dict) -> dict:
    """Exige a revisão exibida para iniciar. A consulta e o cancelamento são vinculados à sessão."""
    _check(isinstance(integration, str) and integration in ENDPOINTS and isinstance(action, str) and action in FIELDS
           and isinstance(form, dict)
           and set(form) == FIELDS[action] | {"name", "revision"} and all(isinstance(v, str) for v in form.values())
           and re.fullmatch(r"[A-Za-z0-9_-]+", form["name"]), "invalid_form", "Operação de autorização inválida.")
    name = form["name"]
    params = {"integration": integration, "profile": name}
    if "session_id" in form:
        _check(re.fullmatch(r"[a-f0-9]{32}", form["session_id"]), "invalid_session", "Sessão inválida.")
        params["session_id"] = form["session_id"]
    if "confirm" in form:
        _check(form["confirm"] == "1", "confirmation_required", "Confirme a operação de autorização.")
        params["confirm"] = True
    if action == "start":
        document = getattr(McpConfiguration(root), integration)()
        _check(profile_catalog_revision(document) == form["revision"] and name in document["profiles"],
               "stale_revision", "Os perfis mudaram. Atualize a página antes de autorizar.")
        expected = callback_url(root, integration)
        _check(expected and form["callback_url"] == expected, "callback_changed", ERRORS["callback_changed"])
        params["expected_callback"] = expected
    try:
        result = call(*endpoint(root), "callbacks.oauth." + action, params,
                      timeout=200 if action in ("start", "cancel") else 8)
    except (RpcError, OSError, ValueError) as error:
        code = getattr(error, "code", None)
        if code in ERRORS:
            raise ProfileCatalogError(code, ERRORS[code]) from error
        raise ProfileCatalogError("oauth_unavailable", "Confira o serviço Callbacks, o host de retorno e o acesso ao KeePass.") from error
    if action == "active" and result is None:
        return {"status": "idle"}
    return _session(result, integration, name, action, form)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("operation", choices=[f"{key}:{action}" for key in ENDPOINTS for action in FIELDS])
    args = parser.parse_args()
    provider, action = args.operation.split(":")
    try:
        result = {"ok": True, "data": dispatch(args.home, provider, action, json.load(sys.stdin))}
    except ProfileCatalogError as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        result = {"ok": False, "error": {"code": "oauth_unavailable", "message": "Não foi possível consultar a autorização."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
