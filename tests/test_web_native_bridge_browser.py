"""Ponte WebMessage simulada no Chromium, com painel e Gateway reais."""
from tests.test_web_chat_radio_browser import radio_panel
from tests.web_chromium import run_browser_check


def test_native_call_settings_sharing_and_notices(tmp_path, radio_panel):
    url, cookies, _ = radio_panel
    run_browser_check(tmp_path, url, cookies, NATIVE)


def test_browser_hides_native_features(tmp_path, radio_panel):
    url, cookies, _ = radio_panel
    run_browser_check(tmp_path, url, cookies, BROWSER_ONLY)


BROWSER_ONLY = r"""
    await command('Page.enable');
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-thread]')", "Conversas não carregaram.");
    if (!await evaluate("document.querySelector('[data-chat-call]').hidden")) throw Error("Botão nativo fora do aplicativo.");
    await command('Page.navigate', {url: base + '/?section=audio'});
    await waitFor("document.querySelector('[data-native-voice]')?.hidden", "Ajustes nativos expostos no navegador.");
"""


NATIVE = r"""
    const stub = () => {
        window.q = selector => document.querySelector(selector);
        window.requests = [];
        window.emit = data => OnmyojiNative.onmessage({data:JSON.stringify(data)});
        const config = { end_word: "Câmbio", cancel_phrase: "Cancela a fala", cancel_seconds: 2,
            silence_send: false, silence_seconds: 3, sensitivity: 50, interrupt_playback: true, resume_on_cancel: true };
        const share = [{name:'teste.txt', type:'text/plain', data:btoa('abc')}, {end:true}, {done:true, text:'Teste compartilhado'}];
        window.OnmyojiNative = {
            postMessage(raw) {
                const { method, params, id, v } = JSON.parse(raw);
                if (v !== 1) throw new Error('Versão incompatível.');
                requests.push({method, params});
                const initial = { version:1, capabilities:{ voiceCall:true, notifications:true, sharing:true, downloads:true },
                    call:'', car:true, notices:true };
                const result = method === 'hello' ? initial : method === 'voice.get' ? config :
                    method === 'voice.save' ? params : method === 'share.read' ? share.shift() :
                    method === 'notice.permission' ? {notices:true} : {};
                queueMicrotask(() => emit({ id, result }));
                if (method === 'download.blob') queueMicrotask(() => emit({event:'download', data:{}}));
            }
        };
    };
    await command('Page.enable');
    await command('Emulation.setFocusEmulationEnabled', {enabled:true});
    await command('Emulation.setDeviceMetricsOverride', {width:390,height:844,mobile:true,deviceScaleFactor:1});
    await command('Page.addScriptToEvaluateOnNewDocument', {source: '(' + stub + ')()'});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("window.q && q('[data-chat-thread]') && !q('[data-chat-call]').hidden", 'Ligação indisponível.');
    await evaluate("q('[data-chat-thread]').click()");
    await waitFor("q('[data-chat-call]:enabled') && q('[data-chat-has-conversation]')", 'Botão indisponível.');
    await evaluate("q('[data-chat-input]').value = 'Texto que deve ficar no rascunho'; q('[data-chat-call]').click()");
    await waitFor("requests.some(r => r.method === 'voice.start' && r.params.conversation_id && !JSON.stringify(r.params).includes('rascunho'))",
        'O início da ligação não preservou o destino e o rascunho.');
    await evaluate("emit({event:'state',data:{call:'ouvindo'}})");
    await waitFor("q('[data-chat-call]').title === 'Voltar à ligação' && document.documentElement.hasAttribute('data-native-call')",
        'Estado da ligação não refletido.');
    await evaluate("import('/assets/native-bridge.js').then(b => b.exportMarkdown('teste.md', new Blob(['a'.repeat(65536)])))");
    if (!await evaluate("requests.filter(r => r.method === 'download.write').length === 2 && requests.at(-1).params.last"))
        throw Error('Exportação incompleta.');
    await command('Page.navigate', {url: base + '/?section=audio'});
    await waitFor("window.q && q('[data-native-voice]')?.hidden === false", 'Ajustes ausentes.');
    await evaluate("q('#settings-drawer[role=dialog] [data-settings-close]')?.click()");
    if (!await evaluate("q('[name=end_word]').value === 'Câmbio' && q('[name=silence_seconds]').disabled")) throw Error('Padrão incorreto.');
    await evaluate("q('[name=silence_send]').click(); q('[name=silence_seconds]').value=8; q('[data-native-voice]').requestSubmit()");
    await waitFor("requests.some(r => r.method === 'voice.save' && r.params.silence_seconds === 8 && r.params.silence_send)",
        'Não salvou as preferências.');
    await command('Page.navigate', {url: base + '/?section=notificacoes'});
    await waitFor("window.q && q('[data-native-channels]')?.hidden === false", 'Canais indisponíveis.');
    await evaluate("q('#settings-drawer[role=dialog] [data-settings-close]')?.click()");
    await evaluate("q('[data-channel=calls]').click()");
    await waitFor("requests.some(r=> r.method === 'notice.settings' && r.params.channel==='calls')", 'Canal incorreto.');
    await waitFor("q('[data-notice-push]:enabled')", 'Ativação indisponível.');
    await evaluate("q('[data-notice-push]').click()");
    await waitFor("requests.some(r=> r.method === 'notice.device' && r.params.device.length===32) && q('[data-notice-test]:enabled:not([hidden])')",
        'Dispositivo nativo não cadastrado.');
    await evaluate("q('[data-notice-test]').click()");
    await waitFor("requests.some(r=> r.method === 'notice.post' && r.params.id.length===24 && !r.params.text)",
        'Notificação de teste nativa não recebida.');
    await evaluate("emit({event:'share'})");
    await waitFor("window.q && q('[data-chat-share-text]')?.textContent === 'Teste compartilhado' && q('[data-chat-share-files]').textContent.includes('teste.txt')",
        'Compartilhamento não abriu o seletor de destino.');
"""
