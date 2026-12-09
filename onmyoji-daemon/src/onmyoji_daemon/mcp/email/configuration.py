"""Contrato portátil de contas sem credenciais em texto claro."""
from __future__ import annotations

import json
import re
from datetime import datetime
from email.errors import HeaderParseError
from email.headerregistry import Address
from pathlib import Path
import tomllib
from urllib.parse import urlsplit

from ...agent_notification.monitor import EXECUTION_FIELDS, FULL_TURN, RESTRICTED_TURN, WEB_CHANNELS
from .contracts import EmailError, identifier, require, smtp_mailbox_key, text
from .monitor_filter import validate_filter
from .retention import KEEP, validate_retention
from .scheduling import interval_seconds
from .signature import validate_signature


DEFAULTS = {"timeout_seconds": 30, "page_size": 50, "max_message_bytes": 52428800,
            "max_attachment_bytes": 26214400, "max_body_characters": 65536, "pop_scan_limit": 200}
SMTP_COPY_FIELDS = {"smtp_copy_cc": "Cc", "smtp_copy_bcc": "Cco"}


def empty_configuration() -> dict:
    return {"schema_version": 1, "defaults": dict(DEFAULTS), "accounts": {}}


def smtp_copy_recipients(account: dict) -> tuple[list[str], list[str]]:
    """Lê as listas de cópias e abre o endereço único anterior como Cco."""
    legacy = [account["smtp_copy_to"]] if account.get("smtp_copy_to", "") != "" else []
    return account.get("smtp_copy_cc", []), account.get("smtp_copy_bcc", legacy)


def smtp_copy_list(values: list[str], label: str) -> list[str]:
    """Valida os endereços da lista e deduplica em ordem de entrada."""
    require(isinstance(values, list) and len(values) <= 100, "invalid_smtp_copy",
            f"Use até 100 endereços na lista {label}. Separe por vírgula ou por quebra de linha.")
    addresses = {}
    for position, value in enumerate(values, 1):
        message = f"Endereço {position} inválido em {label}. Use o formato nome@domínio e separe por vírgula ou por quebra de linha."
        require(isinstance(value, str) and 0 < len(value) <= 254 and value.isascii()
                and all(33 <= ord(character) < 127 for character in value), "invalid_smtp_copy", message)
        try:
            address = Address(addr_spec=value)
        except (HeaderParseError, ValueError, IndexError) as error:
            raise EmailError("invalid_smtp_copy", message) from error
        require(bool(address.domain) and address.addr_spec == value, "invalid_smtp_copy", message)
        addresses.setdefault(smtp_mailbox_key(value), value)
    require(len("\n".join(values)) <= 8192, "invalid_smtp_copy", f"A lista {label} excede 8.192 caracteres. Reduza a lista e salve novamente.")
    return list(addresses.values())


