"""Verifica o transporte binário e o vínculo dos arquivos entre HTTPS, PHP e o Gateway."""
from contextlib import closing
import http.client
from io import BytesIO
import json
from pathlib import Path
import shutil
import ssl
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPSHandler, Request
from uuid import uuid4

import pytest
from PIL import Image

from onmyoji_daemon.web_conversations.attachments import image_thumbnail
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from webui import start


@pytest.mark.parametrize(("source_format", "mime"), [("JPEG", "image/jpeg"), ("WEBP", "image/webp"), ("GIF", "image/gif")])
def test_thumbnail_uses_first_frame_and_camera_orientation(source_format, mime):
    source = BytesIO()
    with Image.new("RGB", (32, 16), "red") as first:
        options = {}
        if source_format == "JPEG":
            exif = first.getexif()
            exif[274] = 6
            options["exif"] = exif
        elif source_format == "GIF":
            options.update(save_all=True, append_images=[Image.new("RGB", (32, 16), "blue")], duration=100)
        first.save(source, format=source_format, **options)
    source.seek(0)
    with Image.open(BytesIO(image_thumbnail(source, mime))) as thumbnail:
        assert thumbnail.format == "PNG" and thumbnail.n_frames == 1
        assert thumbnail.size == ((16, 32) if source_format == "JPEG" else (32, 16))
        red, _, blue, _ = thumbnail.getpixel((0, 0))
        assert red > 240 and blue < 16
        assert not thumbnail.getexif()


def test_invalid_image_keeps_preview_unavailable():
    with pytest.raises(WebConversationError) as error:
        image_thumbnail(BytesIO(b"arquivo incompleto"), "image/png")
    assert error.value.code == "unsupported_image"


def transfer(browser, url, path, *, data=None, method="GET", csrf=None, headers=None):
    headers = {"Content-Type": "application/octet-stream", **(headers or {})}
    if csrf:
        headers["X-CSRF-Token"] = csrf
    req = Request(url + path, headers=headers, data=data, method=method)
    try:
        response = browser.open(req, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        payload = response.read()
        if response.headers.get_content_type() == "application/json":
            payload = json.loads(payload)
        return response.status, response.headers, payload


def test_files_round_trip_through_authenticated_tls_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(HTTPSHandler(context=trust))
    guest, _ = new_browser(HTTPSHandler(context=trust))
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        catalog = "/api/conversations"
        first = request(browser, url, catalog, {}, csrf=csrf)[1]["conversation"]["id"]
        second = request(browser, url, catalog, {}, csrf=csrf)[1]["conversation"]["id"]
        files = f"{catalog}/{first}/attachments"
        other_files = f"{catalog}/{second}/attachments"
        history = f"{catalog}/{first}/messages"
        name = "Orçamento & revisão β.bin"
        upload = files + "?" + urlencode({"name": name, "upload_id": uuid4().hex})
        assert transfer(guest, url, upload, data=b"x", method="POST")[0] == 401
        assert transfer(browser, url, upload, data=b"x", method="POST")[0] == 403

        # Excede tanto o limite de JSON do proxy como o post_max_size usual do PHP.
        binary = bytes(range(256)) * 32769
        status, _, receipt = transfer(browser, url, upload, data=binary, method="POST", csrf=csrf)
        assert status == 201
        large = receipt["attachment"]
        assert large["size"] == len(binary) and large["name"] == name
        assert transfer(browser, url, upload, data=binary, method="POST", csrf=csrf)[2]["attachment"]["id"] == large["id"]
        empty = transfer(browser, url, files + "?name=vazio.txt", data=b"", method="POST", csrf=csrf)[2]["attachment"]
        original = BytesIO()
        Image.new("RGBA", (1200, 600), (32, 64, 96, 128)).save(original, format="PNG")
        png = original.getvalue()
        image = transfer(browser, url, files + "?name=amostra.png", data=png, method="POST", csrf=csrf)[2]["attachment"]
        assert image["media_type"] == "image/png"
        picture = f"{files}/{image['id']}"
        assert transfer(browser, url, picture + "?view=thumbnail")[0] == 404
        removed = transfer(browser, url, files + "?name=removido.txt", data=b"rascunho", method="POST", csrf=csrf)[2]["attachment"]
        assert transfer(browser, url, f"{files}/{removed['id']}", method="DELETE", csrf=csrf)[0] == 200
        assert request(browser, url, files)[1]["attachments"] == []

        payload = {"client_message_id": uuid4().hex, "attachment_ids": [large["id"], empty["id"], image["id"]]}
        status, accepted = request(browser, url, history, payload, csrf=csrf)
        assert status == 202
        assert [a["id"] for a in accepted["message"]["attachments"]] == payload["attachment_ids"]
        assert request(browser, url, history, payload, csrf=csrf) == (status, accepted)
        assert {a["name"] for a in request(browser, url, files)[1]["attachments"]} == {name, "vazio.txt", "amostra.png"}
        assert request(browser, url, other_files)[1]["attachments"] == []
        download = f"{files}/{large['id']}"
        assert transfer(guest, url, download)[0] == 401
        assert transfer(browser, url, f"{other_files}/{large['id']}")[0] == 404
        assert transfer(browser, url, download, method="DELETE", csrf=csrf)[0] == 409
        status, headers, content = transfer(browser, url, download)
        assert status == 200 and content == binary
        assert headers.get_content_type() == "application/octet-stream"
        assert headers["Content-Disposition"].startswith("attachment;")
        assert "filename*=UTF-8''" + quote(name, safe="") in headers["Content-Disposition"]
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert transfer(browser, url, f"{files}/{empty['id']}")[2] == b""
        status, headers, content = transfer(browser, url, f"{files}/{image['id']}")
        assert status == 200 and content == png and headers.get_content_type() == "application/octet-stream"
        for view in ("thumbnail", "image"):
            params = "?view=" + view
            assert transfer(guest, url, picture + params)[0] == 401
            assert transfer(browser, url, f"{other_files}/{image['id']}" + params)[0] == 404
            assert transfer(browser, url, download + params)[0] == 415
            status, headers, content = transfer(browser, url, picture + params)
            assert status == 200 and headers.get_content_type() == "image/png"
            assert headers["Content-Disposition"] == "inline" and headers["X-Content-Type-Options"] == "nosniff"
            assert "no-store" in [value.strip() for value in headers["Cache-Control"].split(",")]
            with Image.open(BytesIO(content)) as displayed:
                assert displayed.size == ((320, 160) if view == "thumbnail" else (1200, 600))
                assert displayed.getpixel((0, 0))[3] == 128
            if view == "image":
                assert content == png
        assert transfer(browser, url, picture + "?view=inline")[0] == 400

        # O proxy recusa um corpo declarado acima da cota sem esperar os bytes.
        with closing(http.client.HTTPSConnection("127.0.0.1", urlsplit(url).port, context=trust, timeout=5)) as conn:
            conn.request("POST", upload, headers={"Content-Length": str(gateway.settings.max_attachment_bytes + 1)})
            with conn.getresponse() as response:
                assert response.status == 413
                assert response.headers.get_content_type() == "application/json"
                assert json.load(response) == {"error": {"code": "attachment_too_large"}}
