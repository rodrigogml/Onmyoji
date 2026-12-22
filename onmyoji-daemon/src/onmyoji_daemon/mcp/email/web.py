"""Administra as contas do MCP pelo portal sem devolver segredos do cofre."""
from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
import binascii
from functools import cache
import imaplib
import json
from pathlib import Path
import poplib
import re
import socket
import ssl
import sys

from ...public_hosts.oauth import callback_origin
from ..configuration import McpConfiguration, McpConfigurationError
from ..credentials.keepass import CredentialError
from ..oauth_broker import EMAIL_CALLBACK_PATH
from .configuration import SMTP_COPY_FIELDS, smtp_copy_list, smtp_copy_recipients, validate_configuration
from .connections import Connections
from .contracts import EmailError, digest, identifier, require
from .signature import (
    MAX_SIGNATURE_IMAGES, MAX_SOURCE_BYTES, MAX_UPLOAD, normalize_image, read_image, read_preview,
    signature_defaults, signature_image_limits, signature_images, stage_preview, store_image, validate_signature,
)
from .web_monitoring import monitor_editor, monitoring_from_form


KINDS = ("incoming", "smtp")


def catalog(config: McpConfiguration, document: dict) -> dict:
    """Expõe os campos editáveis e a revisão, inclusive de contas desabilitadas."""
    @cache
    def remote_callback() -> str | None:
        """Consulta o daemon uma vez por listagem que contenha OAuth remoto."""
        origin = callback_origin(config.root)
        return origin + EMAIL_CALLBACK_PATH if origin else None

    vaults = config.vault_profile_names()
    accounts = []
    for name, account in sorted(document["accounts"].items()):
        view = {key: account[key] for key in (
            "address", "description", "enabled", "allowed_senders", "readable_roots", "writable_roots", "folders"
        )}
        cc, bcc = smtp_copy_recipients(account)
        view.update(name=name, display_name=account.get("display_name", "Conta"), sent_copy=account.get("sent_copy", "server"),
                    smtp_copy_cc=cc, smtp_copy_bcc=bcc, monitoring=account.get("monitoring", {}).get("enabled", False))
        if view["monitoring"]:
            view["monitoring_interval"] = account["monitoring"]["interval"]
        view["signature"] = {**signature_defaults(), **account.get("signature", {})}
        for kind in KINDS:
            if endpoint := account.get(kind):
                auth = endpoint["auth"]
                view[kind] = {key: endpoint[key] for key in ("protocol", "host", "port", "security", "username")}
                view[kind]["auth"] = {key: auth[key] for key in ("mode", "credential_profile", "credential_entry_path")}
                if auth["mode"] == "oauth2" and auth["callback_mode"] == "remote":
                    expected = remote_callback()
                    view[kind]["auth"]["callback_url"] = expected
                    if expected:
                        view[kind]["auth"]["redirect_matches"] = auth["redirect_uri"] == expected
                view[kind]["vault_missing"] = auth["credential_profile"] not in vaults
        accounts.append(view)
    return {"revision": digest(document), "accounts": accounts, "vaults": vaults, "signature_limits": signature_image_limits()}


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
    if "smtp_copy_to" in form and "smtp_copy_bcc" not in form:
        form = {**form, "smtp_copy_bcc": form["smtp_copy_to"]}
    for field, label in SMTP_COPY_FIELDS.items():
        if field not in form:
            continue
        values = smtp_copy_list([part.strip() for part in re.split(r"[,\r\n]", form[field]) if part.strip()], label)
        if values:
            require(bool(account.get("smtp")), "smtp_required", "Configure o envio SMTP para definir as cópias automáticas.")
            account[field] = values
        else:
            account.pop(field, None)
        if field == "smtp_copy_bcc":
            account.pop("smtp_copy_to", None)
    if "incoming" not in account:
        require(not account.get("monitoring", {}).get("enabled"), "monitoring_enabled",
                "Desabilite a checagem automática da conta antes de remover o recebimento.")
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


def prepare_signature_image(root: Path, name: str, form: dict) -> dict:
    """Processa o arquivo original e vincula o resultado à sessão que iniciou o recorte."""
    upload = form.get("upload", "")
    require(re.fullmatch(r"[a-f0-9]{32}", upload) is not None, "invalid_signature_image", "Envie a imagem original novamente.")
    path = root / "tmp" / "web-ui" / f"email-signature-input-{upload}"
    require(not path.is_symlink(), "invalid_signature_image", "Envie a imagem original novamente.")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SOURCE_BYTES + 1)
    except OSError as error:
        raise EmailError("signature_input_unavailable", "O servidor não conseguiu ler o arquivo recebido. Tente inserir a imagem novamente.") from error
    fields = ("x", "y", "width", "height")
    require(all(isinstance(form.get(key), str) and re.fullmatch(r"[0-9]{1,8}", form[key]) for key in fields),
            "invalid_signature_crop", "As coordenadas do recorte são inválidas. Use Selecionar tudo ou ajuste as alças.")
    crop = {key: int(form[key]) for key in fields}
    image = normalize_image(data, signature_image_limits(), crop)
    try:
        ticket, metadata = stage_preview(root, name, form["scope"], image)
    except OSError as error:
        raise EmailError("signature_preview_unavailable", "O servidor não conseguiu gravar a prévia. Confira o espaço e o acesso em tmp/web-ui e tente novamente.") from error
    return {"ticket": ticket, **metadata}


