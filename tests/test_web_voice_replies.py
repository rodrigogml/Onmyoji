"""Síntese da resposta final pelo EccoVox e entrega do áudio no histórico autenticado."""
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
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
from onmyoji_daemon.web_conversations import narration, voice_segments
from tests.test_web_chat_attachments_http import transfer
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


def wave_bytes(rate=8000):
    sample = BytesIO()
    with wave.open(sample, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", ""))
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


def test_radio_only_adapts_long_prose_and_keeps_component_preferences(tmp_path, monkeypatch):
    gateway = SimpleNamespace(settings=SimpleNamespace(root=tmp_path),
                              _execution_model_catalog=lambda **_: {"example-mini": (["low"], "low", None)})
    voice = replace(AudioPolicy(), voice_max_text=125, narration_table="omit", narration_mermaid="mention")
    intro = "Concluí a análise dos dados que você me pediu e encontrei 2 falhas."
    end = "Minha recomendação é que você reinicie o Gateway antes de testar novamente."
    blocks = [
        {"type": "markdown", "text": f"**{intro}**\n\n| Nome |\n| --- |\n| Oculto |\n"},
        {"type": "mermaid", "source": "flowchart LR\nA-->B"},
        {"type": "text", "text": end},
        {"type": "question", "question": "Confirma?", "options": [{"label": "Sim"}]},
    ]
    calls = []

    def adapt(root, payload, *_args, **kwargs):
        calls.append(payload)
        result = root / "output.json"
        result.write_text(json.dumps({"parts": ["**Encontrei 2 falhas.**", "Reinicie o Gateway e teste."]}),
                          encoding="utf-8")
        return kwargs["read_output"](result)

    monkeypatch.setattr(narration, "adapt_message", adapt)
    assert narration.prepare_narration(gateway, voice, "Teste.", None, radio=True) == "Teste."
    assert narration.prepare_narration(gateway, voice, "", blocks).startswith(intro)
    assert not calls
    speech = narration.prepare_narration(gateway, voice, "", blocks, radio=True)
    assert speech == ("Encontrei 2 falhas.\n\nHá um diagrama no chat.\n\nReinicie o Gateway e teste."
                      "\n\nConfirma? Opções: Sim. Responda no chat.")
    assert len(calls) == 1 and calls[0]["trechos"] == [intro, end]
    assert 0 < calls[0]["meta_caracteres"] < voice.voice_max_text


@pytest.mark.parametrize("output", ["inválido", '{"parts":[]}', '{"parts":[" "]}',
                                    '{"parts":["Custo de 15."]}', '{"parts":["Custo de 12,50."]}'])
def test_radio_rejects_corrupt_adaptation_or_changed_numbers(tmp_path, monkeypatch, output):
    gateway = SimpleNamespace(settings=SimpleNamespace(root=tmp_path),
                              _execution_model_catalog=lambda **_: {"example-mini": (["low"], "low", None)})
    voice = replace(AudioPolicy(), voice_max_text=15)
    original = "O custo foi de 12,50 com entrega até 13/03."

    def adapt(root, *_args, **kwargs):
        result = root / "output.json"
        result.write_text(output, encoding="utf-8")
        return kwargs["read_output"](result)

    monkeypatch.setattr(narration, "adapt_message", adapt)
    assert narration.prepare_narration(gateway, voice, original, None, radio=True) == original


@pytest.mark.parametrize("level", ["summary", "detail"])
def test_radio_fallback_reads_components_without_model(level):
    gateway = SimpleNamespace(_execution_model_catalog=lambda **_: {})
    voice = replace(AudioPolicy(), narration_question=level, narration_chart=level, narration_grid=level,
                    narration_mermaid="detail", narration_html="detail")
    blocks = [
        {"type": "grid", "columns": ["Nome"], "rows": [["A"], ["B"], ["C"], ["D"]],
         "accepted_changes": [{"row": 0, "column": 0, "value": "Alterado"}]},
        {"type": "chart", "unit": "kg", "values": [
            {"label": "A", "value": 2}, {"label": "B", "value": 1}, {"label": "C", "value": 4}]},
        {"type": "question", "question": "Quais?", "multiple": True, "options": [{"label": "Primeiro"}]},
        {"type": "question", "question": "Observações?", "free_text": True, "answered": "id"},
        {"type": "html", "source": "<div>Resultado</div><script>oculto</script>"},
        {"type": "mermaid", "source": "x" * 9000, "description": "Fluxo"},
        {"type": "unknown"},
    ]
    speech = narration.prepare_narration(gateway, voice, "", blocks, radio=True)
    assert "A grade no chat tem 4 linhas." in speech
    assert "B: 1 kg" in speech and "C: 4 kg" in speech
    assert "Resultado" in speech and "oculto" not in speech and "O diagrama Fluxo." in speech
    assert "Observações?" in speech and "A pergunta já foi respondida." in speech
    if level == "detail":
        assert "Nome: Alterado" in speech and "As demais linhas estão no chat." in speech
        assert "A: 2 kg" in speech and "Você pode escolher mais de uma opção." in speech
    else:
        assert "Alterado" not in speech and "A: 2 kg" not in speech and "Primeiro" not in speech


def test_empty_model_description_preserves_component_caption(tmp_path, monkeypatch):
    gateway = SimpleNamespace(settings=SimpleNamespace(root=tmp_path),
                              _execution_model_catalog=lambda **_: {"example-mini": (["low"], "low", None)})
    monkeypatch.setattr(narration, "adapt_message", lambda *args, **kwargs: [""])
    blocks = [{"type": "mermaid", "description": "Fluxo", "source": "graph LR\nA-->B"}]
    assert narration.prepare_narration(gateway, AudioPolicy(), "", blocks, radio=True) == "O diagrama Fluxo."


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


@pytest.mark.parametrize("case", ["complete", "unavailable", "quota", "stop", "manual"])
def test_radio_worker_publishes_one_player_and_preserves_text_when_split(tmp_path, monkeypatch, case):
    gateway = gateway_for(tmp_path)
    config = McpConfiguration(tmp_path)
    profiles = config.eccovox()
    profiles["defaults"]["max_text_characters"] = 20
    config.save_eccovox(profiles)
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_enabled=True, voice_format="wav",
        voice_max_text=20 if case == "manual" else 200,
        audio_out_bytes=1000 if case == "quota" else 0))
    monkeypatch.setattr(gateway, "_execution_model_catalog", lambda **_: {})
    requests = []
    worker = WebVoiceReplies(gateway)

    def generate(_service, _profile, speech, media_format, **_kwargs):
        requests.append(speech)
        assert media_format == "wav" and 0 < len(speech) <= 20
        if len(requests) == 2 and case == "unavailable":
            raise OSError
        if case == "stop":
            worker.close()
        return wave_bytes()

    monkeypatch.setattr(EccoVoxService, "speech_bytes", generate)
    owner = "1" * 64
    text = "Início do relato. Conclusão final."
    with closing(gateway.database):
        store = gateway.store
        chat = store.web_create(owner)["id"]
        store.web_submit(owner, chat, uuid4().hex, "Pergunta", reply_mode="audio" if case == "manual" else "radio")
        finish(store, chat, text)
        assert worker.process_next()
        answer = store.web_history(owner, chat)["messages"][-1]
        assert answer["text"] == text
        if case == "stop":
            assert requests == ["Início do relato."]
            assert answer["voice_state"] == "pending" and "attachments" not in answer
            assert not list(gateway.settings.project.rglob("*.blob"))
            return
        assert not worker.process_next()
        assert answer["voice_state"] == "ready"
        attachment, = answer["attachments"]
        assert answer["narration_attachment_id"] == attachment["id"]
        assert answer["narration_excerpt"] is (case != "complete")
        assert attachment["name"] == ("Resposta.wav" if case == "complete" else "Trecho da resposta.wav")
        assert requests == (["Início do relato."] if case == "manual" else ["Início do relato.", "Conclusão final."])
        path, = gateway.settings.project.rglob("*.blob")
        with wave.open(str(path), "rb") as audio:
            assert audio.getnframes() == (800 if case == "complete" else 400)


