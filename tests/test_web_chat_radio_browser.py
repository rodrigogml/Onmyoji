"""Exercita a decisão de tocar na aba autora com Gateway e player Web reais."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import shutil
from uuid import uuid4
import wave

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.web_conversations.voice import EccoVoxService, WebVoiceReplies
from tests.test_web_conversations_http import gateway_for, panel
from tests.test_web_voice_replies import finish
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


@pytest.fixture
def radio_panel(tmp_path, monkeypatch):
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
    rendered = []

    def synthesize(_self, _profile, text, _format, **_options):
        rendered.append(text)
        audio = BytesIO()
        with wave.open(audio, "wb") as output:
            output.setparams((1, 2, 8000, 0, "NONE", ""))
            output.writeframes(b"\0\0" * 8000 * 20)
        return audio.getvalue()

    monkeypatch.setattr(EccoVoxService, "speech_bytes", synthesize)
    browser, cookies = new_browser()
    with closing(gateway.database):
        gateway.store.web_create(owner, "Outra conversa")
        chat = gateway.store.web_create(owner, "Rádio")["id"]
        gateway.store.web_submit(owner, chat, uuid4().hex, "Pedido antigo", reply_mode="radio")
        finish(gateway.store, chat, "Histórico.")
        assert WebVoiceReplies(gateway).process_next()

        def complete(conversation):
            assert conversation == "web:" + chat
            finish(gateway.store, chat, "Resposta falada.")

        monkeypatch.setattr(gateway, "_wake_worker", complete)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            yield url, cookies, rendered


def test_radio_new_replies_and_microphone_priority(tmp_path, radio_panel):
    url, cookies, rendered = radio_panel
    run_browser_check(tmp_path, url, cookies, RADIO_SETUP + RADIO_CHECK)
    assert rendered == ["Histórico."] + ["Resposta falada."] * 5


def test_radio_rechecks_focus_and_never_replays_history(tmp_path, radio_panel):
    url, cookies, rendered = radio_panel
    run_browser_check(tmp_path, url, cookies, RADIO_SETUP + FOCUS_CHECK)
    assert rendered == ["Histórico."] + ["Resposta falada."] * 3


def test_radio_switch_conversation_and_busy_media(tmp_path, radio_panel):
    url, cookies, rendered = radio_panel
    run_browser_check(tmp_path, url, cookies, RADIO_SETUP + SWITCH_CHECK)
    assert rendered == ["Histórico."] + ["Resposta falada."] * 3


RADIO_SETUP = r"""
    const setup = () => {
        window.plays = [];
        const nativePlay = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function () {
            plays.push(this.currentSrc || this.src);
            if (window.blocked) return Promise.reject(new DOMException('blocked', 'NotAllowedError'));
            return nativePlay.call(this);
        };
        window.q = selector => document.querySelector(selector);
        window.openChat = name => [...document.querySelectorAll('[data-chat-thread]')]
            .find(button => button.textContent.includes(name)).click();
        window.players = () => [...document.querySelectorAll('[data-chat-reply-audio] audio')];
        window.selectMode = mode => {
            q('[data-chat-conversation-menu]').click();
            q('[data-chat-reply-mode="' + mode + '"]').click();
        };
        window.send = text => {
            const editor = q('[data-chat-input]');
            editor.value = text;
            editor.dispatchEvent(new Event('input', {bubbles:true}));
            q('[data-chat-send]').click();
        };
        const transport = window.fetch;
        window.fetch = async (path, options) => {
            const response = await transport(path, options);
            if (String(path).includes('/messages')) {
                if (options?.method === 'POST' && window.holdReceipt) {
                    await new Promise(resolve => { window.resumeReceipt = resolve; });
                } else if (options?.method === 'GET' && window.holdHistory) {
                    await window.holdHistory;
                }
            }
            return response;
        };
        navigator.mediaDevices.getUserMedia = async () => {
            const context = new AudioContext();
            return context.createMediaStreamDestination().stream;
        };
    };
    await command('Page.enable');
    await command('Emulation.setFocusEmulationEnabled', {enabled:true});
    await command('Page.addScriptToEvaluateOnNewDocument', {source: '(' + setup + ')()'});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const gesture = async expression => {
        const result = await command('Runtime.evaluate', {expression, userGesture:true});
        if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description);
    };
    const ready = "typeof q === 'function' && q('[data-chat-thread]')";
    await waitFor(ready, 'A conversa não carregou.');
    await gesture("openChat('Rádio')");
    await waitFor("players().length === 1 && !q('[data-chat-reply-modes]').hidden", 'Faltou a resposta antiga.');
    const indicator = "q('[data-chat-radio-indicator]')";
    const idle = "!q('[data-chat-input]').readOnly && !q('[data-chat-send]').disabled";
    await gesture("selectMode('radio')");
    await waitFor(`!${indicator}.hidden && q('[data-chat-reply-mode=radio]').ariaChecked === 'true' && ${idle}`,
        'Não ativou o rádio.');
    if (await evaluate("plays.length !== 0")) throw Error('Ativar o rádio tocou o histórico.');
