"""Administra as contas do MCP pelo portal sem devolver segredos do cofre."""
from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
import binascii
import imaplib
import json
from pathlib import Path
import poplib
import socket
import ssl
import sys

from ..configuration import McpConfiguration, McpConfigurationError
from ..credentials.keepass import CredentialError
from .configuration import validate_configuration
from .connections import Connections
from .contracts import EmailError, digest, identifier, require
from .signature import LIMITS, normalize_image, read_image, signature_defaults, store_image, validate_signature


KINDS = ("incoming", "smtp")


def catalog(config: McpConfiguration, document: dict) -> dict:
    """Expõe os campos editáveis e a revisão, inclusive de contas desabilitadas."""
    vaults = config.vault_profile_names()
    accounts = []
    for name, account in sorted(document["accounts"].items()):
        view = {key: account[key] for key in (
            "address", "description", "enabled", "allowed_senders", "readable_roots", "writable_roots", "folders"
        )}
        view.update(name=name, display_name=account.get("display_name", "Conta"), sent_copy=account.get("sent_copy", "server"),
                    monitoring=account.get("monitoring", {}).get("enabled", False))
        view["signature"] = {**signature_defaults(), **account.get("signature", {})}
        for kind in KINDS:
            if endpoint := account.get(kind):
                auth = endpoint["auth"]
                view[kind] = {key: endpoint[key] for key in ("protocol", "host", "port", "security", "username")}
                view[kind]["auth"] = {key: auth[key] for key in ("mode", "credential_profile", "credential_entry_path")}
                view[kind]["vault_missing"] = auth["credential_profile"] not in vaults
        accounts.append(view)
    return {"revision": digest(document), "accounts": accounts, "vaults": vaults}


def endpoint_from_form(kind: str, form: dict, previous: dict, address: str, vaults: list[str]) -> dict:
    """Monta a conexão da tela e preserva os parâmetros do OAuth já configurado."""
    protocol = form.get("protocol", "")
    if protocol == "":
        return {}
    valid = {"imap", "pop3"} if kind == "incoming" else {"smtp"}
    require(protocol in valid, "invalid_protocol", "Selecione um protocolo válido.")
    label = protocol.upper()
    security = form.get("security", "")
    ports = {"imap": (993, 143), "pop3": (995, 110), "smtp": (465, 587)}
    port = form.get("port", "")
    require(not port or port.isascii() and port.isdecimal() and len(port) <= 5, "invalid_port", f"Informe uma porta válida para {label}.")
    previous_auth = previous.get("auth", {})
    auth = previous_auth
    if previous_auth.get("mode") != "oauth2":
        profile = form.get("credential_profile", "")
        entry = form.get("credential_entry_path", "")
        require(profile in vaults and bool(entry), "credential_required", f"Selecione o cofre e informe a entrada KeePass de {label}.")
        if (profile, entry) != (previous_auth.get("credential_profile"), previous_auth.get("credential_entry_path")):
            auth = {"mode": "password", "credential_profile": profile, "credential_entry_path": entry}
    return {"protocol": protocol, "host": form.get("host", ""), "security": security,
            "port": int(port) if port else ports[protocol][security == "starttls"],
            "username": form.get("username") or address, "auth": auth}


def account_from_form(form: dict, previous: dict, vaults: list[str]) -> dict:
    """Atualiza os campos editáveis sem substituir as configurações de checagem."""
    address = form.get("address", "")
    account = {**previous, "address": address, "display_name": form.get("display_name", ""),
               "description": form.get("description", ""), "enabled": previous.get("enabled", False),
               "sent_copy": form.get("sent_copy", "server"),
               "folders": {key: form.get(key, "") for key in ("inbox", "sent", "drafts", "trash", "archive")}}
    for field in ("allowed_senders", "readable_roots", "writable_roots"):
        account[field] = [value.strip() for value in form.get(field, "").splitlines() if value.strip()]
    for kind in KINDS:
        account.pop(kind, None)
        if endpoint := endpoint_from_form(kind, form.get(kind, {}), previous.get(kind, {}), address, vaults):
            account[kind] = endpoint
    if "incoming" not in account:
        require(not account.get("monitoring", {}).get("enabled"), "monitoring_enabled",
                "Desabilite a checagem automática da conta no configurador antes de remover o recebimento.")
    return account


def test_connections(root: Path, account: dict, limits: dict) -> tuple[bool, str]:
    """Testa as conexões selecionadas sem consultar mensagens ou enviar e-mail."""
    connections = Connections(root, account, {**limits, "timeout_seconds": min(10, limits["timeout_seconds"])})
    results = []
    failed = False
    for kind in KINDS:
        if not account.get(kind):
            continue
        label = account[kind]["protocol"].upper()
        try:
            with connections.open(kind):
                results.append(f"{label}: conectado")
            continue
        except socket.gaierror:
            reason = "servidor não encontrado"
        except ssl.SSLCertVerificationError:
            reason = "certificado TLS recusado"
        except TimeoutError:
            reason = "tempo de conexão excedido"
        except CredentialError:
            reason = "confira o perfil e o acesso à entrada KeePass"
        except EmailError as error:
            reason = str(error)
        except (OSError, ValueError, RuntimeError, imaplib.IMAP4.error, poplib.error_proto):
            reason = "confira servidor, TLS e autenticação"
        failed = True
        results.append(f"{label}: {reason.rstrip('.')}")
    return not failed, " · ".join(results) + "."


