"""MIME e arquivos de atividade, restritos às raízes autorizadas."""
from __future__ import annotations

from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid, getaddresses, formataddr
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import mimetypes
import os
import re

from .contracts import require, smtp_mailbox_key, text
from .signature import read_image, signature_images


class PlainHTML(HTMLParser):
    """Extrai texto sem interpretar recursos, links ou scripts."""
    def __init__(self):
        super().__init__(); self.parts = []; self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}: self.hidden += 1
        if tag in {"p", "br", "div", "li"}: self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}: self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def parse_message(raw: bytes, maximum: int) -> EmailMessage:
    require(len(raw) <= maximum, "message_too_large", "Mensagem excede o limite configurado.")
    return BytesParser(policy=policy.default).parsebytes(raw)


def attachment_parts(message: EmailMessage) -> list:
    result = []
    def visit(part):
        if part.get_content_disposition() == "attachment" or part.get_filename() or part.get_content_type() == "message/rfc822":
            result.append(part)
        elif part.is_multipart():
            for child in part.iter_parts(): visit(child)
        elif part.get("Content-ID"):
            result.append(part)
    visit(message)
    return result


def part_bytes(part) -> bytes:
    if part.get_content_type() == "message/rfc822":
        return b"\r\n".join(item.as_bytes(policy=policy.SMTP) for item in part.get_payload())
    return part.get_payload(decode=True) or b""


def metadata(message: EmailMessage) -> dict:
    return {key: str(message.get(header, "")) for key, header in
            (("subject", "Subject"), ("from", "From"), ("to", "To"), ("cc", "Cc"),
             ("date", "Date"), ("message_id", "Message-ID"), ("in_reply_to", "In-Reply-To"))}


def content(message: EmailMessage, limit: int) -> dict:
    body = message.get_body(preferencelist=("plain", "html"))
    decoded = ""
    if body is not None:
        raw = body.get_payload(decode=True) or b""
        try: decoded = raw.decode(body.get_content_charset() or "utf-8", errors="replace")
        except LookupError: decoded = raw.decode("utf-8", errors="replace")
        if body.get_content_type() == "text/html":
            parser = PlainHTML(); parser.feed(decoded); decoded = "".join(parser.parts)
    return {**metadata(message), "text": decoded[:limit], "truncated": len(decoded) > limit,
            "untrusted_content": True, "attachments": attachments(message)}


def attachments(message: EmailMessage) -> list[dict]:
    return [{"attachment_id": str(index), "filename": part.get_filename() or "attachment",
             "content_type": part.get_content_type(), "content_id": str(part.get("Content-ID", "")),
             "bytes": len(part_bytes(part))} for index, part in enumerate(attachment_parts(message), 1)]


def authorized_path(value: str, roots: list[str], *, reading: bool) -> Path:
    value = text(value, "Caminho", 4096)
    path = Path(value).expanduser()
    require(path.is_absolute(), "path_not_allowed", "Use um caminho absoluto dentro das raízes autorizadas.")
    require(not path.is_symlink(), "path_not_allowed", "O arquivo não pode ser um link simbólico.")
    resolved = path.resolve()
    allowed = [Path(root).expanduser().resolve() for root in roots]
    require(bool(allowed) and any(resolved.is_relative_to(root) and resolved != root for root in allowed), "path_not_allowed", "Caminho fora das raízes autorizadas.")
    if reading: require(resolved.is_file(), "file_not_found", "Arquivo de entrada não encontrado.")
    else: require(not resolved.exists(), "file_exists", "O destino já existe; escolha outro arquivo.")
    return resolved


def write_file(path: Path, data: bytes) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL impede sobrescrita inclusive se o destino mudar após a validação.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream: stream.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"output_path": str(path), "bytes": len(data)}


def addresses(values, label: str) -> list[str]:
    require(isinstance(values, list) and len(values) <= 100, "invalid_address", f"{label} deve ser uma lista de até 100 endereços.")
    for value in values: text(value, label, 400)
    parsed = getaddresses(values)
    require(len(parsed) == len(values) and all(address and "@" in address and not any(c.isspace() for c in address) for _, address in parsed), "invalid_address", f"{label} inválido.")
    return [address for _, address in parsed]


