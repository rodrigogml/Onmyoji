"""Cadastro de perfis Vintém para o portal, com revisões e teste de conexão."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from ..configuration import McpConfiguration, McpConfigurationError
from ..credentials import KeePassCredentialResolver
from ..reconciliation import McpReconciliationError
from .client import VintemClient
from .configuration import (
    DEFAULT_ENTRY_PREFIX, DEFAULT_ORIGIN, PROFILE_FIELDS, PROFILE_NAME, credential_entry_path,
    https_origin, revision, upload_roots, validate_configuration,
)
from .errors import VintemError
from .token_management import save_token, token_editor


ACTIONS = ("status", "create", "edit", "test", "enable", "disable", "remove", "token_check", "token_save")
CONNECTION_FIELDS = ("origin", "credential_profile", "credential_entry_path", "credential_field")


def dispatch(config: McpConfiguration, action: str, form: dict, *, client: VintemClient | None = None,
             resolver: KeePassCredentialResolver | None = None) -> dict:
    """Opera sobre referências ao Vault e publica mudanças sob revisão otimista."""
    if action not in ACTIONS or not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
        raise VintemError("invalid_form", "Operação do MCP Vintém inválida.")
    document = config.vintem()
    profiles = document["profiles"]
    current_revision = revision(document)
    if action == "status":
        vaults = config.vault_profile_names()
        return {"revision": current_revision, "vaults": vaults, "default_origin": DEFAULT_ORIGIN, "entry_prefix": DEFAULT_ENTRY_PREFIX,
                "profiles": [{"name": name, **profile, "vault_missing": profile["credential_profile"] not in vaults}
                             for name, profile in sorted(profiles.items())]}
    if form.get("revision") != current_revision:
        raise VintemError("stale_revision", "Os perfis Vintém mudaram. Reabra a página e revise a configuração.")
    name = form.get("name", "")
    if not PROFILE_NAME.fullmatch(name):
        raise VintemError("invalid_name", "Informe um nome interno de até 64 letras, números, hífens ou sublinhados.")
    previous = profiles.get(name)
    if action == "create" and any(key.casefold() == name.casefold() for key in profiles):
        raise VintemError("profile_exists", "Já existe um perfil Vintém com esse nome.")
    if action != "create" and previous is None:
        raise VintemError("profile_unavailable", "O perfil Vintém não existe mais. Reabra a lista.")
    vault = resolver or KeePassCredentialResolver(config.root)
    if action == "token_check":
        return {"message": "Consulta do token concluída.", "token_editor": token_editor(vault, name, previous, current_revision)}
    if action == "token_save":
        save_token(config, vault, name, previous, current_revision, form, client=client)
        return {"message": "Token salvo no KeePass."}
    check_token = False
    if action == "remove":
        if form.get("confirm") != "1":
            raise VintemError("confirmation_required", "Confirme a remoção do perfil.")
        del profiles[name]
        message = "Perfil removido. A entrada KeePass continua disponível no cofre."
    elif action in {"create", "edit"}:
        profile = {key: form.get(key, "").strip() for key in PROFILE_FIELDS}
        profile["credential_entry_path"] = credential_entry_path(name, form)
        profile["origin"] = https_origin(profile["origin"])
        profile["readable_roots"] = [path.strip() for path in form.get("readable_roots", "").splitlines() if path.strip()]
        profile["enabled"] = bool(previous and previous["enabled"])
        profiles[name] = profile
        validate_configuration(document)
        if profile["credential_profile"] not in config.vault_profile_names():
            raise VintemError("credential_required", "Selecione um perfil KeePass disponível.")
        profile["readable_roots"] = upload_roots(config.root, profile["readable_roots"])
        check_token = previous is None or any(profile[key] != previous[key] for key in CONNECTION_FIELDS)
        if profile["enabled"] and check_token:
            (client or VintemClient(config.root)).test_connection(profile)
        message = "Perfil cadastrado como inativo." if action == "create" else "Perfil atualizado."
    elif action == "test":
        (client or VintemClient(config.root)).test_connection(previous)
        return {"message": "Conexão autenticada com o Vintém."}
    else:
        enable = action == "enable"
        if enable:
            if previous["credential_profile"] not in config.vault_profile_names():
                raise VintemError("credential_required", "Selecione um perfil KeePass disponível.")
            (client or VintemClient(config.root)).test_connection(previous)
        profiles[name] = {**previous, "enabled": enable}
        message = "Perfil ativado." if enable else "Perfil inativado."
    config.save_vintem(document, expected_revision=current_revision)
    result = {"message": message}
    if check_token:
        result["token_editor"] = token_editor(vault, name, profiles[name], revision(document))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=ACTIONS)
    arguments = parser.parse_args()
    try:
        data = dispatch(McpConfiguration(arguments.home), arguments.action, json.load(sys.stdin))
        result = {"ok": True, "data": data}
    except VintemError as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except (McpConfigurationError, McpReconciliationError, OSError, ValueError, TypeError, KeyError):
        result = {"ok": False, "error": {"code": "config_unavailable", "message": "Não foi possível acessar ou gravar a configuração do MCP Vintém."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