def save_signature(config: McpConfiguration, document: dict, name: str, form: dict, revision: str) -> dict:
    account = document["accounts"][name]
    require(bool(account.get("smtp")), "smtp_required", "Configure o envio SMTP para definir uma assinatura.")
    signature = {"text": form.get("signature_text", "").replace("\r\n", "\n").replace("\r", "\n")}
    for key in LIMITS:
        value = form.get(key, "")
        require(isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 4,
                "invalid_signature_limit", "Informe limites de imagem válidos.")
        signature[key] = int(value)
    validate_signature(signature)
    previous_image = account.get("signature", {}).get("image")
    offset = form.get("image_offset", "")
    if offset:
        require(isinstance(offset, str) and offset.isascii() and offset.isdecimal() and len(offset) <= 4
                and int(offset) <= len(signature["text"]), "invalid_signature", "Informe uma posição válida para a imagem.")
    if upload := form.get("signature_upload"):
        try:
            data = b64decode(upload, validate=True)
        except (binascii.Error, ValueError) as error:
            raise EmailError("invalid_signature_image", "A imagem enviada não pôde ser lida.") from error
        signature["image"] = store_image(config.root, normalize_image(data, signature))
    elif previous_image and form.get("remove_signature_image") != "1":
        if (previous_image["width"] > signature["max_width"] or previous_image["height"] > signature["max_height"]
                or previous_image["bytes"] > signature["max_kib"] * 1024):
            stored = read_image(config.root, previous_image)
            previous_image = store_image(config.root, normalize_image(stored.data, signature))
        signature["image"] = previous_image
    if "image" in signature and offset:
        signature["image_offset"] = int(offset)
    account["signature"] = signature
    config.save_email(document, expected_revision=revision)
    if image := signature.get("image"):
        return {"message": f"Assinatura salva. Imagem: {image['width']} × {image['height']} px, {image['bytes']} bytes."}
    return {"message": "Assinatura salva."}


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Aplica a revisão exibida no portal às operações de conta."""
    document = config.email()
    validate_configuration(document)
    if action == "status":
        return catalog(config, document)
    if action == "signature_image":
        account = document["accounts"].get(identifier(form.get("name")), {})
        metadata = account.get("signature", {}).get("image")
        require(bool(metadata), "signature_image_missing", "Esta conta não tem imagem de assinatura.")
        image = read_image(config.root, metadata)
        return {"content_type": f"image/{image.subtype}", "image": b64encode(image.data).decode("ascii")}
    revision = form.get("revision")
    require(revision == digest(document), "stale_revision", "As contas mudaram em outra sessão. Reabra E-mail e confira a edição antes de salvar.")
    name = identifier(form.get("name"))
    accounts = document["accounts"]
    previous = accounts.get(name)
    creating = action == "create"
    require((previous is None) == creating, "account_conflict", "Esse nome já está em uso." if creating else "Conta indisponível.")
    if action == "signature_save":
        return save_signature(config, document, name, form, revision)
    if action == "test":
        connected, message = test_connections(config.root, previous, document["defaults"])
        return {"message": message, "connected": connected}
    if action in {"create", "edit"}:
        current = account_from_form(form, previous or {}, config.vault_profile_names())
        message = "Conta cadastrada. Use Testar conexão ou Ativar conta na lista." if creating else "Conta atualizada."
    elif action == "remove":
        require(form.get("confirm") == "1", "confirmation_required", "Confirme a remoção da conta.")
        current = None
        message = "Conta removida. A entrada KeePass e o histórico de submissões foram preservados."
    else:
        current = {**previous, "enabled": action == "enable"}
        message = "Conta ativada." if current["enabled"] else "Conta inativada."
        if not current["enabled"] and current.get("monitoring", {}).get("enabled"):
            current["monitoring"] = {**current["monitoring"], "enabled": False}
            message = "Conta inativada e checagem automática desabilitada."
    removed_smtp = previous and previous.get("smtp") and not (current and current.get("smtp"))
    disabled_smtp = previous and previous.get("smtp") and previous["enabled"] and current and not current["enabled"]
    if removed_smtp or disabled_smtp:
        for dependent, value in accounts.items():
            dependent_account = (current or {}) if dependent == name else value
            monitoring = dependent_account.get("monitoring", {})
            channel = monitoring.get("response_channel", {})
            require(not monitoring.get("enabled") or channel.get("account") != name,
                    "account_in_use", f"Altere a conta SMTP usada na checagem automática de {dependent} antes de continuar.")
    if current is None:
        del accounts[name]
    else:
        accounts[name] = current
        validate_configuration(document)
        if current["enabled"] and (action == "enable" or any(current.get(kind) != previous.get(kind) for kind in KINDS)):
            connected, result = test_connections(config.root, current, document["defaults"])
            require(connected, "connection_failed", result)
    config.save_email(document, expected_revision=revision)
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("action", choices=("status", "create", "edit", "remove", "test", "enable", "disable", "signature_save", "signature_image"))
    args = parser.parse_args()
    try:
        result = dispatch(McpConfiguration(args.home), args.action, json.load(sys.stdin))
        response = {"ok": True, "data": result}
    except EmailError as error:
        response = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except McpConfigurationError as error:
        response = {"ok": False, "error": {"message": str(error)}}
    except (OSError, ValueError, RuntimeError, AttributeError, KeyError, TypeError):
        response = {"ok": False, "error": {"message": "Não foi possível concluir a operação. Confira o runtime e a configuração de e-mail."}}
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