"""


RADIO_CHECK = r"""
    await gesture("send('Pedido por texto')");
    await waitFor("plays.length === 1 && players().length === 2 && players()[1].currentTime > 0",
        'A resposta nova não começou a tocar no player.');
    await gesture("q('[data-chat-record]').click()");
    await waitFor("players()[1].paused && !q('[data-chat-recording-pause]').hidden",
        'O microfone não teve prioridade.');
    await gesture("q('[data-chat-recording-discard]').click()");
    await waitFor(idle, 'A gravação não foi descartada.');
    await gesture("window.holdHistory = new Promise(resolve => { window.release = resolve; }); send('Durante a pausa')");
    await waitFor(`${idle} && !q('[data-chat-input]').value`, 'A mensagem não foi enviada.');
    await gesture("q('[data-chat-record]').click()");
    await waitFor("!q('[data-chat-recording-pause]').hidden", 'O gravador não abriu.');
    await gesture("q('[data-chat-recording-pause]').click(); release()");
    await waitFor("players().length === 3", 'A resposta não foi anexada durante a pausa.');
    await gesture("q('[data-chat-recording-discard]').click()");
    await waitFor(idle, 'O gravador não foi liberado.');
    if (await evaluate("plays.length !== 1")) throw Error('A reprodução interrompeu a gravação ou retomou sozinha.');
    await gesture("q('[data-chat-reply-audio-toggle]').click()");
    await waitFor("!players()[0].paused", 'A leitura manual não iniciou.');
    await gesture("send('Já estou ouvindo')");
    await waitFor("players().length === 4", 'Faltou o áudio enquanto outro tocava.');
    await gesture("players()[0].pause(); window.blocked = true");
    await waitFor(idle, 'Não liberou o editor.');
    await gesture("send('Bloqueio do navegador')");
    await waitFor("players().length === 5 && plays.length === 3 && document.body.innerText.includes('Toque em Reproduzir')",
        'Faltou o aviso para reprodução manual ou o player sobrepôs outro áudio.');
    const original = await evaluate('performance.timeOrigin');
    await command('Page.reload', {ignoreCache:true});
    await waitFor(`performance.timeOrigin !== ${original} && ${ready} && players().length === 5 && !${indicator}.hidden`,
        'A recarga perdeu a preferência de rádio.');
    await gesture("selectMode('audio'); send('Somente áudio')");
    await waitFor(`players().length === 6 && ${indicator}.hidden`, 'O modo manual perdeu o áudio.');
    await gesture("selectMode('text')");
    if (!await evaluate("plays.length === 0 && q('[data-chat-reply-mode=text]').ariaChecked === 'true'")) {
        throw Error('A recarga ou o modo de áudio manual tocou automaticamente.');
    }
