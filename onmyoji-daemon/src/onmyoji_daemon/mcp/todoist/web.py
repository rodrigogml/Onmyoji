"""Administra os perfis Todoist do catálogo compartilhado com o setup."""
from __future__ import annotations

import argparse
import hashlib
from hmac import compare_digest
import json
from pathlib import Path
import re
import sys

from ...instance import identity
from ..configuration import McpConfiguration, McpConfigurationError, todoist_revision
from ..credentials import CredentialError, KeePassCredentialResolver
from ..reconciliation import McpReconciliationError
from .service import TodoistError, TodoistService


ACTIONS = ("status", "inspect", "create", "edit", "test", "enable", "disable", "remove")
REFERENCE_FIELDS = ("credential_profile", "credential_entry_path", "credential_field")
KEEPASS_FIELDS = {"password": "Password", "notes": "Notes"}
ENTRY_SUFFIX = ":Token"


def _reference(profile: dict) -> tuple[str, str, str]:
    return tuple(profile[key] for key in REFERENCE_FIELDS)


def _entry_prefix(root: Path) -> str:
    return f"{identity(root)}/MCP/Todoist:"


def _form_profile(root: Path, name: str, form: dict, previous: dict | None) -> dict:
    field = form.get("credential_field", "password")
    if field not in KEEPASS_FIELDS:
        raise TodoistError("invalid_field", "Selecione Senha ou Notas para a credencial KeePass.")
    entry = _entry_prefix(root) + name + ENTRY_SUFFIX
    if form.get("customize_credential_entry_path") == "1":
        entry = form.get("credential_entry_path", "").replace("\\", "/").strip("/")
        if any(not part.strip() or part in {".", ".."} for part in entry.split("/")):
            raise TodoistError("invalid_entry", "Informe o caminho completo da entrada KeePass.")
    return {**(previous or {}), "enabled": bool(previous and previous["enabled"]),
            "description": form.get("description", "").strip(),
            "credential_profile": form.get("credential_profile", ""),
            "credential_entry_path": entry, "credential_field": field}


def _shared_profiles(config: McpConfiguration, profiles: dict, name: str, reference: tuple[str, str, str]) -> list[str]:
    vault_profiles = config.credentials()["profiles"]
    vault, entry, field = reference
    database = vault_profiles[vault]["vault"]
    return sorted(other for other, profile in profiles.items() if other != name
                  and vault_profiles.get(profile["credential_profile"], {}).get("vault") == database
                  and profile["credential_entry_path"].replace("\\", "/").strip("/") == entry
                  and profile["credential_field"] == field)


def _inspect(resolver: KeePassCredentialResolver, reference: tuple[str, str, str]) -> tuple[bool, str, str]:
    vault, entry, field = reference
    return resolver.inspect_managed_field(vault, entry, KEEPASS_FIELDS[field])