def validate_configuration(data: dict) -> None:
    require(data.get("schema_version") == 1 and isinstance(data.get("accounts"), dict), "invalid_config", "Configuração de e-mail inválida.")
    limits = data.get("defaults", {})
    maximums = {"timeout_seconds": 300, "page_size": 100, "max_message_bytes": 209715200, "max_attachment_bytes": 104857600, "max_body_characters": 1048576, "pop_scan_limit": 1000}
    for key in DEFAULTS:
        require(type(limits.get(key)) is int and 1 <= limits[key] <= maximums[key], "invalid_config", f"Limite {key} inválido.")
    for name, account in data["accounts"].items():
        identifier(name)
        require(isinstance(account, dict) and type(account.get("enabled")) is bool, "invalid_config", "Estado de conta inválido.")
        require(set(account) <= {"enabled", "description", "address", "display_name", "allowed_senders", "readable_roots", "writable_roots", "sent_copy", "smtp_copy_to", *SMTP_COPY_FIELDS, "folders", "incoming", "smtp", "monitoring", "signature"}, "invalid_config", "Campos desconhecidos na conta de e-mail.")
        text(account.get("description"), "Descrição", 240)
        address = text(account.get("address"), "Endereço", 254)
        require(re.fullmatch(r"[^\s<>@]+@[^\s<>@]+", address) is not None, "invalid_config", "Endereço de e-mail inválido.")
        text(account.get("display_name", "Conta"), "Nome de exibição", 200)
        for key in ("readable_roots", "writable_roots", "allowed_senders"):
            require(isinstance(account.get(key), list) and all(isinstance(v, str) and v.strip() for v in account[key]), "invalid_config", f"{key} inválido.")
        for sender in account["allowed_senders"]:
            require(re.fullmatch(r"[^\s<>@]+@[^\s<>@]+", sender) is not None, "invalid_config", "Alias de remetente inválido.")
        require(bool(account.get("incoming") or account.get("smtp")), "invalid_config", "Configure recebimento ou SMTP.")
        cc, bcc = smtp_copy_recipients(account)
        cc = smtp_copy_list(cc, "Cc")
        bcc = smtp_copy_list(bcc, "Cco")
        require({smtp_mailbox_key(value) for value in cc}.isdisjoint(smtp_mailbox_key(value) for value in bcc),
                "smtp_copy_conflict", "Um endereço aparece em Cc e Cco. Mantenha-o em apenas uma das listas e salve novamente.")
        for kind in ("incoming", "smtp"):
            endpoint = account.get(kind)
            if not endpoint:
                continue
            require(isinstance(endpoint, dict), "invalid_config", "Conexão inválida.")
            require(set(endpoint) <= {"protocol", "host", "port", "security", "username", "auth"}, "invalid_config", "Campos desconhecidos na conexão.")
            require(endpoint.get("protocol") in ({"imap", "pop3"} if kind == "incoming" else {"smtp"}), "invalid_config", "Protocolo inválido.")
            host = text(endpoint.get("host"), "Servidor", 253)
            require(not any(c in host for c in "/\\@?# ") and type(endpoint.get("port")) is int and 1 <= endpoint["port"] <= 65535, "invalid_config", "Servidor ou porta inválidos.")
            require(endpoint.get("security") in {"tls", "starttls"}, "invalid_config", "Use TLS ou STARTTLS obrigatório.")
            text(endpoint.get("username"), "Login", 254)
            auth = endpoint.get("auth", {})
            require(isinstance(auth, dict) and set(auth) <= {"mode", "credential_profile", "credential_entry_path", "password_field", "provider", "callback_mode", "client_id", "client_type", "client_secret_field", "tenant", "callback_port", "redirect_uri"}, "invalid_config", "Credenciais devem ser referências do vault.")
            require(auth.get("mode") in {"password", "oauth2"}, "invalid_config", "Autenticação inválida.")
            for field in ("credential_profile", "credential_entry_path"):
                text(auth.get(field), field)
            if auth["mode"] == "password":
                require(auth.get("password_field", "password") in {"username", "password", "url", "notes"}, "invalid_config", "Campo de senha inválido.")
            else:
                require(auth.get("provider") in {"google", "microsoft"}, "invalid_config", "Provedor OAuth inválido.")
                require(auth.get("client_type", "confidential") in {"public", "confidential"}, "invalid_config", "Tipo de cliente OAuth inválido.")
                require(auth.get("callback_mode") in {"local", "remote"}, "invalid_config", "Callback inválido.")
                text(auth.get("client_id"), "Client ID")
                require(auth.get("client_secret_field", "password") == "password", "invalid_config", "Client Secret deve usar password.")
                require(re.fullmatch(r"[A-Za-z0-9._-]+", auth.get("tenant", "common")) is not None, "invalid_config", "Tenant inválido.")
                require(type(auth.get("callback_port", 8765)) is int and 1024 <= auth.get("callback_port", 8765) <= 65535, "invalid_config", "Porta de callback inválida.")
                if auth["callback_mode"] == "remote":
                    uri = urlsplit(auth.get("redirect_uri", ""))
                    require(uri.scheme == "https" and bool(uri.hostname) and not uri.username and not uri.password and not uri.query and not uri.fragment and uri.path == "/oauth/mcp/email/callback", "invalid_config", "Callback público de e-mail inválido.")
        require(isinstance(account.get("folders"), dict) and account.get("sent_copy", "server") in {"server", "append", "none"}, "invalid_config", "Pastas ou cópia de enviados inválidas.")
        require(set(account["folders"]) <= {"inbox", "sent", "drafts", "trash", "archive"}, "invalid_config", "Pasta especial desconhecida.")
        for folder in account["folders"].values():
            if folder:
                text(folder, "Pasta")
        if account.get("sent_copy") == "append":
            require(account.get("incoming", {}).get("protocol") == "imap" and bool(account["folders"].get("sent")), "invalid_config", "Cópia APPEND exige IMAP e pasta de enviados.")
        if "signature" in account:
            validate_signature(account["signature"])
        monitoring = account.get("monitoring")
        if monitoring is not None:
            require(isinstance(monitoring, dict) and set(monitoring) <= {"enabled", "interval", "instructions", "response_channel", "thread_policy", "activated_at", "filter", "execution", "turn_access", "retention"} and type(monitoring.get("enabled")) is bool, "invalid_config", "Checagem automática inválida.")
            if "retention" in monitoring:
                validate_retention(monitoring["retention"])
            require(monitoring.get("turn_access", RESTRICTED_TURN) in (RESTRICTED_TURN, FULL_TURN),
                    "invalid_config", "Acesso do turno da checagem inválido.")
            if "filter" in monitoring:
                validate_filter(monitoring["filter"])
            if "execution" in monitoring:
                execution = monitoring["execution"]
                require(isinstance(execution, dict) and execution.keys() <= set(EXECUTION_FIELDS), "invalid_config", "Opções de execução da checagem inválidas.")
                for field, value in execution.items():
                    text(value, field, 128)
            if monitoring["enabled"]:
                require(bool(account.get("incoming")), "incoming_required", "Checagem automática exige recebimento IMAP ou POP3.")
                interval_seconds(monitoring.get("interval"))
                instructions = monitoring.get("instructions")
                require(isinstance(instructions, str) and 0 < len(instructions.strip()) <= 10000
                        and len(instructions) <= 10000 and all(ord(c) >= 32 and ord(c) != 127 or c in "\t\n\r" for c in instructions),
                        "invalid_config", "Instruções da checagem inválidas.")
                require(monitoring.get("thread_policy") in {"new", "reuse"}, "invalid_config", "Política de thread inválida.")
                _validate_monitor_channel(monitoring, instructions)
                try:
                    activated = datetime.fromisoformat(str(monitoring.get("activated_at", "")).replace("Z", "+00:00"))
                    require(activated.tzinfo is not None, "invalid_config", "Ativação da checagem inválida.")
                except ValueError:
                    require(False, "invalid_config", "Ativação da checagem inválida.")


