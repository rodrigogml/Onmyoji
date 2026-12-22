"""Interface JSON local da tela de hosts da aplicação."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from ..mcp.oauth_broker import OAUTH_CALLBACKS
from .callbacks import callback_readiness, enable_callbacks, require_callbacks
from .catalog import PublicHostCatalog
from .cloudflare import read_tunnel_inventory
from .exception import PublicHostError
from .oauth import CallbackHosts, callback_validation, save_callback_host, verified_callback
from .validation import HostValidation


FIELDS = {
    "list": (),
    "save": ("alias", "revision", "origin"),
    "save_mini_app": ("alias", "revision", "origin", "mini_app"),
    "rename": ("alias", "new_alias", "revision"),
    "delete": ("alias", "revision"),
    "oauth_save": ("revision", "origin"),
    "oauth_enable": ("confirm",),
    "oauth_test": ("revision", "origin"),
    "oauth_external_start": ("revision", "origin"),
    "oauth_external_confirm": ("revision", "origin", "nonce"),
}


def _oauth_panel(catalog, state, inventory):
    hosts = CallbackHosts(state, inventory)
    validation = HostValidation(catalog)
    service = callback_readiness(catalog.root)
    options = [{"origin": origin, "alias": host["alias"], "verified": verified_callback(validation, host)}
               for origin, host in hosts.options.items()]
    issue = hosts.issue
    try:
        selected, legacy = hosts.choose(catalog.root)
    except (OSError, ValueError, RecursionError):
        selected, legacy = None, False
        issue = "Confira a configuração anterior de hosts em configs/web-ui/hosts.json."
    if inventory is None:
        issue = "O catálogo de túneis está indisponível. Aguarde a recuperação para validar ou salvar o host."
    elif not issue and legacy and (selected or service.origin):
        issue = "O endereço de retorno segue a configuração anterior da Web UI até você salvar uma preferência."
    labels = {"btg": "BTG Empresas", "email": "E-mail", "google": "Google", "spotify": "Spotify",
              "mercadolivre": "Mercado Livre", "mercadopago": "Mercado Pago"}
    return {"options": options, "preferred": hosts.preferred, "selected": selected if selected in hosts.options else None,
            "effective": service.origin, "running": service.running, "issue": issue,
            "service_message": service.message, "can_start": service.can_start,
            "callbacks": [{"label": labels.get(name, name), "path": path} for path, name in OAUTH_CALLBACKS.items()]}


def _oauth_action(catalog, action, payload):
    if action == "oauth_enable":
        enable_callbacks(catalog.root, payload["confirm"])
        return {"message": "Callbacks habilitado e iniciado. Valide o host de retorno."}
    revision, origin = payload["revision"], payload["origin"]
    if type(revision) is not int or not isinstance(origin, str):
        raise PublicHostError("invalid_arguments", "Informe a revisão e o endereço da Web UI.")
    if action == "oauth_save":
        save_callback_host(catalog, revision, origin)
        return {"message": "Host padrão de OAuth salvo." if origin else "Preferência de OAuth removida."}
    validation, alias = callback_validation(catalog, origin)
    if action in ("oauth_test", "oauth_external_start"):
        require_callbacks(catalog.root)
    if action == "oauth_external_start":
        link = validation.start_external(alias, "callbacks", revision)
        return {"message": "Abra o link em uma rede externa e confirme em até dois minutos.",
                "url": link["url"], "nonce": link["nonce"]}
    if action == "oauth_external_confirm":
        if not isinstance(payload["nonce"], str):
            raise PublicHostError("invalid_probe", "Link de validação inválido.")
        validation.confirm_external(alias, "callbacks", revision, payload["nonce"])
        return {"message": "Acesso externo à rota OAuth confirmado."}
    result = validation.probe(alias, "callbacks", revision)
    if result["code"] != "verified":
        raise PublicHostError(result["code"], result["message"])
    if result["scope"] != "server_public_address":
        raise PublicHostError("local_only", "A rota respondeu na rede local. Use a validação externa para confirmar o acesso público.")
    return {"message": "O servidor confirmou a rota pública de OAuth por HTTPS."}


def perform(root: Path, action: str, payload: dict) -> dict:
    if action not in FIELDS or not isinstance(payload, dict) or payload.keys() != set(FIELDS[action]):
        raise PublicHostError("invalid_arguments", "Operação ou campos de host inválidos.")
    catalog = PublicHostCatalog(root)
    if action.startswith("oauth_"):
        return _oauth_action(catalog, action, payload)
    if action == "list":
        state = catalog.read()
        try:
            inventory = read_tunnel_inventory(root)
            routes = [
                {"alias": route.tunnel_alias, "origin": route.origin, "name": route.name, "mini_app": route.mini_app,
                 "enabled": route.enabled, "provisioned": route.provisioned, "access": {"type": "tunnel"}}
                for route in inventory.routes if route.points_to_web_ui or route.mini_app
            ]
            issue = None
        except PublicHostError as error:
            inventory, routes, issue = None, [], str(error)
        hosts = [{"alias": alias, **host} for alias, host in state["hosts"].items() if host["access"]["type"] == "direct"]
        return {"revision": state["revision"], "hosts": hosts + routes, "tunnel_issue": issue,
                "oauth": _oauth_panel(catalog, state, inventory)}
    if action == "save":
        return catalog.save(**payload, create_only=True)
    if action == "save_mini_app":
        from ..miniapp_catalog.store import require_published_app

        try:
            require_published_app(root, payload["mini_app"])
        except (ValueError, TypeError) as error:
            raise PublicHostError("mini_app_unavailable", str(error)) from error
        return catalog.save(**payload, create_only=True)
    if action == "rename":
        return catalog.rename(**payload)
    return catalog.delete(**payload, direct_only=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=tuple(FIELDS))
    args = parser.parse_args()
    try:
        result = perform(args.home, args.action, json.loads(sys.stdin.read(8193)))
    except PublicHostError as error:
        print(json.dumps({"ok": False, "error": {"code": error.code, "message": str(error)}}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, TypeError, RecursionError):
        print(json.dumps({"ok": False, "error": {
            "code": "operation_failed", "message": "Não foi possível executar a operação de hosts.",
        }}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "data": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
