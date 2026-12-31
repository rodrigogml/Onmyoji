"""Valida gravação, escuta e resposta de voz com Chromium, PHP e Gateway locais."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import shutil
import threading
import wave
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.web_conversations.voice import EccoVoxService
from tests.test_web_conversations_http import gateway_for, panel
from tests.test_web_voice_replies import finish
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


AUDIO_CHECK = r"""
    const devices = function () {
        window.initialSessionLength = sessionStorage.length;
        window.micCalls = 0;
        window.micMode = 'denied';
        window.testStreams = [];
        window.captureEvents = [];
        document.addEventListener('chat:recording', event => captureEvents.push(event.detail.active));
        window.previewBlobs = new Map();
        const createUrl = URL.createObjectURL.bind(URL);
        URL.createObjectURL = blob => {
            const url = createUrl(blob);
            previewBlobs.set(url, blob);
            return url;
        };
        window.sentPayloads = [];
        window.uploads = [];
        window.createdConversations = 0;
        window.transcriptRequests = 0;
        window.failFirstVoiceSend = true;
        const transport = window.fetch.bind(window);
        window.fetch = async (input, options) => {
            const url = new URL(input, location.href);
            if (options?.method === 'POST' && url.pathname === '/api/conversations') createdConversations++;
            if (options?.method === 'POST' && url.pathname === '/api/conversations/draft-transcription/attachments') {
                transcriptRequests++;
                if (window.failTranscript) return new Response('{}', {status:503});
                const response = await transport(input, options);
                if (window.holdTranscript) await new Promise(resolve => { window.releaseTranscript = resolve; });
                return response;
            }
            if (options?.method === 'POST' && url.pathname.endsWith('/attachments')) {
                const name = url.searchParams.get('name');
                const upload = {name, type: options.body.type};
                uploads.push(upload);
                if (name === 'pauta.txt') upload.text = await options.body.text();
            }
            if (options?.method === 'POST' && url.pathname.endsWith('/messages')) {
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
    let activeTarget, sessionId;
    const sendCDP = socket.send.bind(socket);
    // O canal de controle fica na aba do fixture enquanto os alvos de teste são substituídos.
    socket.send = raw => {
        const message = JSON.parse(raw);
        if (sessionId && !message.method.startsWith('Target.') && message.method !== 'Browser.close') message.sessionId = sessionId;
        sendCDP(JSON.stringify(message));
    };
    const openPage = async () => {
        const previousTarget = activeTarget;
        const {targetId} = await command('Target.createTarget', {url: 'about:blank'});
        ({sessionId} = await command('Target.attachToTarget', {targetId, flatten: true}));
        activeTarget = targetId;
        if (previousTarget && !(await command('Target.closeTarget', {targetId: previousTarget})).success) {
            throw Error('Não foi possível fechar a aba anterior.');
        }
        await command('Page.enable');
        await command('Runtime.enable');
        await command('Page.addScriptToEvaluateOnNewDocument', {source:'(' + devices + ')()'});
        await command('Emulation.setDeviceMetricsOverride', {width:320, height:640, deviceScaleFactor:1, mobile:false});
        await command('Page.navigate', {url:base + '/?section=conversas'});
        await waitFor("document.querySelector('[data-chat-thread]') && typeof initialSessionLength === 'number'",
            'A aba nova não carregou as conversas da sessão autenticada.');
        if (await evaluate('initialSessionLength') !== 0) throw Error('A aba nova herdou o sessionStorage da aba anterior.');
        if ((await command('Target.getTargets')).targetInfos.some(page => page.targetId === previousTarget)) {
            throw Error('A aba anterior ainda está ativa.');
        }
    };
    await openPage();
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
    const pause = '[data-chat-recording-pause]', clock = q('[data-chat-recording-time]');
    const recordingLabel = q('[data-chat-recording-label]');
    const transcribeLive = '[data-chat-recording-transcribe]';
    const transcribeDraft = '[data-chat-transcribe-file]:not([hidden])';
    const waveform = q('[data-chat-recording-waveform]');
    const send = '[data-chat-send]', preview = '[data-chat-draft-files] audio';
    const input = q('[data-chat-input]');
    const draftText = '  Anotações da reunião.\nRetomar amanhã.  ';
    const hasDraft = `${input}?.value === ${JSON.stringify(draftText)}`;
    const chips = "Array.from(document.querySelectorAll('[data-chat-draft-name]'), node => node.textContent)";
    const draftReady = q('[data-chat-draft-files]:not([aria-busy=true])');
    const emptyComposer = `!${q('[data-chat]')}?.hasAttribute('data-chat-has-conversation')`;
    const historyReady = `${q('[data-chat-live-history]')}?.textContent.includes('Escreva uma mensagem para começar.')`;
    const operator = '.chat-message-user audio', assistant = '.chat-message-assistant audio';
    const hardReload = async () => {
        const originalDocument = await evaluate('performance.timeOrigin');
        const loaded = new Promise(resolve => {
            const onMessage = ({data}) => {
                const event = JSON.parse(data);
                if (event.sessionId !== sessionId || event.method !== 'Page.loadEventFired') return;
                socket.removeEventListener('message', onMessage);
                resolve();
            };
            socket.addEventListener('message', onMessage);
        });
        await command('Page.reload', {ignoreCache:true});
        await loaded;
        await waitFor(`performance.timeOrigin !== ${originalDocument}`, 'A recarga não abriu um novo documento.');
    };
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
    const previewData = () => evaluate(`(async () => {
        const blob = previewBlobs.get(${q(preview)}.src);
        return {type: blob.type, bytes: Array.from(new Uint8Array(await blob.arrayBuffer()))};
    })()`);
    const assertLocalDraft = async () => {
        if (!await evaluate('uploads.length === 0 && sentPayloads.length === 0 && createdConversations === 0')) {
            throw Error('O rascunho criou uma conversa, iniciou um upload ou enviou uma mensagem antes de Enviar.');
        }
    };
    await waitFor(q(mic) + ' && !' + q(mic) + '.disabled', 'O microfone não ficou disponível.');
    if (await evaluate('micCalls') !== 0) throw Error('A página pediu microfone sem ação do operador.');
    await select('Voz principal');
    await click(mic);
    await waitFor(q('#portal-notifications') + '.textContent.includes("microfone")', 'A recusa de permissão não foi informada.');
    if (!await evaluate("captureEvents.join() === 'true,false'")) throw Error('A recusa do microfone manteve a sessão reservada.');
    await evaluate("window.micMode = 'waiting'");
    await click(mic);
    await waitFor("typeof grantMicrophone === 'function' && captureEvents.at(-1)", 'A espera pelo microfone não reservou a sessão.');
    await select('Outra conversa');
    await evaluate("grantMicrophone()");
    await waitFor("testStreams.length === 1 && testStreams[0].getTracks()[0].readyState === 'ended'", 'Uma autorização atrasada manteve o microfone ativo.');
    await evaluate("window.micMode = 'record'");
    await startRecording();
    await waitFor(`!${waveform}.hidden && [...${waveform}.children].some(bar => Number(bar.style.getPropertyValue('--level')) > 0.3)
        && ${q(finish)}.textContent.trim() === '' && ${q(finish)}.getAttribute('aria-label') === 'Parar gravação'`,
        'A gravação deve mostrar barras reativas ao microfone e um botão de parar com ícone.');
    await click(pause);
    await click(discard);
    await waitFor("testStreams.at(-1).getTracks()[0].readyState === 'ended' && !document.querySelector('[data-chat-draft-files] audio')", 'Descartar manteve áudio ou microfone ativo.');
    if (!await evaluate(`${waveform}.hidden && [...${waveform}.children].every(bar => !bar.style.getPropertyValue('--level'))`)) {
        throw Error('Descartar deve limpar a forma de onda.');
    }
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
    const sessionEvents = await evaluate('captureEvents.length');
    const microphoneCalls = await evaluate('micCalls');
    await click(pause);
    await waitFor(`${recordingLabel}.textContent === 'Pausada' && ${q(pause)}.getAttribute('aria-label') === 'Retomar gravação'
        && !testStreams.at(-1).getAudioTracks()[0].enabled && !${q(finish)}.hidden && !${q(transcribeLive)}.hidden
        && [...${waveform}.children].every(bar => !bar.style.getPropertyValue('--level'))
        && document.documentElement.scrollWidth <= innerWidth`, 'Pausar deve silenciar o microfone e manter os controles acessíveis.');
    const pausedAt = await evaluate(`${clock}.textContent`);
    await evaluate("Object.defineProperty(document, 'hidden', {value: true, configurable: true}); document.dispatchEvent(new Event('visibilitychange'))");
    await new Promise(resolve => setTimeout(resolve, 1200));
    await evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))");
    if (!await evaluate(`${clock}.textContent === ${JSON.stringify(pausedAt)} && !${clock}.hidden && !${q(preview)}
        && captureEvents.length === ${sessionEvents} && captureEvents.at(-1)`)) {
        throw Error('A pausa deve congelar a duração e permitir sair da aba sem finalizar a nota.');
    }
    await click(pause);
    await waitFor(`${recordingLabel}.textContent === 'Gravando' && ${q(pause)}.getAttribute('aria-label') === 'Pausar gravação'
        && testStreams.at(-1).getAudioTracks()[0].enabled && micCalls === ${microphoneCalls}
        && captureEvents.length === ${sessionEvents} && ${clock}.textContent !== ${JSON.stringify(pausedAt)}
        && [...${waveform}.children].some(bar => Number(bar.style.getPropertyValue('--level')) > 0.3)`,
        'Retomar deve continuar a mesma gravação com o microfone, o relógio e a forma de onda ativos.');
    await click(pause);
    await click(finish);
    await waitFor(`${q(preview)} && ${chips}.length === 1 && !${q(send)}.disabled && !captureEvents.at(-1)
        && testStreams.at(-1).getAudioTracks()[0].readyState === 'ended'`, 'Parar durante a pausa deve criar uma única nota e liberar o microfone.');
    await listen(preview);
    const originalRecording = await previewData();
    if (!originalRecording.type.startsWith('audio/') || !originalRecording.bytes.length) throw Error('A prévia deve ter áudio e conteúdo.');
    await evaluate(`(() => {const blob = previewBlobs.get(${q(preview)}.src);`
        + "const transfer = new DataTransfer(); transfer.items.add(new File([blob], 'arquivo.webm', {type:blob.type}));"
        + "transfer.items.add(new File(['Pauta da reunião.'], 'pauta.txt', {type:'text/plain'}));"
        + "transfer.items.add(new File(['Descartar.'], 'remover.txt', {type:'text/plain'}));"
        + "document.querySelector('[data-chat-timeline]').dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer}));})()");
    await waitFor(`${chips}.length === 4 && document.querySelectorAll('[data-chat-draft-files] audio').length === 2 && ${draftReady}`,
        'O áudio importado e os arquivos não entraram como anexos.');
    await evaluate(`${input}.focus()`);
    await command('Input.insertText', {text: draftText});
    await waitFor(`${hasDraft} && ${draftReady}`, 'O texto não foi gravado no rascunho.');
    await assertLocalDraft();
    await hardReload();
    await waitFor(`${q('[data-chat-title]')}?.textContent === 'Voz principal' && ${chips}.length === 4
        && ${chips}.includes('pauta.txt') && ${chips}.includes('remover.txt') && ${q(preview)}?.src.startsWith('blob:') && ${hasDraft}
        && document.querySelectorAll(${JSON.stringify(transcribeDraft)}).length === 1`,
        'A recarga não recuperou a gravação e os arquivos da conversa que estava aberta.');
    await assertLocalDraft();
    if (!await evaluate('micCalls === 0') || JSON.stringify(await previewData()) !== JSON.stringify(originalRecording)) {
        throw Error('A recarga pediu acesso ao microfone ou alterou o MIME e os bytes da prévia.');
    }
    await listen(preview);
    await click('[data-chat-remove-file][aria-label="Remover remover.txt"]');
    await waitFor(`${chips}.length === 3 && ${draftReady} && ${historyReady}`, 'A remoção do arquivo ou a abertura do histórico não terminou.');
    await assertLocalDraft();
    await openPage();
    await select('Voz principal');
    await waitFor(`${hasDraft} && ${chips}.length === 3 && ${chips}.includes('pauta.txt') && !${chips}.includes('remover.txt')
        && ${q(preview)}?.src.startsWith('blob:') && ${draftReady} && ${historyReady}`,
        'A nova aba não recuperou o rascunho da conversa ou trouxe um anexo removido.');
    await assertLocalDraft();
    if (!await evaluate('micCalls === 0') || JSON.stringify(await previewData()) !== JSON.stringify(originalRecording)) {
        throw Error('A nova aba pediu acesso ao microfone ou alterou o MIME e os bytes da prévia.');
    }
    await listen(preview);
    await click('[data-chat-conversation-menu]');
    await waitFor('!' + q(replies) + '.hidden', 'A aba nova não carregou a opção de resposta falada.');
    if (!await evaluate(q(replies) + ".getAttribute('aria-checked') === 'true'")) await click(replies);
    else await click('[data-chat-conversation-menu]');
    await click(send);
    await waitFor("sentPayloads.length === 1 && document.querySelector('#portal-notifications [data-portal-notification=error]')?.textContent.includes('indisponível') && !document.querySelector('[data-chat-input]').readOnly", 'O rascunho não ficou disponível após falha de transporte.');
    const {failedPayload, preparedUploads} = await evaluate('({failedPayload: sentPayloads[0], preparedUploads: uploads})');
    if (preparedUploads.length !== 3 || preparedUploads.some(file => file.name === 'remover.txt')
        || !preparedUploads.some(file => file.name === 'pauta.txt' && file.type === 'text/plain' && file.text === 'Pauta da reunião.')) {
        throw Error('A preparação mudou um anexo ou incluiu o arquivo removido.');
    }
    await hardReload();
    await waitFor(`${chips}.length === 3 && ${chips}.includes('pauta.txt') && !${chips}.includes('remover.txt')
        && ${q(preview)} && ${draftReady} && ${historyReady}`, 'A recarga após falha não restaurou o rascunho já preparado.');
    await assertLocalDraft();
    await evaluate('window.failFirstVoiceSend = false');
    await click(send);
    await waitFor(`${q(operator)}?.src.endsWith('?view=audio') && ${chips}.length === 0 && ${draftReady}`,
        'O envio aceito não limpou o rascunho ou exibiu a mensagem de voz no histórico.');
    const retry = await evaluate(`({
        payload: sentPayloads[0], messageCount: sentPayloads.length, uploadCount: uploads.length,
        voiceLabel: ${q('.chat-message-user [data-chat-audio-name]')}?.textContent
    })`);
    if (retry.messageCount !== 1 || retry.uploadCount !== 0 || JSON.stringify(retry.payload) !== JSON.stringify(failedPayload)
        || retry.payload.text !== draftText.trim() || retry.payload.reply_mode !== 'audio' || retry.payload.attachment_ids.length !== 3
        || retry.payload.voice_note_ids.length !== 1 || retry.payload.voice_note_ids[0] !== retry.payload.attachment_ids[0]
        || retry.voiceLabel !== 'Mensagem de voz') {
        throw Error('A nova tentativa refez uploads ou alterou a gravação, os anexos ou a identidade da mensagem.');
    }
    await waitFor(q('.chat-message-assistant') + '?.textContent.includes("Resposta falada")', 'O texto não apareceu enquanto o áudio era sintetizado.');
    await waitFor(q(assistant) + '?.src.endsWith("?view=audio")', 'O áudio do assistente não foi atualizado após a síntese.');
    await listen(operator);
    await listen(assistant);
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth")) throw Error('O player excedeu a largura do celular.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor("document.querySelectorAll('[data-chat-files-list] audio').length === 3", 'Os áudios não apareceram nos arquivos da conversa.');
    await hardReload();
    await waitFor(`${q(assistant)} && ${q(operator)} && ${chips}.length === 0 && ${draftReady}`,
        'Recarregar perdeu um áudio enviado ou recuperou anexos de um rascunho já enviado.');
    await assertLocalDraft();
    if (!await evaluate(q(replies) + ".getAttribute('aria-checked') === 'true' && micCalls === 0")) throw Error('A preferência ou permissão não foi preservada corretamente.');
    await openPage();
    await select('Voz principal');
    await waitFor(`${q(assistant)} && ${q(operator)} && ${draftReady} && ${chips}.length === 0 && ${input}?.value === ''`,
        'A aba nova deve exibir o histórico sem recuperar o rascunho enviado.');
    await assertLocalDraft();
    for (const type of ['keyDown', 'keyUp']) {
        await command('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    }
    await waitFor(`${emptyComposer} && !${q(mic)}.disabled`,
        'O compositor sem conversa deve manter a gravação disponível.');
    await evaluate("window.micMode = 'record'");
    await startRecording();
    await click(finish);
    await waitFor(`${q(preview)} && ${emptyComposer} && ${draftReady}`,
        'Gravar áudio deve preencher o rascunho, sem criar conversa.');
    await assertLocalDraft();
    await hardReload();
    await waitFor(`${q(preview)}?.src.startsWith('blob:') && ${emptyComposer} && ${draftReady} && !${q(send)}.disabled && micCalls === 0`,
        'A recarga deve recuperar a gravação sem criar conversa.');
    await assertLocalDraft();
    await evaluate('window.failFirstVoiceSend = false');
    await click(send);
    await waitFor(`${q('[data-chat]')}.hasAttribute('data-chat-has-conversation') && ${q(operator)}?.src.endsWith('?view=audio')
        && createdConversations === 1 && uploads.length === 1 && sentPayloads.at(-1).text === '' && sentPayloads.at(-1).voice_note_ids.length === 1`,
        'Enviar a primeira gravação deve criar a conversa com a mensagem de voz.');

    for (const type of ['keyDown', 'keyUp']) {
        await command('Input.dispatchKeyEvent', {type, key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    }
    await waitFor(`${emptyComposer} && !${q(mic)}.disabled && ${input}.value === ''`, 'O novo rascunho deve estar vazio.');
    await evaluate("window.micMode = 'record'");
    await startRecording();
    if (!await evaluate(`${q(transcribeLive)}.querySelector('svg').innerHTML`)) throw Error('Faltou o ícone de transcrição.');
    await click(pause);
    await click(transcribeLive);
    const transcript = 'Texto reconhecido.\nSegunda linha.';
    await waitFor(`${emptyComposer} && ${input}.value === ${JSON.stringify(transcript)} && ${chips}.length === 0
        && ${draftReady} && transcriptRequests === 1 && createdConversations === 1 && uploads.length === 1 && sentPayloads.length === 1`,
        'Transcrever durante a gravação deve preencher o rascunho vazio sem criar conversa, preparar anexo ou enviar mensagem.');

    await startRecording();
    await click(finish);
    await waitFor(`${q(transcribeDraft)} && ${q(preview)} && ${draftReady}`, 'O anexo gravado deve oferecer transcrição após parar.');
    if (!await evaluate(`${q(transcribeDraft)}.querySelector('svg').innerHTML === ${q(transcribeLive)}.querySelector('svg').innerHTML`)) {
        throw Error('A gravação e o anexo devem usar o mesmo ícone de transcrição.');
    }
    await evaluate('window.failTranscript = true');
    await click(transcribeDraft);
    await waitFor(`${q('#portal-notifications')}?.textContent.includes('Não foi possível transcrever') && ${q(preview)}
        && !${q(transcribeDraft)}.disabled && ${input}.value === ${JSON.stringify(transcript)}`,
        'A falha deve preservar o texto, o player e a opção de nova tentativa.');
    await evaluate('window.failTranscript = false; window.holdTranscript = true');
    await click(transcribeDraft);
    await waitFor(`typeof window.releaseTranscript === 'function' && ${q(transcribeDraft)}.disabled && ${q(send)}.disabled && !${input}.readOnly`,
        'Enquanto aguarda o STT, o rascunho deve permitir edição e bloquear o envio.');
    await evaluate(`${input}.focus(); ${input}.setSelectionRange(${input}.value.length, ${input}.value.length)`);
    await command('Input.insertText', {text:' Edição durante a transcrição.'});
    await evaluate('releaseTranscript()');
    const combined = transcript + ' Edição durante a transcrição.\n' + transcript;
    await waitFor(`${input}.value === ${JSON.stringify(combined)} && ${chips}.length === 0 && ${draftReady} && transcriptRequests === 3`,
        'A transcrição deve ser acrescentada em nova linha preservando a edição mais recente.');
    await hardReload();
    await waitFor(`${emptyComposer} && ${input}.value === ${JSON.stringify(combined)} && ${chips}.length === 0 && ${draftReady}`,
        'Recarregar deve preservar o texto convertido com o áudio removido.');
    await assertLocalDraft();

    await evaluate("window.micMode = 'record'");
    await startRecording();
    await evaluate(`${q(send)}.click(); ${q(send)}.form.requestSubmit(${q(send)}); true`);
    await waitFor(`${q(preview)} && ${chips}.length === 1 && ${draftReady} && !${input}.readOnly && !${q(send)}.disabled
        && testStreams.at(-1).getTracks()[0].readyState === 'ended' && !captureEvents.at(-1)
        && ${q('#portal-notifications')}.textContent.includes('indisponível')`,
        'Enviar durante a gravação deve liberar o microfone e preservar a nota se o envio falhar.');
    const direct = await evaluate('sentPayloads[0]');
    if (!await evaluate('sentPayloads.length === 1 && createdConversations === 1 && uploads.length === 1 && transcriptRequests === 0')
        || direct.text !== combined || direct.voice_note_ids.length !== 1 || direct.voice_note_ids[0] !== direct.attachment_ids[0]) {
        throw Error('Enviar durante a gravação deve criar uma conversa e preparar uma nota de voz com o texto do rascunho.');
    }
    await click(send);
    await waitFor(`${q(operator)}?.src.endsWith('?view=audio') && ${chips}.length === 0 && ${draftReady}`,
        'A nova tentativa deve enviar a nota já gravada.');
    if (!await evaluate('sentPayloads.length === 2 && uploads.length === 1 && JSON.stringify(sentPayloads[0]) === JSON.stringify(sentPayloads[1])')) {
        throw Error('A nova tentativa deve reutilizar o áudio preparado e a identidade do envio.');
    }

    await select('Outra conversa');
    await startRecording();
    await click(pause);
    await waitFor(`${recordingLabel}.textContent === 'Pausada'`, 'A segunda gravação não pausou.');
    await click(send);
    await waitFor(`${q(operator)}?.src.endsWith('?view=audio') && ${chips}.length === 0 && sentPayloads.length === 3
        && uploads.length === 2 && sentPayloads.at(-1).text === '' && sentPayloads.at(-1).voice_note_ids.length === 1
        && testStreams.at(-1).getTracks()[0].readyState === 'ended' && !captureEvents.at(-1)`,
        'Enviar com a gravação pausada deve finalizar e enviar uma única nota de voz sem texto.');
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
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_enabled=True, voice_profile="fixture", voice_format="wav"))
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

    def transcribe(_self, profile, audio_path):
        assert profile == "fixture" and Path(audio_path).suffix == ".webm"
        return {"text": "Texto reconhecido.\nSegunda linha."}

    monkeypatch.setattr(gateway, "_wake_worker", complete)
    monkeypatch.setattr(store, "web_message", read_message)
    monkeypatch.setattr(EccoVoxService, "speech_bytes", synthesize)
    monkeypatch.setattr(EccoVoxService, "transcribe", transcribe)
    browser, cookies = new_browser()
    with closing(gateway.database):
        store.web_create(owner, "Voz principal")
        store.web_create(owner, "Outra conversa")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, AUDIO_CHECK)
    assert pending_read.is_set()


def test_read_reply_button_generates_and_reuses_audio(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI indisponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    gateway.settings = replace(gateway.settings, web_audio=replace(
        gateway.settings.web_audio, voice_enabled=True, voice_profile="fixture", voice_format="wav"))
    synthesized = []

    def synthesize(_self, _profile, text, _format, **_options):
        synthesized.append(text)
        audio = BytesIO()
        with wave.open(audio, "wb") as file:
            file.setparams((1, 2, 8000, 0, "NONE", ""))
            file.writeframes(b"\0\0" * 8000 * 8)
        return audio.getvalue()

    monkeypatch.setattr(EccoVoxService, "speech_bytes", synthesize)
    browser, cookies = new_browser()
    with closing(gateway.database):
        identifier = gateway.store.web_create(owner, "Leitura sob demanda")["id"]
        gateway.store.web_submit(owner, identifier, uuid4().hex, "Pergunta")
        finish(gateway.store, identifier, "Resposta para ler.")
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, r"""
                await command('Page.navigate', {url: base + '/?section=conversas'});
                await waitFor("document.querySelector('[data-chat-thread]')", 'A conversa não apareceu.');
                await evaluate("document.querySelector('[data-chat-thread]').click()");
                const read = 'document.querySelector(\'[data-chat-message] [data-chat-message-action="read"]\')';
                const select = name => `document.querySelector('[data-chat-reply-audio${name ? '-' + name : ''}]')`;
                const player = select('');
                const audio = `${player}.querySelector('audio')`;
                await waitFor(read, 'O botão de leitura não apareceu.');
                await evaluate(`(() => {
                    const fetchRequest = window.fetch;
                    window.readRequests = 0;
                    window.fetch = (path, options) => {
                        if (path.endsWith('/read')) return Promise.resolve(new Response('{}', {status: 403}));
                        if (path.endsWith('/messages') && JSON.parse(options?.body || '{}').read_message_id) {
                            if (++readRequests === 1) return Promise.resolve(new Response('{}', {status: 503}));
                        }
                        return fetchRequest(path, options);
                    };
                    window.playCalls = 0;
                    window.pauseCalls = 0;
                    Object.defineProperty(HTMLMediaElement.prototype, 'paused', {get() { return !this.testPlaying; }});
                    HTMLMediaElement.prototype.play = function () {
                        playCalls++;
                        this.testPlaying = true;
                        this.dispatchEvent(new Event('play'));
                        this.dispatchEvent(new Event('playing'));
                        return Promise.resolve();
                    };
                    HTMLMediaElement.prototype.pause = function () {
                        pauseCalls++;
                        this.testPlaying = false;
                        this.dispatchEvent(new Event('pause'));
                    };
                })()`);
                if (!await evaluate(`(() => {
                    ${read}.click();
                    return !${player}.hidden && !${select('spinner')}.hidden && ${read}.disabled
                        && ${player}.previousElementSibling.matches('.chat-message-actions');
                })()`)) {
                    throw new Error('O carregamento deve aparecer imediatamente abaixo das ações.');
                }
                await waitFor(`!${select('retry')}.hidden && ${select('spinner')}.hidden`, 'A falha deve aparecer na resposta com opção de retry.');
                await evaluate(select('retry') + '.click()');
                await waitFor(`${audio}?.src.endsWith("?view=audio") && playCalls === 1 && readRequests === 2
                    && ${select('time')}.textContent === '0:00 / 0:08'`, 'O áudio não começou ou a duração não apareceu.');
                await evaluate(select('toggle') + '.click()');
                await waitFor(`pauseCalls === 1 && ${select('toggle')}.getAttribute('aria-label') === 'Reproduzir'`, 'A pausa não funcionou.');
                await evaluate(`${select('rate')}.value = '1.5'; ${select('rate')}.dispatchEvent(new Event('change'));
                    ${select('seek')}.value = '4'; ${select('seek')}.dispatchEvent(new Event('input'));`);
                await waitFor(`${audio}.playbackRate === 1.5 && ${audio}.currentTime === 4
                    && ${select('time')}.textContent === '0:04 / 0:08'`, 'A posição ou a velocidade não mudaram.');
                await evaluate(select('toggle') + '.click()');
                await waitFor('playCalls === 2 && readRequests === 2', 'A segunda leitura não usou o áudio existente.');
            """)
    assert synthesized == ["Resposta para ler."]