"""


FOCUS_CHECK = r"""
    // Perder e recuperar o foco durante o POST. Na volta o turno já terminou no Gateway.
    await gesture("window.holdReceipt = true; send('Em trânsito')");
    await waitFor("typeof resumeReceipt === 'function'", 'O envio não chegou ao Gateway.');
    await evaluate("window.dialog = document.createElement('dialog'); document.body.append(dialog); dialog.showModal()");
    await waitFor("dialog.matches(':modal')", 'O diálogo não tomou o foco.');
    await evaluate("dialog.close(); window.holdReceipt = false");
    await waitFor("!dialog.open", 'O diálogo não fechou.');
    await evaluate("resumeReceipt()");
    await waitFor("players().length === 2", 'A resposta fora de foco não apareceu.');

    // Uma resposta já concluída, mas ainda invisível para o polling, deve ficar manual.
    await waitFor(idle, 'O compositor não foi liberado.');
    await gesture("window.holdHistory = new Promise(resolve => { window.release = resolve; }); send('Outro painel')");
    await waitFor(`${idle} && !q('[data-chat-input]').value`, 'O segundo envio não foi confirmado.');
    await evaluate("dialog.showModal(); release()");
    await waitFor("players().length === 3", 'Não foi possível receber o áudio enquanto um diálogo estava aberto.');
    await evaluate("dialog.close()");

    // Desligar e religar o rádio não rearma um envio anterior.
    await waitFor(idle, 'O compositor não foi liberado.');
    await gesture("window.holdHistory = new Promise(resolve => { window.release = resolve; }); send('Desativar')");
    await waitFor(`${idle} && !q('[data-chat-input]').value`, 'O terceiro envio não foi confirmado.');
    await gesture("selectMode('text'); selectMode('radio'); release()");
    await waitFor("players().length === 4", 'Desativar o rádio cancelou a síntese pendente.');
    if (await evaluate('plays.length')) throw Error('Uma resposta fora de foco tocou retroativamente.');
"""


SWITCH_CHECK = r"""
    await gesture("window.holdHistory = new Promise(resolve => { window.release = resolve; }); send('Trocar')");
    await waitFor(`${idle} && !q('[data-chat-input]').value`, 'O envio não foi confirmado.');
    await gesture("openChat('Outra conversa'); release()");
    await waitFor(`q('[data-chat-title]').textContent === 'Outra conversa' && ${indicator}.hidden && ${idle}`,
        'O modo rádio passou para a outra conversa.');
    await gesture("openChat('Rádio')");
    await waitFor(`players().length === 2 && !${indicator}.hidden && ${idle}`, 'Não recuperou o histórico.');
    // A reserva compartilhada é a mesma que um microfone em outra aba mantém.
    await evaluate(`void navigator.locks.request('onmyoji.chat.media', {mode:'shared'},
        () => new Promise(resolve => {window.releaseMedia = resolve}))`);
    await waitFor("typeof releaseMedia === 'function'", 'A reserva de mídia não foi adquirida.');
    await gesture("send('Outra gravação')");
    await waitFor("players().length === 3", 'O bloqueio de reprodução impediu a síntese.');
    await evaluate("releaseMedia()");
    await waitFor("navigator.locks.query().then(({held}) => !held.some(lock => lock.name === 'onmyoji.chat.media'))",
        'A reserva não foi liberada.');
    if (await evaluate("plays.length")) throw Error('Uma resposta que deveria ficar manual acabou tocando.');
    await gesture("send('Novo pedido')");
    await waitFor("players().length === 4 && plays.length === 1 && players()[3].currentTime > 0",
        'O rádio não voltou a tocar para a próxima mensagem.');
    await gesture("openChat('Outra conversa')");
    await waitFor("players().length === 0", 'Não saiu do chat do rádio.');
    await gesture("openChat('Rádio')");
    await waitFor("players().length === 4", 'O histórico não voltou a carregar.');
    if (await evaluate("plays.length !== 1")) throw Error('Voltar à conversa repetiu o áudio.');
"""
