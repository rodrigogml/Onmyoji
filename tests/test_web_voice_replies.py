"""Síntese da resposta final pelo EccoVox e entrega do áudio no histórico autenticado."""
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import shutil
import threading
import time
from subprocess import TimeoutExpired
from types import SimpleNamespace
from uuid import uuid4
import wave

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.eccovox.service import EccoVoxService
from onmyoji_daemon.execution_gateway.media_policy import AudioPolicy
from onmyoji_daemon.telegram import Gateway
from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.web_conversations.voice import WebVoiceReplies
from onmyoji_daemon.web_conversations import narration
from tests.test_web_chat_attachments_http import transfer
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


def wave_bytes():
    sample = BytesIO()
    with wave.open(sample, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(b"\0\0" * 400)
    return sample.getvalue()


@pytest.mark.parametrize("timeout", [True, False])
def test_narration_preserves_prose_and_obeys_block_preferences(tmp_path, monkeypatch, timeout):
    gateway = SimpleNamespace(settings=SimpleNamespace(root=tmp_path),
                              _execution_model_catalog=lambda **_: {"example-mini": (["low"], "low", None)})
    voice = replace(AudioPolicy(), narration_image="omit", narration_table="detail")
    blocks = [
        {"type": "markdown", "text": "**Começo.**\n\n```python\nprint(123)\n```\n"},
        {"type": "image", "caption": "Imagem omitida"},
        {"type": "table", "caption": "Medidas", "columns": ["Altura"], "rows": [["20 metros"]]},
        {"type": "question", "question": "Confirma?", "options": [{"label": "Sim"}], "free_text": True},
    ]

    def adapt(_root, payload, *_args, **_kwargs):
        assert [item["bloco"]["type"] for item in payload["blocos"]] == ["table"]
        if timeout:
            raise TimeoutExpired("model", 1)
        return ["A altura é de 20 metros."]

    monkeypatch.setattr(narration, "adapt_message", adapt)
    speech = narration.prepare_narration(gateway, voice, "", blocks)
    assert speech.startswith("Começo.\n\nHá um trecho de código no chat.")
    assert "Imagem omitida" not in speech and "print(123)" not in speech
    assert ("Altura: 20 metros" if timeout else "A altura é de 20 metros.") in speech
    assert "Confirma? Opções: Sim. Você pode escrever sua resposta." in speech


def finish(store, chat, text):
    item = store.next_input("web:" + chat, 0)
    execution = store.reserve("web:" + chat, 0, item["id"], 30)
    store.bind(execution, "epoch", "thread", uuid4().hex)
    store.operation_result(store.operation(item["id"], execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", text, "final", "text", False)


@pytest.mark.parametrize("manual", [False, True])
def test_web_audio_reply_is_synthesized_and_served_within_its_conversation(tmp_path, monkeypatch, manual):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP indisponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_enabled=True, voice_profile="teste", voice_format="wav",
        voice_language="pt-BR", voice_name="voz-local"))
    monkeypatch.setattr(gateway, "_wake_worker", lambda _id: None)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    data = wave_bytes()
    started, release = threading.Event(), threading.Event()
    requests = []

    class Speech(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            started.set()
            release.wait(5)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    browser, _ = new_browser()
    guest, _ = new_browser()
    with closing(gateway.database), ThreadingHTTPServer(("127.0.0.1", 0), Speech) as ecco:
        config = McpConfiguration(tmp_path)
        profile = config.eccovox()
        profile["profiles"]["teste"] = {
            "enabled": True, "description": "Voz de teste", "base_url": f"http://127.0.0.1:{ecco.server_port}",
            "readable_roots": [str(gateway.settings.project)], "writable_roots": [str(gateway.settings.project)],
        }
        config.save_eccovox(profile)
        thread = threading.Thread(target=ecco.serve_forever, daemon=True)
        thread.start()
        try:
            with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
                csrf = csrf_from(sign_in(browser, url, server=process))
                chat, other = [request(browser, url, "/api/conversations", {}, csrf=csrf)[1]["conversation"]["id"] for _ in range(2)]
                path = f"/api/conversations/{chat}"
                assert request(browser, url, path + "/attachments")[1]["voice_replies"] is True
                mode = "text" if manual else "audio"
                post = {"text": "Responda.", "client_message_id": uuid4().hex, "reply_mode": mode}
                status, receipt = request(browser, url, path + "/messages", post, csrf=csrf)
                assert status == 202 and receipt["message"].get("reply_mode", "text") == mode
                assert request(browser, url, path + "/messages", post, csrf=csrf) == (status, receipt)
                assert request(browser, url, path + "/messages", {**post, "reply_mode": "audio" if manual else "text"}, csrf=csrf)[0] == 409
                finish(gateway.store, chat, "**Resposta** em português.")
                if manual:
                    reply = request(browser, url, path + "/messages")[1]["messages"][-1]
                    assert reply["role"] == "assistant"
                    assert "voice_state" not in reply
                    reading_request = {"read_message_id": reply["id"]}
                    assert request(browser, url, "/api/conversations/" + other + "/messages", reading_request, csrf=csrf)[0] == 404
                    assert request(browser, url, path + "/messages", reading_request, csrf="invalid")[0] == 403
                    assert request(browser, url, path + "/messages", {**reading_request, "text": "incompatível"}, csrf=csrf)[0] == 400
                    status, reading = request(browser, url, path + "/messages", reading_request, csrf=csrf)
                    assert status == 202, reading
                    assert request(browser, url, path + "/messages", reading_request, csrf=csrf)[0] == 202
                assert started.wait(5)
                reply = request(browser, url, path + "/messages")[1]["messages"][-1]
                assert reply["role"] == "assistant" and reply["voice_state"] == "pending"
                assert reply["text"] == "**Resposta** em português."
                release.set()
                deadline = time.monotonic() + 5
                while reply["voice_state"] == "pending" and time.monotonic() < deadline:
                    reply = request(browser, url, path + "/messages/" + reply["id"])[1]["message"]
                    time.sleep(.05)
                assert reply["voice_state"] == "ready"
                if manual:
                    assert request(browser, url, path + "/messages", reading_request, csrf=csrf)[1]["message"]["voice_state"] == "ready"
                file, = reply["attachments"]
                assert file["media_type"] == "audio/wav" and file["size"] == len(data)
                assert request(browser, url, path + "/attachments")[1]["attachments"] == [file]
                route = "/attachments/" + file["id"] + "?view=audio"
                status, headers, payload = transfer(browser, url, path + route)
                assert status == 200 and payload == data and headers.get_content_type() == "audio/wav"
                assert transfer(guest, url, path + route)[0] == 401
                assert transfer(browser, url, "/api/conversations/" + other + route)[0] == 404
                assert requests == [("/v1/audio/speech", {"input":"Resposta em português.", "responseFormat":"wav",
                                                          "voice":"voz-local", "language":"pt-BR", "speed":1.0})]
                assert WebVoiceReplies(gateway).process_next() is False
        finally:
            release.set()
            ecco.shutdown()
            thread.join(5)


@pytest.mark.parametrize("failure", ["disabled", "invalid_audio", "retention", "unavailable"])
def test_voice_fallback_preserves_completed_text_without_leaking_blobs(tmp_path, monkeypatch, failure):
    gateway = gateway_for(tmp_path)
    gateway.settings = replace(gateway.settings,
        web_audio=replace(gateway.settings.web_audio, voice_enabled=failure != "disabled", voice_format="wav"),
        web_files=replace(gateway.settings.web_files, max_retained_attachment_bytes=1 if failure == "retention" else 1024))

    def synthesize(*_args, **_kwargs):
        if failure == "unavailable":
            raise OSError
        return b"invalid audio" if failure == "invalid_audio" else wave_bytes()

    monkeypatch.setattr(EccoVoxService, "speech_bytes", synthesize)
    with closing(gateway.database):
        store = gateway.store
        owner = "1" * 64
        chat = store.web_create(owner)["id"]
        store.web_submit(owner, chat, uuid4().hex, "Pergunta", reply_mode="audio")
        finish(store, chat, "Resposta preservada.")
        assert WebVoiceReplies(gateway).process_next()
        answer = store.web_history(owner, chat)["messages"][-1]
        assert answer["voice_state"] == "unavailable" and answer["text"] == "Resposta preservada."
        assert "attachments" not in answer and not list(gateway.settings.project.rglob("*.blob"))


def test_voice_intent_survives_restart_and_deletion_during_synthesis(tmp_path, monkeypatch):
    first = gateway_for(tmp_path)
    settings = replace(first.settings, web_audio=replace(first.settings.web_audio, voice_enabled=True, voice_format="wav"))
    owner = "1" * 64
    with closing(first.database):
        chat = first.store.web_create(owner)["id"]
        first.store.web_submit(owner, chat, uuid4().hex, "Pergunta", reply_mode="audio")
        finish(first.store, chat, "Primeira resposta")
        assert first.store.web_history(owner, chat)["messages"][-1]["voice_state"] == "pending"
    gateway = Gateway(settings)
    with closing(gateway.database):
        store = gateway.store
        worker = WebVoiceReplies(gateway)
        monkeypatch.setattr(EccoVoxService, "speech_bytes", lambda *_args, **_kwargs: wave_bytes())
        assert worker.process_next()
        first_reply = store.web_history(owner, chat)["messages"][-1]
        assert first_reply["voice_state"] == "ready" and len(first_reply["attachments"]) == 1
        assert not worker.process_next()

        other = store.web_create(owner)
        store.web_submit(owner, other["id"], uuid4().hex, "Outra pergunta", reply_mode="audio")
        finish(store, other["id"], "Segunda resposta")

        def remove_before_return(*_args, **_kwargs):
            current = store.web_history(owner, other["id"])["conversation"]
            store.web_delete(owner, other["id"], revision=current["revision"])
            return wave_bytes()

        monkeypatch.setattr(EccoVoxService, "speech_bytes", remove_before_return)
        assert worker.process_next()
        assert not worker.process_next()
        assert store.web_history(owner, chat)["messages"][-1] == first_reply
        assert len(list(settings.project.rglob("*.blob"))) == 1
