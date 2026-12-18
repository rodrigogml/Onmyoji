"""Reprodução de áudio pelo painel HTTPS, inclusive busca por faixa em navegadores móveis."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import shutil
import ssl
from urllib.request import HTTPSHandler
from uuid import uuid4
import wave

import pytest

from onmyoji_daemon.mcp.eccovox.service import EccoVoxError, EccoVoxService
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_chat_attachments_http import transfer
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from webui import start


def test_audio_ranges_through_authenticated_lan_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    cert, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(cert))
    browser, _ = new_browser(HTTPSHandler(context=trust))
    guest, _ = new_browser(HTTPSHandler(context=trust))
    source = BytesIO()
    with wave.open(source, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "PCM"))
        audio.writeframes(b"\0\x01" * 16000)
    sound = source.getvalue()
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(cert, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        catalog = "/api/conversations"
        first = request(browser, url, catalog, {}, csrf=csrf)[1]["conversation"]["id"]
        second = request(browser, url, catalog, {}, csrf=csrf)[1]["conversation"]["id"]
        files = f"{catalog}/{first}/attachments"
        status, _, staged = transfer(browser, url, files + "?name=voz.wav", method="POST", csrf=csrf, data=sound)
        assert status == 201 and staged["attachment"]["media_type"] == "audio/wav"
        identifier = staged["attachment"]["id"]
        path = f"{files}/{identifier}?view=audio"
        assert transfer(browser, url, path)[0] == 404
        message = {"client_message_id": uuid4().hex, "attachment_ids": [identifier]}
        assert request(browser, url, f"{catalog}/{first}/messages", message, csrf=csrf)[0] == 202
        for private, expected in ((guest, 401), (browser, 404)):
            suffix = path if private is guest else f"{catalog}/{second}/attachments/{identifier}?view=audio"
            assert transfer(private, url, suffix, headers={"Range": "bytes=0-1"})[0] == expected
        status, headers, payload = transfer(browser, url, path)
        assert status == 200 and payload == sound
        assert headers["Content-Type"] == "audio/wav" and headers["Content-Disposition"] == "inline"
        assert headers["Accept-Ranges"] == "bytes" and headers["X-Content-Type-Options"] == "nosniff"
        last = len(sound) - 1
        for requested, initial, end in (("0-1", 0, 1), ("192-", 192, last), ("-3", len(sound) - 3, last)):
            status, headers, payload = transfer(browser, url, path, headers={"Range": "bytes=" + requested})
            assert status == 206 and payload == sound[initial:end + 1]
            assert headers["Content-Range"] == f"bytes {initial}-{end}/{len(sound)}"
        status, headers, payload = transfer(browser, url, path, headers={"Range": f"bytes={len(sound)}-"})
        assert status == 416 and headers["Content-Range"] == f"bytes */{len(sound)}"
        assert payload["error"]["code"] == "range_not_satisfiable"


@pytest.mark.parametrize("older_launcher", [False, True])
def test_draft_transcription_through_authenticated_lan_panel(tmp_path, monkeypatch, older_launcher):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_profile="fixture", voice_enabled=False, audio_in_bytes=40_000))
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    certificate, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(HTTPSHandler(context=trust))
    guest, _ = new_browser(HTTPSHandler(context=trust))
    direct_route = "/api/conversations/transcribe"
    route = "/api/conversations/draft-transcription/attachments" if older_launcher else direct_route
    if older_launcher:
        original_forward = start._ProxyHandler._forward
        # O áudio só passa pelo proxy se for tratado como upload binário.
        monkeypatch.setattr(start, "MAX_BODY_BYTES", 16 * 1024)

        def forward(handler):
            if handler.path.partition("?")[0] == direct_route:
                handler.send_error(404)
                return
            original_forward(handler)

        monkeypatch.setattr(start._ProxyHandler, "do_POST", forward)
    source = BytesIO()
    with wave.open(source, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "PCM"))
        audio.writeframes(b"\0\x01" * 16000)
    sound = source.getvalue()
    recordings = []

    def transcribe(_self, profile, path):
        recording = Path(path)
        assert profile == "fixture"
        assert recording.suffix == ".wav" and recording.read_bytes() == sound
        recordings.append(recording)
        if len(recordings) == 2:
            raise EccoVoxError("timeout", "EccoVox demorou a responder.")
        return {"text": "Primeira linha.\nSegunda linha."}

    monkeypatch.setattr(EccoVoxService, "transcribe", transcribe)
    with closing(gateway.database), closing(start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        if older_launcher:
            assert transfer(browser, url, direct_route, method="POST", data=sound, csrf=csrf)[0] == 404
        assert transfer(browser, url, route)[0] == 405
        assert transfer(guest, url, route, method="POST", data=sound)[0] == 401
        assert transfer(browser, url, route, method="POST", data=sound)[0] == 403
        assert transfer(browser, url, route, method="POST", data=b"", csrf=csrf)[0] == 415
        assert transfer(browser, url, route, method="POST", data=b"not an audio", csrf=csrf)[0] == 415
        assert transfer(browser, url, route, method="POST", data=sound * 2, csrf=csrf)[0] == 413
        assert not recordings

        status, _, result = transfer(browser, url, route, method="POST", data=sound, csrf=csrf)
        assert status == 200 and result == {"text": "Primeira linha.\nSegunda linha."}
        status, _, result = transfer(browser, url, route, method="POST", data=sound, csrf=csrf)
        assert status == 503 and result == {"error": {"code": "transcription_unavailable"}}
        assert len(recordings) == 2 and all(not path.parent.exists() for path in recordings)
        assert request(browser, url, "/api/conversations")[1]["conversations"] == []
