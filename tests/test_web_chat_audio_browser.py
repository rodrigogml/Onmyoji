"""Valida gravação, escuta e resposta de voz com Chromium, PHP e Gateway locais."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import shutil
import threading
import wave

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.web_conversations.voice import EccoVoxService
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


AUDIO_CHECK = r"""
    const devices = function () {
        window.micCalls = 0;
        window.micMode = 'denied';
        window.testStreams = [];
        const createUrl = URL.createObjectURL.bind(URL);
        URL.createObjectURL = blob => { window.draftBlob = blob; return createUrl(blob); };
        window.sentPayloads = [];
        window.failFirstVoiceSend = true;
        const transport = window.fetch.bind(window);
        window.fetch = (input, options) => {
            if (options?.method === 'POST' && new URL(input, location.href).pathname.endsWith('/messages')) {
                sentPayloads.push(JSON.parse(options.body));
                if (sentPayloads.length === 1 && window.failFirstVoiceSend) return Promise.resolve(new Response('{}', {status:503}));
            }
            return transport(input, options);
        };
        navigator.mediaDevices.getUserMedia = async () => {
            micCalls++;
            if (micMode === 'denied') throw new DOMException('denied', 'NotAllowedError');
            if (micMode === 'waiting') await new Promise(resolve => { window.grantMicrophone = resolve; });
            const context = new AudioContext();
            const tone = context.createOscillator();
            const destination = context.createMediaStreamDestination();
            tone.connect(destination);
            tone.start();
            await context.resume();
            testStreams.push(destination.stream);
            return destination.stream;
        };
    };
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source:'(' + devices + ')()'});
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:640, deviceScaleFactor:1, mobile:false});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    const q = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const click = async selector => {
        const result = await command('Runtime.evaluate', {expression:q(selector) + '.click()', userGesture:true});
        if (result.exceptionDetails) throw Error(result.exceptionDetails.text);
    };
    const select = async name => {
        await click('[data-chat-show="threads"]');
        const row = "Array.from(document.querySelectorAll('[data-chat-thread]')).find(e => e.textContent.includes(" + JSON.stringify(name) + "))";
        await waitFor(row, 'A conversa ainda não está na lista: ' + name);
        await evaluate(row + '.click()');
        await waitFor(q('[data-chat-title]') + '.textContent === ' + JSON.stringify(name), 'A conversa selecionada não abriu.');
    };
    const mic = '[data-chat-record]', finish = '[data-chat-recording-finish]', discard = '[data-chat-recording-discard]';
    const send = '[data-chat-send]', preview = '[data-chat-draft-files] audio';
    const operator = '.chat-message-user audio', assistant = '.chat-message-assistant audio';
    const startRecording = async () => {
        await click(mic);
        await waitFor("!document.querySelector('[data-chat-recording-time]').hidden", 'A gravação não começou.');
        await new Promise(resolve => setTimeout(resolve, 700));
    };
    const listen = async selector => {
        const result = await command('Runtime.evaluate', {expression:q(selector) + '.play()', awaitPromise:true, userGesture:true});
        if (result.exceptionDetails) throw Error('O player não conseguiu reproduzir o áudio: ' + result.exceptionDetails.exception?.description);
        await waitFor(q(selector) + '.currentTime > 0', 'O player não avançou.');
        await evaluate(q(selector) + '.pause()');
    };
    await waitFor(q(mic) + ' && !' + q(mic) + '.disabled', 'O microfone não ficou disponível.');
    if (await evaluate('micCalls') !== 0) throw Error('A página pediu microfone sem ação do operador.');
    await select('Voz principal');
    await click(mic);
    await waitFor(q('#portal-notifications') + '.textContent.includes("microfone")', 'A recusa de permissão não foi informada.');
    await evaluate("window.micMode = 'waiting'");
    await click(mic);
    await select('Outra conversa');
    await evaluate("grantMicrophone()");
    await waitFor("testStreams.length === 1 && testStreams[0].getTracks()[0].readyState === 'ended'", 'Uma autorização atrasada manteve o microfone ativo.');
    await evaluate("window.micMode = 'record'");
    await startRecording();
    await click(discard);
    await waitFor("testStreams.at(-1).getTracks()[0].readyState === 'ended' && !document.querySelector('[data-chat-draft-files] audio')", 'Descartar manteve áudio ou microfone ativo.');
    await startRecording();
    await select('Voz principal');
    if (await evaluate('Boolean(' + q(preview) + ')')) throw Error('A gravação foi anexada à conversa errada.');
    await select('Outra conversa');
    await waitFor(q(preview) + "?.src.startsWith('blob:')", 'A conversa de origem perdeu a gravação.');
    await click('[data-chat-remove-file]');
    await select('Voz principal');
    await click('[data-chat-conversation-menu]');
    const replies = '[data-chat-voice-replies]';
    await waitFor('!' + q(replies) + '.hidden', 'A opção de resposta falada não apareceu com o perfil configurado.');
    await click(replies);
    await startRecording();
    if (await evaluate(q(send) + '.disabled')) throw Error('O botão deve permitir consultar o que falta para enviar com o microfone aberto.');
    await click(send);
    await waitFor("/gravação/i.test(document.querySelector('#portal-notifications [data-portal-notification=warning]')?.textContent) && sentPayloads.length === 0 && !document.querySelector('[data-chat-recording-time]').hidden", 'Tentar enviar durante a gravação deve explicar o bloqueio, sem interrompê-la.');
    await click(finish);
    await waitFor(q(preview) + ' && !' + q(send) + '.disabled', 'O áudio concluído não entrou no rascunho.');
    await listen(preview);
    await evaluate("(() => {const blob = window.draftBlob;"
        + "const transfer = new DataTransfer(); transfer.items.add(new File([blob], 'arquivo.webm', {type:blob.type}));"
        + "document.querySelector('[data-chat-timeline]').dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer}));})()");
    await waitFor("document.querySelectorAll('[data-chat-draft-files] audio').length === 2", 'O áudio importado não entrou como anexo.');
    await click(send);
    await waitFor("sentPayloads.length === 1 && document.querySelector('#portal-notifications [data-portal-notification=error]')?.textContent.includes('indisponível') && !document.querySelector('[data-chat-input]').readOnly", 'O rascunho não ficou disponível após falha de transporte.');
    await click(send);
    await waitFor(q(operator) + '?.src.endsWith("?view=audio")', 'A mensagem de voz não apareceu no histórico.');
    if (!await evaluate("JSON.stringify(sentPayloads[0]) === JSON.stringify(sentPayloads[1]) && sentPayloads[1].reply_mode === 'audio'"
        + " && sentPayloads[1].voice_note_ids.length === 1 && sentPayloads[1].voice_note_ids[0] === sentPayloads[1].attachment_ids[0]"
        + " && sentPayloads[1].attachment_ids.length === 2 && document.querySelector('.chat-message-user [data-chat-audio-name]').textContent === 'Mensagem de voz'")) {
        throw Error('O retry perdeu a identidade do envio ou confundiu um arquivo importado com a fala do operador.');
    }
    await waitFor(q('.chat-message-assistant') + '?.textContent.includes("Resposta falada")', 'O texto não apareceu enquanto o áudio era sintetizado.');
    await waitFor(q(assistant) + '?.src.endsWith("?view=audio")', 'O áudio do assistente não foi atualizado após a síntese.');
    await listen(operator);
    await listen(assistant);
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth")) throw Error('O player excedeu a largura do celular.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor("document.querySelectorAll('[data-chat-files-list] audio').length === 3", 'Os áudios não apareceram nos arquivos da conversa.');
    await command('Page.reload');
    await waitFor(q(assistant) + ' && ' + q(operator), 'Recarregar perdeu um dos áudios.');
    if (!await evaluate(q(replies) + ".getAttribute('aria-checked') === 'true' && micCalls === 0")) throw Error('A preferência ou permissão não foi preservada corretamente.');
    for (const type of ['keyDown', 'keyUp']) {
        await command('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    }
    await waitFor(`!${q('[data-chat]')}.hasAttribute('data-chat-has-conversation') && !${q(mic)}.disabled`,
        'O compositor sem conversa deve manter a gravação disponível.');
    await evaluate("window.micMode = 'record'; window.failFirstVoiceSend = false;");
    await startRecording();
    await click(finish);
    await waitFor(q(preview) + ` && !${q('[data-chat]')}.hasAttribute('data-chat-has-conversation')`,
        'Gravar áudio deve preencher o rascunho, sem criar conversa.');
    await click(send);
    await waitFor(`${q('[data-chat]')}.hasAttribute('data-chat-has-conversation') && ${q(operator)}?.src.endsWith('?view=audio')
        && sentPayloads.at(-1).text === '' && sentPayloads.at(-1).voice_note_ids.length === 1`,
        'Enviar a primeira gravação deve criar a conversa com a mensagem de voz.');
"""


def test_web_voice_records_locally_and_plays_both_directions(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    gateway.settings = replace(gateway.settings, voice_enabled=True, voice_profile="fixture", voice_format="wav")
    store = gateway.store
    pending_read = threading.Event()
    detail = store.web_message

    def read_message(*args, **kwargs):
        message = detail(*args, **kwargs)
        if message.get("voice_state") == "pending":
            pending_read.set()
        return message

    def complete(conversation):
        inbox = store.next_input(conversation, 0)["id"]
        execution = store.reserve(conversation, 0, inbox, 30)
        store.bind(execution, "epoch", "thread-fixture", "turn-fixture")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.save_terminal_output(execution, "completed", "Resposta falada", "result", "text", False)

    def synthesize(_self, _profile, text, _format, **_options):
        assert text == "Resposta falada" and pending_read.wait(timeout=12)
        output = BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", ""))
            wav.writeframes(b"\0\0" * 8000)
        return output.getvalue()

    monkeypatch.setattr(gateway, "_wake_worker", complete)
    monkeypatch.setattr(store, "web_message", read_message)
    monkeypatch.setattr(EccoVoxService, "speech_bytes", synthesize)
    browser, cookies = new_browser()
    with closing(gateway.database):
        store.web_create(owner, "Voz principal")
        store.web_create(owner, "Outra conversa")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, AUDIO_CHECK)
    assert pending_read.is_set()