@pytest.mark.parametrize(("text", "limit", "spoken", "excerpt"), [
    ("Pergunta?", 9, ["Pergunta?"], False),
    ("Antes! Depois?", 10, ["Antes!", "Depois?"], False),
    ("Antes\nDepois", 6, ["Antes", "Depois"], False),
    ("Um dois três", 7, ["Um dois", "três"], False),
    ("Abcdef", 3, ["Abc", "def"], False),
    ("123456789", 1, ["1"], True),
])
def test_radio_speech_segments(text, limit, spoken, excerpt):
    calls = []

    def render(_profile, speech, *_args, **_kwargs):
        calls.append(speech)
        return wave_bytes()

    voice = replace(AudioPolicy(), voice_format="wav", voice_max_text=limit)
    audio, partial = voice_segments.synthesize(SimpleNamespace(speech_bytes=render), voice, text, radio=True,
                                               maximum=100_000, stopped=lambda: False)
    assert calls == spoken
    assert partial is excerpt
    with wave.open(BytesIO(audio), "rb") as stream:
        assert stream.getnframes() == 400 * len(spoken)


@pytest.mark.parametrize("media_format", ["mp3", "flac"])
def test_radio_compressed_segments_have_one_playable_track(tmp_path, media_format):
    converter = shutil.which("ffmpeg")
    if not converter:
        pytest.skip("FFmpeg indisponível.")
    hidden = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    sample = tmp_path / f"sample.{media_format}"
    subprocess.run([converter, "-nostdin", "-v", "error", "-i", "pipe:0", str(sample)],
                   input=wave_bytes(), check=True, **hidden)
    service = SimpleNamespace(root=tmp_path, speech_bytes=lambda *args, **kwargs: sample.read_bytes())
    voice = replace(AudioPolicy(), voice_format=media_format, voice_max_text=8)
    audio, excerpt = voice_segments.synthesize(service, voice, "Começo. Fim.", radio=True, maximum=100_000,
                                              stopped=lambda: False)
    assert not excerpt and not list((tmp_path / "tmp/web-ui").glob("voice-*"))
    output = tmp_path / f"result.{media_format}"
    output.write_bytes(audio)
    decoded = subprocess.run([converter, "-nostdin", "-v", "error", "-i", str(output), "-f", "s16le", "pipe:1"],
                             capture_output=True, check=True, **hidden)
    assert len(decoded.stdout) == 2 * 400 * 2


