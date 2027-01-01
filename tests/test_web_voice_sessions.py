"""Sessões de rádio do cliente nativo, entre o painel HTTPS e o Gateway."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import shutil
import ssl
from types import SimpleNamespace
from urllib.request import HTTPSHandler
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations import skills, voice_sessions
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_chat_attachments_http import transfer
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.test_web_voice_replies import wave_bytes
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from webui import start


def test_voice_session_lifetime_is_scoped_to_owner_and_process(tmp_path, monkeypatch):
    gateway = gateway_for(tmp_path)
    now = 0
    monkeypatch.setattr(voice_sessions, "monotonic", lambda: now)
    with closing(gateway.database):
        sessions = voice_sessions.VoiceSessions(gateway)
        for voice, transcribe in ((False, True), (True, False)):
            gateway.settings = replace(gateway.settings, web_audio=replace(
                gateway.settings.web_audio, voice_enabled=voice, transcribe_voice=transcribe))
            with pytest.raises(WebConversationError) as disabled:
                sessions.control("owner", {"action": "open"})
            assert disabled.value.code == "voice_unavailable"
        gateway.settings = replace(gateway.settings, web_audio=replace(
            gateway.settings.web_audio, voice_enabled=True, transcribe_voice=True))
        opened = sessions.control("owner", {"action": "open"})
        identifier = opened["voice_session"]
        heartbeat = {"action": "heartbeat", "voice_session": identifier}
        for server, owner in ((voice_sessions.VoiceSessions(gateway), "owner"), (sessions, "other")):
            with pytest.raises(WebConversationError) as unauthorized:
                server.control(owner, heartbeat)
            assert unauthorized.value.code == "voice_session_expired"
        now += opened["ttl_seconds"] - 1
        assert sessions.control("owner", heartbeat) == opened
        now += 2
        admit = sessions.admission("owner", identifier)
        now += opened["ttl_seconds"] - 2
        with pytest.raises(WebConversationError) as expired:
            admit()
        assert expired.value.code == "voice_session_expired"
        with pytest.raises(WebConversationError):
            sessions.control("owner", heartbeat)


def test_radio_session_https_auth_voice_only_idempotency_and_queue(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_enabled=True, transcribe_voice=True,
        audio_in_bytes=40000, audio_in_extensions="wav"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    cert, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(cert))
    browser, _ = new_browser(HTTPSHandler(context=trust))
    guest, _ = new_browser(HTTPSHandler(context=trust))
    route = "/api/conversations/voice-session"
    with closing(gateway.database), closing(start_web_conversations(gateway)) as daemon, panel(
        php, tmp_path, monkeypatch, tls_context=start._tls_context(cert, key)
    ) as (url, process):
        assert request(guest, url, route)[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, options = request(browser, url, route)
        assert status == 200 and options["csrf"] == csrf
        assert options["voice_replies"] and options["transcribe_voice"]
        assert options["audio_formats"] == ["audio/wav"]
        assert options["limits"]["max_audio_bytes"] == 40000
        assert request(browser, url, route, {"action": "open"})[0] == 403
        assert request(browser, url, route, {"action": "open"}, csrf=csrf, headers={"Origin": "https://other.invalid"})[0] == 403
        assert request(browser, url, route, {"action": "open", "owner": "other"}, csrf=csrf)[0] == 400
        assert request(browser, url, route + "?unused=1")[0] == 400
        assert request(browser, url, route, method="DELETE", csrf=csrf)[0] == 405
        status, opened = request(browser, url, route, {"action": "open"}, csrf=csrf)
        assert status == 200 and opened["ttl_seconds"] == options["ttl_seconds"]
        session = opened["voice_session"]
        heartbeat = {"action": "heartbeat", "voice_session": session}
        assert request(browser, url, route, heartbeat, csrf=csrf) == (200, opened)
        chat = request(browser, url, "/api/conversations", {}, csrf=csrf)[1]["conversation"]["id"]
        files = f"/api/conversations/{chat}/attachments"
        messages = f"/api/conversations/{chat}/messages"

        def note():
            upload = files + "?name=voz.wav&upload_id=" + uuid4().hex
            status, _, staged = transfer(browser, url, upload, method="POST", csrf=csrf, data=wave_bytes())
            assert status == 201
            identifier = staged["attachment"]["id"]
            return {"client_message_id": uuid4().hex, "voice_session": session, "reply_mode": "radio",
                    "attachment_ids": [identifier], "voice_note_ids": [identifier]}

        first = note()
        for change in ({"reply_mode": "audio"}, {"text": "texto"}, {"voice_note_ids": []},
                       {"attachment_ids": []}, {"voice_session": None}, {"block_reply": {}}):
            assert request(browser, url, messages, {**first, **change}, csrf=csrf)[0] == 400
        result = request(browser, url, messages, first, csrf=csrf)
        assert result[0] == 202 and result[1]["message"]["text"] == ""
        assert request(browser, url, messages, first, csrf=csrf) == result
        assert request(browser, url, messages, {**first, "planning": True}, csrf=csrf)[0] == 409
        second = note()
        queued = request(browser, url, messages, second, csrf=csrf)[1]["message"]
        assert queued["id"] != result[1]["message"]["id"]
        ordinary = {"client_message_id": uuid4().hex, "text": "Painel", "reply_mode": "radio"}
        assert request(browser, url, messages, ordinary, csrf=csrf)[0] == 202
        assert len(request(browser, url, messages)[1]["queued_messages"]) == 3

        skill = skills._Skill("a" * 64, "revisao", tmp_path / "SKILL.md", "", None, "")
        monkeypatch.setattr(daemon.server.skills, "_get", lambda **_: ([skill], False))
        monkeypatch.setattr(skills, "_digest", lambda _path: "b" * 64)
        specialist = {"specialist_id": "writer", "work_id": "review", "name": "Revisor", "version": 1, "revision": "rev-1"}
        monkeypatch.setattr(daemon.server.specialists, "resolve", lambda *_: SimpleNamespace(metadata=lambda: specialist))
        selected = {**note(), "skill_ids": [skill.id], "specialist_id": "writer", "work_id": "review"}
        status, payload = request(browser, url, messages, selected, csrf=csrf)
        assert status == 202 and payload["message"]["specialist"] == specialist
        assert payload["message"]["skill_ids"] == [skill.id] and payload["message"]["text"] == ""
        assert all(session not in row[0] for row in gateway.database.execute("SELECT turn_context FROM inbox_items"))
        close = {**heartbeat, "action": "close"}
        assert request(browser, url, route, close, csrf=csrf) == (200, {"closed": True})
        assert request(browser, url, route, close, csrf=csrf) == (200, {"closed": True})
        assert request(browser, url, route, heartbeat, csrf=csrf)[0] == 409
        unsent = note()
        assert request(browser, url, messages, unsent, csrf=csrf) == (409, {"error": {"code": "voice_session_expired"}})
        assert transfer(browser, url, files + "/" + unsent["attachment_ids"][0], method="DELETE", csrf=csrf)[0] == 200
        reopened = request(browser, url, route, {"action": "open"}, csrf=csrf)[1]["voice_session"]
        assert request(browser, url, messages, {**first, "voice_session": reopened}, csrf=csrf) == result
        assert len(request(browser, url, messages)[1]["queued_messages"]) == 4
