"""Verifica a imagem normalizada e a assinatura MIME sem contactar um servidor real."""
from base64 import b64encode
from contextlib import nullcontext
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from io import BytesIO
from unittest.mock import Mock

from PIL import Image
import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.email import messages, web
from onmyoji_daemon.mcp.email.contracts import EmailError
from onmyoji_daemon.mcp.email.service import EmailService
from onmyoji_daemon.mcp.email.signature import normalize_image, read_image, signature_defaults, store_image


def image_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGBA", (800, 400), (20, 45, 75, 180)).save(output, format="PNG")
    return output.getvalue()


def test_signature_save_resize_serve_and_remove(tmp_path):
    config = McpConfiguration(tmp_path)
    config.credentials_path.parent.mkdir(parents=True)
    config.credentials_path.write_text('[profiles.local]\nvault = "cofre"\n', encoding="utf-8")
    web.dispatch(config, "create", {
        "revision": web.dispatch(config, "status", {})["revision"], "name": "conta",
        "address": "conta@example.test", "display_name": "Conta", "description": "Suporte",
        "smtp": {"host": "mail.example.test", "security": "tls", "credential_profile": "local",
                 "credential_entry_path": "e-mail/conta", "protocol": "smtp"},
    })
    fields = {"name": "conta", "signature_text": "Equipe\r\nContato"}

    def save(**changes):
        return web.dispatch(config, "signature_save", {**fields, **changes, "revision": web.dispatch(config, "status", {})["revision"]})

    save(signature_upload=b64encode(image_bytes()).decode(), image_offset="6", max_height="50")
    signature = config.email()["accounts"]["conta"]["signature"]
    assert signature["text"] == "Equipe\nContato"
    assert signature["image_offset"] == 6
    assert (signature["image"]["width"], signature["image"]["height"], signature["image"]["type"]) == (400, 200, "png")
    path, = (tmp_path / "configs/mcp/email/signatures").iterdir()
    assert path.read_bytes() == read_image(tmp_path, signature["image"]).data
    assert web.dispatch(config, "signature_image", {"name": "conta"})["content_type"] == "image/png"

    legacy = config.email()
    old_limits = {**signature_defaults(), "max_width": 1000, "max_height": 500}
    old_image = store_image(tmp_path, normalize_image(image_bytes(), old_limits))
    assert (old_image["width"], old_image["height"]) == (800, 400)
    legacy["accounts"]["conta"]["signature"].update(max_width=1000, max_height=500, image=old_image)
    config.save_email(legacy)
    save(image_offset="6")
    updated = config.email()["accounts"]["conta"]["signature"]
    assert updated["image"] == signature["image"]
    assert (updated["max_width"], updated["max_height"], updated["max_kib"]) == (600, 200, 120)
    save(remove_signature_image="1", signature_text="")
    assert "image" not in config.email()["accounts"]["conta"]["signature"]
    with pytest.raises(EmailError, match="não tem imagem"):
        web.dispatch(config, "signature_image", {"name": "conta"})


def test_signature_is_applied_to_smtp_and_retries_keep_the_original_result(tmp_path, monkeypatch):
    config = McpConfiguration(tmp_path)
    document = config.email()
    signature = {**signature_defaults(), "text": "Equipe 🐱 <Akuma>", "image_offset": 8,
                 "image": store_image(tmp_path, normalize_image(image_bytes(), signature_defaults()))}
    document["accounts"]["conta"] = {
        "enabled": True, "description": "Suporte", "address": "conta@example.test", "display_name": "Conta",
        "allowed_senders": [], "readable_roots": [], "writable_roots": [], "sent_copy": "server", "folders": {},
        "smtp": {"protocol": "smtp", "host": "mail.example.test", "port": 465, "security": "tls", "username": "conta",
                 "auth": {"mode": "password", "credential_profile": "local", "credential_entry_path": "e-mail/conta"}},
        "signature": signature,
    }
    config.save_email(document)
    smtp = Mock()
    smtp.sendmail.return_value = {}
    monkeypatch.setattr("onmyoji_daemon.mcp.email.service.Connections", lambda *_args: Mock(open=lambda _kind: nullcontext(smtp)))
    args = {"confirm": True, "request_id": "id-estavel", "to": ["destino@example.test"], "text": "Olá, <equipe>."}
    service = EmailService(tmp_path)
    original_result = service.invoke("conta", "send_message", args)
    raw = smtp.sendmail.call_args.args[2]
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert "Equipe 🐱 <Akuma>" in message.get_body(("plain",)).get_content()
    html = message.get_body(("html",)).get_content()
    assert "Equipe 🐱<img" in html and "> &lt;Akuma&gt;</div>" in html
    assert "Olá, &lt;equipe&gt;." in html
    inline, = [part for part in message.walk() if part.get_content_type() == "image/png"]
    assert f'cid:{inline["Content-ID"][1:-1]}' in html
    assert inline.get_content_disposition() == "inline"

    document = config.email()
    document["accounts"]["conta"]["signature"]["text"] = "Nova assinatura"
    config.save_email(document)
    assert service.invoke("conta", "send_message", args) == original_result
    assert smtp.sendmail.call_count == 1


def test_signature_appends_to_existing_related_body_without_touching_attachments(tmp_path):
    message = EmailMessage()
    message.set_content("Corpo do rascunho")
    message.add_alternative('<html><body><img src="cid:legado"></body></html>', subtype="html")
    message.get_payload()[-1].add_related(b"imagem inicial", "image", "png", cid="<legado>")
    message.add_attachment(b"arquivo original", "application", "octet-stream", filename="original.txt")
    signature = {**signature_defaults(), "image": store_image(tmp_path, normalize_image(image_bytes(), signature_defaults()))}
    messages.apply_signature(tmp_path, message, signature, {"max_attachment_bytes": 1024 * 1024})
    related = message.get_body(("related",))
    assert len(list(related.iter_parts())) == 3
    html = message.get_body(("html",)).get_content()
    assert 'src="cid:legado"' in html and html.index("onmyoji-signature") < html.index("</body>")
    attachment, = list(message.iter_attachments())
    assert attachment.get_payload(decode=True) == b"arquivo original"


def test_invalid_image_cannot_be_stored():
    with pytest.raises(EmailError, match="Não foi possível abrir a imagem"):
        normalize_image(b"<svg></svg>", signature_defaults())