def save_signature_images(root: Path, name: str, previous: dict, signature: dict, form: dict) -> None:
    """Valida a ordem inteira antes de publicar os ativos usados pelo novo rodapé."""
    try:
        items = json.loads(form["signature_items"])
    except ValueError as error:
        raise EmailError("invalid_signature", "A lista de imagens é inválida. Reabra o editor e tente novamente.") from error
    require(isinstance(items, list) and len(items) <= MAX_SIGNATURE_IMAGES, "invalid_signature",
            f"Use até {MAX_SIGNATURE_IMAGES} imagens na assinatura.")
    saved = {asset["sha256"]: asset for asset in signature_images(previous)}
    staged = {}
    signature["images"] = []
    for item in items:
        require(isinstance(item, dict) and set(item) in ({"ticket", "offset"}, {"asset", "offset"}),
                "invalid_signature", "A referência de uma imagem é inválida. Reinsira a imagem antes de salvar.")
        if "ticket" in item:
            image = read_preview(root, name, form["scope"], item["ticket"])
            metadata = image.metadata()
            staged[metadata["sha256"]] = image
        else:
            asset = item["asset"]
            require(isinstance(asset, str) and asset in saved, "invalid_signature",
                    "A imagem salva não pertence a esta conta. Reinsira a imagem antes de salvar.")
            metadata = saved[asset]
            if (metadata["width"] > signature["max_width"] or metadata["height"] > signature["max_height"]
                    or metadata["bytes"] > signature["max_kib"] * 1024):
                image = normalize_image(read_image(root, metadata).data, signature)
                metadata = image.metadata()
                staged[metadata["sha256"]] = image
        signature["images"].append({**metadata, "offset": item["offset"]})
    validate_signature(signature)
    for image in staged.values():
        store_image(root, image)


def save_signature(config: McpConfiguration, document: dict, name: str, form: dict, revision: str) -> dict:
    account = document["accounts"][name]
    require(bool(account.get("smtp")), "smtp_required", "Configure o envio SMTP para definir uma assinatura.")
    signature = signature_defaults()
    signature["text"] = form.get("signature_text", "").replace("\r\n", "\n").replace("\r", "\n")
    validate_signature(signature)
    if "signature_items" in form:
        save_signature_images(config.root, name, account.get("signature", {}), signature, form)
        account["signature"] = signature
        config.save_email(document, expected_revision=revision)
        return {"message": "Assinatura salva."}
    require(not account.get("signature", {}).get("images"), "invalid_signature",
            "Recarregue o painel para editar a assinatura com múltiplas imagens.")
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
        require(len(data) <= MAX_UPLOAD, "signature_image_too_large", "Recarregue o painel para preparar esta imagem.")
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
    if action == "monitor_editor":
        name = identifier(form.get("name"))
        require(name in document["accounts"], "account_conflict", "Conta indisponível.")
        return monitor_editor(config, name, document, digest(document))
    if action in {"signature_image", "signature_prepare"}:
        name = identifier(form.get("name"))
        account = document["accounts"].get(name, {})
        if action == "signature_prepare":
            require(bool(account.get("smtp")), "smtp_required", "Configure o envio SMTP para definir uma assinatura.")
            return prepare_signature_image(config.root, name, form)
        if ticket := form.get("ticket"):
            require(bool(account.get("smtp")), "smtp_required", "Configure o envio SMTP para definir uma assinatura.")
            image = read_preview(config.root, name, form["scope"], ticket)
        else:
            asset = form.get("asset", "")
            metadata = next((item for item in signature_images(account.get("signature", {}))
                             if not asset or item["sha256"] == asset), None)
            require(bool(metadata), "signature_image_missing", "Esta conta não tem imagem de assinatura com essa referência.")
            image = read_image(config.root, metadata)
        return {"content_type": f"image/{image.subtype}", "image": b64encode(image.data).decode("ascii")}
    revision = form.get("revision")
    require(revision == digest(document), "stale_revision", "As contas mudaram em outra sessão. Reabra E-mail e confira a edição antes de salvar.")
    name = identifier(form.get("name"))
    accounts = document["accounts"]
    previous = accounts.get(name)
    creating = action == "create"
    require((previous is None) == creating, "account_conflict", "Esse nome já está em uso." if creating else "Conta indisponível.")
    if action == "monitor_save":
        monitoring = monitoring_from_form(config.root, accounts, previous, form)
        accounts[name] = {**previous, "monitoring": monitoring}
        config.save_email(document, expected_revision=revision)
        return {"message": "Checagem automática configurada." if monitoring["enabled"] else "Configuração salva com a checagem desativada."}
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
    parser.add_argument("action", choices=("status", "create", "edit", "remove", "test", "enable", "disable",
                                           "signature_save", "signature_image", "signature_prepare", "monitor_editor", "monitor_save"))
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