def _validate_monitor_channel(monitoring, instructions):
    channel = monitoring.get("response_channel")
    kind = channel.get("type") if isinstance(channel, dict) else None
    if isinstance(kind, str) and kind in WEB_CHANNELS:
        fields = {"type", "value"} | ({"conversation"} if kind == "web_existing" else set())
        require(("execution" in monitoring or monitoring.get("turn_access") == FULL_TURN or monitoring.get("retention", KEEP) != KEEP)
                and channel.keys() == fields and isinstance(channel["value"], str)
                and re.fullmatch(r"[a-f0-9]{64}", channel["value"]) is not None,
                "invalid_config", "Destinatário Web da checagem inválido.")
        if kind == "web_existing":
            require(isinstance(channel["conversation"], str) and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", channel["conversation"]) is not None,
                    "invalid_config", "Conversa Web da checagem inválida.")
        return
    from ...agent_notification.contract import uuid7, validate_event
    from ...rpc import RpcError

    try:
        validate_event({"schema_version": 1, "event_id": uuid7(), "prompt": instructions,
                        "response_channel": channel, "thread_policy": monitoring["thread_policy"]})
    except RpcError as error:
        raise EmailError("invalid_config", "Canal de resposta da checagem inválido.") from error


def validate_roots(root: Path, document: dict) -> None:
    roots = [configured for account in document["accounts"].values() for key in ("readable_roots", "writable_roots") for configured in account[key]]
    if not roots: return
    try:
        system = tomllib.loads((root / "configs" / "onmyoji-system.toml").read_text(encoding="utf-8"))
        workspace = Path(system["codex"]["project_directory"]).expanduser()
        if not workspace.is_absolute(): workspace = root / workspace
        workspace = workspace.resolve()
    except (OSError, ValueError, KeyError) as error:
        from .contracts import EmailError
        raise EmailError("workspace_required", "Configure o workspace antes de autorizar raízes de e-mail.") from error
    require(not workspace.is_relative_to(root.resolve()), "invalid_workspace", "Área de e-mail exige workspace externo ao CODEX_HOME.")
    for configured in roots:
        path = Path(configured).expanduser()
        require(path.is_absolute() and path.resolve().is_relative_to(workspace), "path_not_allowed", "Raízes de e-mail devem ficar no workspace configurado.")


