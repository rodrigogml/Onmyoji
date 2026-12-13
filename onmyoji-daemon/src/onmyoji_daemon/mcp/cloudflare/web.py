"""Operações administrativas do portal sobre os perfis DNS do MCP Cloudflare."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from ..configuration import McpConfiguration, McpConfigurationError, cloudflare_revision
from ..credentials import CredentialError, KeePassCredentialResolver
from ..reconciliation import McpReconciliationError
from .credentials import entry_prefix, token_update, validate_token
from .service import CloudflareError, CloudflareService


ACTIONS = ("status", "create", "edit", "enable", "disable", "remove", "check_credential", "test", "test_draft")
REFERENCE = ("credential_profile", "credential_entry_path", "credential_field")


def _draft(config: McpConfiguration, name: str, previous: dict | None, form: dict) -> dict:
    entry = form.get("credential_entry_path", "").strip()
    if form.get("customize_credential_entry_path") != "1":
        entry = f"{entry_prefix(config.root)}{name}:ApiToken"
    vault = form.get("credential_profile", "").strip()
    field = "password"
    if previous and not form.get("token") and (vault, entry) == tuple(previous[key] for key in REFERENCE[:2]):
        field = previous["credential_field"]
    zone = form.get("zone_id", "").strip()
    if zone and not re.fullmatch(r"[A-Za-z0-9_-]+", zone):
        if previous is None or zone != previous.get("zone_id"):
            raise CloudflareError("invalid_zone", "Informe um Zone ID com letras, números, hífens ou sublinhados.")
    return {
        "enabled": previous["enabled"] if previous else form.get("start_disabled") != "1",
        "description": form.get("description", "").strip(),
        "credential_profile": vault,
        "credential_entry_path": entry,
        "credential_field": field,
        "zone_id": zone,
    }


def _credential_state(resolver: KeePassCredentialResolver, profile: dict) -> str:
    field = {"password": "Password", "notes": "Notes"}[profile["credential_field"]]
    exists, value, _ = resolver.inspect_managed_field(
        profile["credential_profile"], profile["credential_entry_path"], field,
    )
    return "saved" if value else "empty" if exists else "missing"


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    if action not in ACTIONS or not isinstance(form, dict) or any(
        not isinstance(value, str) or len(value) > 2048 or "\x00" in value for value in form.values()
    ):
        raise CloudflareError("invalid_form", "Operação do MCP Cloudflare inválida.")
    document = config.cloudflare()
    config.validate_cloudflare(document)
    profiles = document["profiles"]
    revision = cloudflare_revision(document)
    vaults = config.vault_profile_names()
    if action == "status":
        return {
            "revision": revision, "vaults": vaults, "entry_prefix": entry_prefix(config.root),
            "default_name": "default" if not any(name.casefold() == "default" for name in profiles) else "",
            "profiles": [
                {"name": name, **{key: profile[key] for key in ("enabled", "description", *REFERENCE)},
                 "zone_id": profile.get("zone_id", ""), "vault_missing": profile["credential_profile"] not in vaults}
                for name, profile in sorted(profiles.items())
            ],
        }
    if form.get("revision") != revision:
        raise CloudflareError("stale_revision", "Os perfis Cloudflare mudaram. Reabra a lista e revise as alterações.")
    name = form.get("name", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise CloudflareError("invalid_name", "Informe um nome com letras, números, hífens ou sublinhados.")
    previous = profiles.get(name)
    creating = action == "create" or (action in {"check_credential", "test_draft"} and form.get("creating") == "1")
    if creating and len(name) > 64:
        raise CloudflareError("invalid_name", "O nome do perfil pode ter até 64 caracteres.")
    if creating and any(key.casefold() == name.casefold() for key in profiles):
        raise CloudflareError("profile_exists", "Já existe um perfil Cloudflare com esse nome.")
    if not creating and previous is None:
        raise CloudflareError("profile_not_found", "O perfil Cloudflare não existe mais. Reabra a lista.")

    resolver = KeePassCredentialResolver(config.root)
    credential_update = None
    if action == "remove":
        if form.get("confirm") != "1":
            raise CloudflareError("confirmation_required", "Confirme a remoção do perfil.")
        del profiles[name]
        message = "Perfil removido. A entrada KeePass continua disponível no cofre."
    elif action in {"enable", "disable"}:
        enabled = action == "enable"
        if enabled and previous["credential_profile"] not in vaults:
            raise CloudflareError("vault_missing", "Edite o perfil e selecione um cofre KeePass disponível.")
        profiles[name] = {**previous, "enabled": enabled}
        message = "Perfil habilitado." if enabled else "Perfil desabilitado."
    elif action == "test":
        CloudflareService(config.root, resolver).test_profile(previous, document["defaults"])
        return {"message": "Consulta de zonas confirmada."}
    else:
        profile = _draft(config, name, previous, form)
        profiles[name] = profile
        config.validate_cloudflare(document)
        token = form.get("token", "")
        changed = previous is None or any(previous[key] != profile[key] for key in REFERENCE)
        if changed or token or action in {"check_credential", "test_draft"}:
            if profile["credential_profile"] not in vaults:
                raise CloudflareError("vault_missing", "Selecione um perfil KeePass disponível.")
            state = _credential_state(resolver, profile)
            if action == "check_credential":
                return {"message": {
                    "saved": "Já existe uma credencial no campo selecionado.",
                    "empty": "A entrada existe e o campo está vazio.",
                    "missing": "A entrada ainda não existe no cofre.",
                }[state]}
            if not token and state != "saved":
                raise CloudflareError("token_required", "Selecione uma entrada com token ou informe um novo API Token.")
        if action == "test_draft":
            if token:
                validate_token(token)
            CloudflareService(config.root, resolver).test_profile(profile, document["defaults"], token=token or None)
            return {"message": "Consulta de zonas confirmada."}
        if token:
            credential_update = token_update(resolver, profile["credential_profile"], profile["credential_entry_path"],
                                             token, replace=form.get("replace_token") == "1")
        message = "Perfil cadastrado." if creating else "Perfil atualizado."
    config.save_cloudflare(document, expected_revision=revision, credential_update=credential_update)
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=ACTIONS)
    arguments = parser.parse_args()
    try:
        data = dispatch(McpConfiguration(arguments.home), arguments.action, json.load(sys.stdin))
        result = {"ok": True, "data": data}
    except (CloudflareError, CredentialError) as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except McpConfigurationError as error:
        result = {"ok": False, "error": {"code": "invalid_config", "message": str(error)}}
    except (McpReconciliationError, OSError, ValueError, TypeError, KeyError):
        result = {"ok": False, "error": {"code": "config_unavailable",
                  "message": "Não foi possível acessar ou gravar a configuração do MCP Cloudflare."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
