"""Configuração administrativa dos perfis SSH pelo portal."""
from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
from pathlib import Path
import re
import sys

from ..configuration import McpConfiguration, McpConfigurationError, ssh_revision
from ..credentials import CredentialError, KeePassCredentialResolver
from ..reconciliation import McpReconciliation, McpReconciliationError
from .service import SshError, SshService, fetch_host_key, prepare_host_key


ACTIONS = ("status", "create", "edit", "verify_host", "test", "enable", "disable", "remove", "password_check", "password_save")
CONNECTION_FIELDS = ("host", "port", "username", "auth_mode", "credential_profile", "credential_entry_path",
                     "password_field", "key_attachment", "certificate_attachment", "passphrase_field")
KEEPASS_FIELDS = {"username": "UserName", "password": "Password", "url": "URL", "notes": "Notes"}


def _host(value: str) -> str:
    candidate = value.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if not candidate or len(candidate) > 253 or any(char.isspace() for char in candidate):
        raise SshError("invalid_host", "Informe um nome de servidor ou endereço IP válido.")
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        try:
            candidate = candidate.encode("idna").decode("ascii")
        except UnicodeError:
            candidate = ""
        label = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
        if not re.fullmatch(rf"{label}(?:\.{label})*\.?", candidate):
            raise SshError("invalid_host", "Informe um nome de servidor ou endereço IP válido.") from None
    else:
        if "%" in candidate and not re.fullmatch(r"[A-Za-z0-9_.-]+", candidate.partition("%")[2]):
            raise SshError("invalid_host", "Informe uma interface IPv6 válida.")
    return candidate


def _profile(config: McpConfiguration, form: dict, previous: dict | None) -> dict:
    if not re.fullmatch(r"[0-9]{1,5}", form.get("port", "")):
        raise SshError("invalid_port", "Informe uma porta SSH de 1 a 65535.")
    profile = {key: form.get(key, "").strip() for key in CONNECTION_FIELDS}
    profile.update(host=_host(profile["host"]), port=int(profile["port"]), description=form.get("description", "").strip(),
                   enabled=bool(previous and previous["enabled"]))
    if profile["auth_mode"] == "key":
        profile["password_field"] = "password"
        if any(character in profile["key_attachment"] for character in "/\\\x00\r\n"):
            raise SshError("invalid_attachment", "Informe somente o nome do anexo da chave privada.")
    else:
        profile.update(key_attachment="", certificate_attachment="", passphrase_field="")
    if profile["credential_profile"] not in config.vault_profile_names():
        raise SshError("credential_required", "Selecione um perfil KeePass disponível.")
    profile["known_hosts"] = previous["known_hosts"] if previous else str(config.ssh_path.parent / "ssh" / "known_hosts")
    for direction in ("readable_roots", "writable_roots"):
        profile[direction] = [line.strip() for line in form.get(direction, "").splitlines() if line.strip()]
    return profile