def render_configuration(data: dict) -> str:
    lines = ["schema_version = 1", "", "[defaults]"]
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    for key, value in data["defaults"].items():
        lines.append(f"{key} = {value}")
    for name, account in sorted(data["accounts"].items()):
        prefix = "accounts." + name
        lines.extend(("", f"[{prefix}]"))
        for key in ("enabled", "description", "address", "display_name", "allowed_senders", "readable_roots", "writable_roots", "sent_copy"):
            lines.append(f"{key} = {quote(account[key])}")
        for key in (*SMTP_COPY_FIELDS, "smtp_copy_to"):
            if key in account:
                lines.append(f"{key} = {quote(account[key])}")
        lines.extend(("", f"[{prefix}.folders]"))
        lines.extend(f"{key} = {quote(value)}" for key, value in account["folders"].items())
        for kind in ("incoming", "smtp"):
            if not account.get(kind):
                continue
            lines.extend(("", f"[{prefix}.{kind}]"))
            lines.extend(f"{key} = {quote(value)}" for key, value in account[kind].items() if key != "auth")
            lines.extend(("", f"[{prefix}.{kind}.auth]"))
            lines.extend(f"{key} = {quote(value)}" for key, value in account[kind]["auth"].items())
        signature = account.get("signature")
        if signature is not None:
            lines.extend(("", f"[{prefix}.signature]"))
            lines.extend(f"{key} = {quote(value)}" for key, value in signature.items() if key not in {"image", "images"})
            if "image" in signature:
                lines.extend(("", f"[{prefix}.signature.image]"))
                lines.extend(f"{key} = {quote(value)}" for key, value in signature["image"].items())
            for image in signature.get("images", []):
                lines.extend(("", f"[[{prefix}.signature.images]]"))
                lines.extend(f"{key} = {quote(value)}" for key, value in image.items())
        monitoring = account.get("monitoring")
        if monitoring is not None:
            lines.extend(("", f"[{prefix}.monitoring]"))
            for key in ("enabled", "interval", "instructions", "thread_policy", "activated_at", "turn_access"):
                if key in monitoring:
                    lines.append(f"{key} = {quote(monitoring[key])}")
            if monitoring.get("response_channel"):
                lines.extend(("", f"[{prefix}.monitoring.response_channel]"))
                lines.extend(f"{key} = {quote(value)}" for key, value in monitoring["response_channel"].items())
            if "execution" in monitoring:
                lines.extend(("", f"[{prefix}.monitoring.execution]"))
                lines.extend(f"{key} = {quote(value)}" for key, value in monitoring["execution"].items())
            if "retention" in monitoring:
                lines.extend(("", f"[{prefix}.monitoring.retention]"))
                lines.extend(f"{key} = {quote(value)}" for key, value in monitoring["retention"].items())
            if "filter" in monitoring:
                filters = monitoring["filter"]
                lines.extend(("", f"[{prefix}.monitoring.filter]", f"default = {quote(filters['default'])}"))
                if not filters["rules"]:
                    lines.append("rules = []")
                for rule in filters["rules"]:
                    lines.extend(("", f"[[{prefix}.monitoring.filter.rules]]"))
                    lines.extend(f"{key} = {quote(value)}" for key, value in rule.items())
    return "\n".join(lines) + "\n"