def test_radio_keeps_first_excerpt_without_converter(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_segments.shutil, "which", lambda _: None)
    service = SimpleNamespace(root=tmp_path, speech_bytes=lambda *args, **kwargs: b"MP3")
    voice = replace(AudioPolicy(), voice_max_text=8)
    result = voice_segments.synthesize(service, voice, "Começo. Fim.", radio=True, maximum=100, stopped=lambda: False)
    assert result == (b"MP3", True)


@pytest.mark.parametrize(("limit", "text"), [(0, "Olá"), (5, None), (5, " ")])
def test_invalid_speech_does_not_start_synthesis(limit, text):
    with pytest.raises(ValueError, match="Texto ou limite"):
        voice_segments.synthesize(SimpleNamespace(), replace(AudioPolicy(), voice_max_text=limit), text,
                                  radio=True, maximum=100_000, stopped=lambda: False)


@pytest.mark.parametrize("problem", ["rate", "truncated", "missing", "invalid"])
def test_radio_never_joins_unusable_wave_segments(problem):
    first = wave_bytes()
    second = {"rate": wave_bytes(16_000), "truncated": first[:-2], "missing": b"", "invalid": b"invalid"}
    responses = iter([first, second[problem]])
    service = SimpleNamespace(speech_bytes=lambda *args, **kwargs: next(responses))
    voice = replace(AudioPolicy(), voice_format="wav", voice_max_text=8)
    result = voice_segments.synthesize(service, voice, "Começo. Fim.", radio=True, maximum=100_000, stopped=lambda: False)
    assert result == (first, True)


def test_radio_drops_oversized_encoding_and_cleans_temporary_files(tmp_path, monkeypatch):
    def oversize(command, *, cwd, **_kwargs):
        (cwd / command[-1]).write_bytes(b"X" * 101)

    monkeypatch.setattr(voice_segments.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(voice_segments.subprocess, "run", oversize)
    service = SimpleNamespace(root=tmp_path, speech_bytes=lambda *args, **kwargs: b"MP3")
    voice = replace(AudioPolicy(), voice_max_text=8)
    result = voice_segments.synthesize(service, voice, "Começo. Fim.", radio=True, maximum=100, stopped=lambda: False)
    assert result == (b"MP3", True) and not list((tmp_path / "tmp/web-ui").glob("voice-*"))