def _password(config: McpConfiguration, service: SshService, action: str, form: dict, profile: dict,
              document: dict, revision: str) -> dict:
    if profile["auth_mode"] != "password":
        raise SshError("invalid_auth_mode", "O perfil usa uma chave privada. Gerencie os anexos no KeePass.")
    name = form["name"]
    vault, entry = profile["credential_profile"], profile["credential_entry_path"]
    field = KEEPASS_FIELDS[profile["password_field"]]
    resolver = KeePassCredentialResolver(config.root)
    exists, current, vault_revision = resolver.inspect_managed_field(vault, entry, field)
    ticket = ssh_revision({"profile": name, "configuration": revision, "vault": vault_revision})
    if action == "password_check":
        return {"message": "Entrada consultada no KeePass.", "password_editor": {
            "name": name, "entry": entry, "vault": vault, "field": field, "ticket": ticket,
            "exists": exists, "has_password": bool(current),
        }}
    password = form.get("password", "")
    if not password or "\r" in password or "\n" in password:
        raise SshError("password_required", "Informe a senha SSH.")
    supplied = form.get("password_ticket", "")
    if not re.fullmatch(r"[a-f0-9]{64}", supplied) or not hmac.compare_digest(supplied, ticket):
        raise SshError("credential_changed", "O cofre mudou. Reabra Gerenciar senha e confira a entrada.")
    if current and form.get("replace_password") != "1":
        raise SshError("confirmation_required", "Confirme a substituição da senha no KeePass.")
    if profile["enabled"] and current != password:
        service.test_profile(profile, document["defaults"], password=password)
    with McpReconciliation(config.root).configuration_update():
        if ssh_revision(config.ssh()) != revision:
            raise SshError("stale_revision", "Os perfis SSH mudaram. Reabra a lista e revise as alterações.")
        resolver.save_managed_field(vault, entry, field, password, expected_revision=vault_revision)
    return {"message": "Senha salva no KeePass."}


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Aplica operações delimitadas à revisão consultada pelo portal."""
    if action not in ACTIONS or not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
        raise SshError("invalid_form", "Operação do MCP SSH inválida.")
    document = config.ssh()
    config.validate_ssh(document)
    profiles = document["profiles"]
    revision = ssh_revision(document)
    if action == "status":
        vaults = config.vault_profile_names()
        return {"revision": revision, "vaults": vaults, "profiles": [
            {"name": name, "enabled": profile["enabled"], "description": profile["description"],
             "readable_roots": profile["readable_roots"], "writable_roots": profile["writable_roots"],
             "vault_missing": profile["credential_profile"] not in vaults,
             **{key: profile.get(key, "") for key in CONNECTION_FIELDS}}
            for name, profile in sorted(profiles.items())]}
    if form.get("revision") != revision:
        raise SshError("stale_revision", "Os perfis SSH mudaram. Reabra a lista e revise as alterações.")
    name = form.get("name", "")
    previous = profiles.get(name)
    if action == "create":
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise SshError("invalid_name", "Informe um nome interno de até 64 letras, números, hífens ou sublinhados.")
        if any(key.casefold() == name.casefold() for key in profiles):
            raise SshError("profile_exists", "Já existe um perfil SSH com esse nome.")
    elif previous is None:
        raise SshError("profile_unavailable", "O perfil SSH não existe mais. Reabra a lista.")

    service = SshService(config.root)
    if action == "test":
        service.test_profile(previous, document["defaults"])
        return {"message": "Conexão e autenticação SSH confirmadas."}
    if action in {"password_check", "password_save"}:
        return _password(config, service, action, form, previous, document, revision)

    host_key = None
    if action == "remove":
        if form.get("confirm") != "1":
            raise SshError("confirmation_required", "Confirme a remoção do perfil SSH.")
        del profiles[name]
        message = "Perfil removido. As credenciais e as chaves registradas foram preservadas."
    elif action in {"create", "edit", "verify_host"}:
        profile = previous if action == "verify_host" else _profile(config, form, previous)
        profiles[name] = profile
        config.validate_ssh(document)
        if action in {"create", "verify_host"} or any(profile[key] != previous[key] for key in ("host", "port")):
            host, port = profile["host"], profile["port"]
            key, fingerprint = fetch_host_key(host, port)
            host_key = prepare_host_key(Path(profile["known_hosts"]), host, port, key)
            confirmed = form.get("confirmed_fingerprint", "")
            if not confirmed:
                return {"message": "Confira a chave pública do servidor SSH.", "host_preview": {
                    "host": host, "port": port, "algorithm": key.get_name(), "fingerprint": fingerprint}}
            if confirmed != fingerprint:
                raise SshError("host_key_changed", "A chave do servidor mudou após a consulta. Confira a identidade novamente.")
        if action == "edit" and profile["enabled"] and any(profile.get(key, "") != previous.get(key, "") for key in CONNECTION_FIELDS):
            service.test_profile(profile, document["defaults"], host_key=host_key)
        message = {"create": "Perfil cadastrado como inativo.", "edit": "Perfil atualizado.",
                   "verify_host": "Chave SSH confirmada."}[action]
    else:
        enable = action == "enable"
        if enable:
            service.test_profile(previous, document["defaults"])
        profiles[name] = {**previous, "enabled": enable}
        message = "Perfil ativado." if enable else "Perfil inativado."
    config.save_ssh(document, expected_revision=revision, host_key=host_key)
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=ACTIONS)
    args = parser.parse_args()
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(args.home), args.action, json.load(sys.stdin))}
    except (SshError, CredentialError) as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except McpConfigurationError as error:
        result = {"ok": False, "error": {"code": "invalid_config", "message": str(error)}}
    except (McpReconciliationError, OSError, ImportError, ValueError, KeyError, TypeError):
        result = {"ok": False, "error": {"code": "config_unavailable", "message": "Não foi possível acessar ou gravar a configuração SSH da instância."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