def apply_automatic_cc(message: EmailMessage, addresses: list[str]) -> None:
    """Acrescenta as cópias visíveis que ainda não aparecem em Para ou Cc."""
    current = message.get_all("Cc", [])
    visible = {smtp_mailbox_key(value) for _, value in getaddresses([*message.get_all("To", []), *current]) if "@" in value}
    additions = []
    for address in addresses:
        key = smtp_mailbox_key(address)
        if key not in visible:
            additions.append(address)
            visible.add(key)
    if additions:
        if current:
            del message["Cc"]
        message["Cc"] = ", ".join([*map(str, current), *additions])


def _body_text(part: EmailMessage) -> str:
    data = part.get_payload(decode=True) or b""
    try:
        return data.decode(part.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _replace_body(part: EmailMessage, value: str, subtype: str) -> None:
    headers = [(key, part[key]) for key in ("Content-ID", "Content-Location", "Content-Disposition", "Content-Language") if key in part]
    part.set_content(value, subtype=subtype)
    for key, header in headers:
        part[key] = header


def apply_signature(root: Path, message: EmailMessage, signature: dict, limits: dict) -> None:
    """Acrescenta o rodapé no envio, preservando alternativas MIME e anexos do rascunho."""
    text_footer = signature.get("text", "")
    assets = [(read_image(root, item), item["offset"], make_msgid()) for item in signature_images(signature)]
    if not text_footer and not assets:
        return
    require(all(len(asset.data) <= limits["max_attachment_bytes"] for asset, _, _ in assets), "attachment_too_large",
            "Uma imagem da assinatura excede o limite de anexos da conta. Recorte-a ou remova-a no painel.")
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    if plain is None and html is None:
        plain = EmailMessage(policy=message.policy)
        plain.set_content("")
        if message.get_content_subtype() != "mixed":
            message.make_mixed()
        message.get_payload().insert(0, plain)
    original_plain = _body_text(plain) if plain is not None else ""
    if plain is not None and text_footer:
        separator = "\n\n" if original_plain.strip() else ""
        _replace_body(plain, original_plain.rstrip("\r\n") + separator + text_footer, "plain")
    if html is None and not assets:
        return
    pieces = []
    start = 0
    for asset, offset, cid in assets:
        image = (f'<img src="cid:{cid[1:-1]}" alt="Assinatura" width="{asset.width}" height="{asset.height}" '
                 'style="vertical-align:middle;max-width:100%;height:auto">')
        if offset is None:
            offset = len(text_footer)
            image = f"<br>\n{image}" if text_footer else image
        pieces.extend((escape(text_footer[start:offset]).replace("\n", "<br>\n"), image))
        start = offset
    pieces.append(escape(text_footer[start:]).replace("\n", "<br>\n"))
    footer = f'\n<div class="onmyoji-signature">{"".join(pieces)}</div>\n'
    if html is None:
        plain.add_alternative(escape(original_plain).replace("\n", "<br>\n") + footer, subtype="html")
        html = plain.get_payload()[-1]
    else:
        original_html = _body_text(html)
        closing = re.search(r"</(?:body|html)\s*>", original_html, re.IGNORECASE)
        offset = closing.start() if closing else len(original_html)
        _replace_body(html, original_html[:offset] + footer + original_html[offset:], "html")
    if assets:
        related = next((part for part in message.walk()
                        if part.get_content_type() == "multipart/related" and any(child is html for child in part.iter_parts())), html)
        for index, (asset, _, cid) in enumerate(assets, 1):
            extension = "jpg" if asset.subtype == "jpeg" else "png"
            related.add_related(asset.data, maintype="image", subtype=asset.subtype, cid=cid,
                                filename=f"assinatura-{index}.{extension}", disposition="inline")


def inline_images(account: dict, args: dict, limits: dict, attachment_cache: dict[str, bytes] | None = None) -> list[tuple[Path, str, bytes, str, str]]:
    """Lê imagens inline autorizadas e valida seus CIDs antes de compor a parte MIME relacionada."""
    values = args.get("inline_images", [])
    require(isinstance(values, list) and len(values) <= 100, "invalid_argument", "Lista de imagens inline inválida.")
    result = []; content_ids = set()
    for value in values:
        require(isinstance(value, dict) and set(value) == {"path", "content_id"}, "invalid_argument", "Imagem inline inválida.")
        content_id = value["content_id"]
        require(isinstance(content_id, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", content_id) is not None, "invalid_content_id", "Content-ID de imagem inline inválido.")
        require(content_id not in content_ids, "duplicate_content_id", "Content-ID de imagem inline repetido.")
        path = authorized_path(value["path"], account["readable_roots"], reading=True)
        mime = mimetypes.guess_type(path.name)[0]
        require(mime is not None and mime.startswith("image/"), "invalid_inline_image", "Arquivo inline deve ser uma imagem reconhecida.")
        data = attachment_cache[str(path)] if attachment_cache is not None else path.read_bytes()
        require(len(data) <= limits["max_attachment_bytes"], "attachment_too_large", "Imagem inline excede o limite configurado.")
        main, sub = mime.split("/", 1)
        result.append((path, content_id, data, main, sub)); content_ids.add(content_id)
    return result


def compose(account: dict, args: dict, limits: dict, attachment_cache: dict[str, bytes] | None = None) -> tuple[EmailMessage, list[str]]:
    message = EmailMessage(policy=policy.SMTP)
    sender = args.get("from_address", account["address"])
    addresses([sender], "Remetente")
    require(sender.casefold() in {v.casefold() for v in [account["address"], *account["allowed_senders"]]}, "sender_not_allowed", "Remetente não configurado nesta conta.")
    message["From"] = formataddr((account["display_name"], sender))
    recipients = []
    for key in ("to", "cc", "bcc"):
        values = args.get(key, [])
        recipients += addresses(values, key)
        if values and key != "bcc": message[key.title()] = ", ".join(values)
    require(bool(recipients), "recipient_required", "Informe pelo menos um destinatário.")
    message["Subject"] = text(args.get("subject", "(sem assunto)"), "Assunto", 998)
    message["Date"] = formatdate(localtime=False); message["Message-ID"] = make_msgid()
    body = args.get("text", "")
    require(isinstance(body, str), "invalid_body", "Corpo textual inválido.")
    message.set_content(body)
    html = args.get("html")
    images = inline_images(account, args, limits, attachment_cache)
    require(not images or isinstance(html, str) and bool(html), "html_required", "Imagens inline exigem corpo HTML.")
    if html:
        require(isinstance(html, str), "invalid_body", "Corpo HTML inválido.")
        for _, content_id, _, _, _ in images:
            require(f"cid:{content_id}" in html, "inline_image_not_referenced", "Corpo HTML não referencia uma imagem inline.")
        message.add_alternative(html, subtype="html")
        html_part = message.get_payload()[-1]
        for path, content_id, data, main, sub in images:
            html_part.add_related(data, maintype=main, subtype=sub, cid=f"<{content_id}>", filename=path.name, disposition="inline")
    for key, header in (("in_reply_to", "In-Reply-To"), ("references", "References")):
        if args.get(key): message[header] = text(args[key], header, 4000)
    paths = args.get("attachments", [])
    require(isinstance(paths, list) and len(paths) <= 100, "invalid_argument", "Lista de anexos inválida.")
    total = sum(len(data) for _, _, data, _, _ in images)
    require(total <= limits["max_message_bytes"], "message_too_large", "Imagens inline excedem o limite configurado.")
    for value in paths:
        path = authorized_path(value, account["readable_roots"], reading=True)
        require(path.stat().st_size <= limits["max_attachment_bytes"], "attachment_too_large", "Anexo excede o limite configurado.")
        data = attachment_cache[str(path)] if attachment_cache is not None else path.read_bytes()
        total += len(data)
        require(len(data) <= limits["max_attachment_bytes"] and total <= limits["max_message_bytes"], "message_too_large", "Anexos excedem o limite configurado.")
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        main, sub = mime.split("/", 1)
        message.add_attachment(data, maintype=main, subtype=sub, filename=path.name)
    require(len(message.as_bytes()) <= limits["max_message_bytes"], "message_too_large", "Mensagem MIME excede o limite configurado.")
    return message, list(dict.fromkeys(recipients))