def _ticket(name: str, reference: tuple[str, str, str], revision: str, vault_revision: str) -> str:
    return hashlib.sha256(json.dumps([name, reference, revision, vault_revision]).encode("utf-8")).hexdigest()


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Aplica o fluxo administrativo à revisão vigente, inclusive para perfis inativos."""
    if action not in ACTIONS or not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
        raise TodoistError("invalid_form", "Operação do MCP Todoist inválida.")
    document = config.todoist()
    config.validate_todoist(document)
    profiles = document["profiles"]
    revision = todoist_revision(document)
    vaults = config.vault_profile_names()
    if action == "status":
        return {"revision": revision, "vaults": vaults, "entry_prefix": _entry_prefix(config.root),
                "entry_suffix": ENTRY_SUFFIX, "suggested_name": "default" if "default" not in profiles else "",
                "profiles": [{"name": name, "enabled": profile["enabled"], "description": profile["description"],
                              "vault_missing": profile["credential_profile"] not in vaults,
                              **{key: profile[key] for key in REFERENCE_FIELDS}}
                             for name, profile in sorted(profiles.items())]}
    if form.get("revision") != revision:
        raise TodoistError("stale_revision", "Os perfis Todoist mudaram. Reabra a página e revise a configuração.")
    name = form.get("name", "")
    previous = profiles.get(name)
    creating = action == "create" or (action == "inspect" and form.get("editor_action") == "create")
    if creating:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise TodoistError("invalid_name", "Informe um nome interno de até 64 letras, números, hífens ou sublinhados.")
        if previous is not None:
            raise TodoistError("profile_exists", "Já existe um perfil Todoist com esse nome.")
    elif previous is None:
        raise TodoistError("profile_unavailable", "O perfil Todoist não está mais disponível. Atualize a página.")

    if action == "remove":
        if form.get("confirm") != "1":
            raise TodoistError("confirmation_required", "Confirme a remoção do perfil Todoist.")
        del profiles[name]
        config.save_todoist(document, expected_revision=revision)
        return {"message": "Perfil removido. A entrada KeePass foi preservada."}
    if action == "disable":
        previous["enabled"] = False
        config.save_todoist(document, expected_revision=revision)
        return {"message": "Perfil Todoist inativado."}

    profile = _form_profile(config.root, name, form, previous) if action in {"create", "edit", "inspect"} else previous
    reference = _reference(profile)
    candidate = form.get("token", "").strip() if action in {"create", "edit"} else ""
    unchanged = previous is not None and _reference(previous) == reference
    if action == "edit" and unchanged and not candidate:
        profiles[name] = profile
        config.save_todoist(document, expected_revision=revision)
        return {"message": "Perfil Todoist atualizado."}

    if reference[0] not in vaults:
        raise TodoistError("credential_required", "Selecione um perfil KeePass disponível.")
    if candidate and reference[2] != "password":
        raise TodoistError("invalid_field", "Selecione Senha para gravar um novo token no KeePass.")
    if any(ord(character) < 32 or ord(character) == 127 for character in candidate):
        raise TodoistError("invalid_token", "Informe o token de API em uma única linha.")
    if action in {"create", "edit"}:
        profiles[name] = profile
        config.validate_todoist(document)

    resolver = KeePassCredentialResolver(config.root)
    exists, saved, vault_revision = _inspect(resolver, reference)
    ticket = _ticket(name, reference, revision, vault_revision)
    shared = _shared_profiles(config, profiles, name, reference) if action == "inspect" or candidate else []
    if action == "inspect":
        return {"entry": {"state": "saved" if saved.strip() else "empty" if exists else "missing",
                          "ticket": ticket, "shared": shared}}
    supplied_ticket = form.get("token_ticket", "")
    confirmed = bool(re.fullmatch(r"[a-f0-9]{64}", supplied_ticket) and compare_digest(supplied_ticket, ticket))
    if supplied_ticket and not confirmed:
        raise TodoistError("vault_changed", "A referência ou o cofre mudou. Confira a entrada KeePass novamente.")
    replace = bool(saved and candidate and candidate != saved)
    if replace and (not confirmed or form.get("replace_token") != "1"):
        raise TodoistError("replacement_required", "Confira a entrada e confirme a substituição do token no KeePass.")
    token = candidate or saved.strip()
    if not token:
        raise TodoistError("token_required", "Informe um token ou selecione uma entrada KeePass que já contenha a credencial.")
    if action in {"test", "enable"} or profile["enabled"] or any(profiles[other]["enabled"] for other in shared):
        TodoistService(config.root).check_connection(token, document["defaults"])
    if action == "test":
        return {"message": "Conexão autenticada com o Todoist."}
    if action == "enable":
        profile["enabled"] = True
    # O valor atual mantém a revisão do cofre protegida nas gravações que apenas reutilizam uma referência.
    update = resolver.managed_field_update(reference[0], reference[1], KEEPASS_FIELDS[reference[2]], candidate or saved,
                                           expected_revision=vault_revision, replace=replace)
    config.save_todoist(document, expected_revision=revision, credential_update=update)
    message = {"create": "Perfil Todoist cadastrado como inativo.", "edit": "Perfil Todoist atualizado.",
               "enable": "Perfil Todoist ativado."}[action]
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=ACTIONS)
    arguments = parser.parse_args()
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(arguments.home), arguments.action, json.load(sys.stdin))}
    except (TodoistError, CredentialError) as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except McpConfigurationError as error:
        result = {"ok": False, "error": {"code": "invalid_config", "message": str(error)}}
    except (McpReconciliationError, OSError, ImportError, ValueError, KeyError, TypeError):
        result = {"ok": False, "error": {"code": "config_unavailable", "message": "Não foi possível acessar ou gravar a configuração Todoist da instância."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
