"""Exercita o controle por toque, a digitação e a área visível do navegador remoto."""

import asyncio
from base64 import b64decode, b64encode
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import shutil

from PIL import Image
import pytest

from onmyoji_daemon.mcp.browser.dependencies import chrome_executable
from onmyoji_daemon.mcp.browser.runtime import BrowserRuntime
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in
from tests.web_chromium import run_browser_check


NAVIGATION_SCENARIO = r"""
    await command('Emulation.setDeviceMetricsOverride', {width, height:844, deviceScaleFactor:1, mobile:width < 820});
    if (width < 820) await command('Emulation.setTouchEmulationEnabled', {enabled:true});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source:`
        Object.defineProperty(navigator, 'clipboard', {value:{writeText:async text => { window.copiedAddress = text; }}});
    `});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    const select = `document.querySelector('[data-chat-thread="${target}"]')`;
    await waitFor(select, 'A conversa não apareceu.');
    await evaluate(select + '.click()');
    const open = 'document.querySelector("[data-chat-browser-open]")';
    await waitFor(`!${open}?.hidden && ${open}`, 'O botão do navegador não apareceu.');
    await evaluate(open + '.click()');
    const dialog = 'document.querySelector("[data-chat-browser-dialog]")';
    const take = `${dialog}.querySelector('[data-browser-view-take]')`;
    const nav = name => `${dialog}.querySelector('[data-browser-nav="${name}"]')`;
    const bar = 'document.getElementById("chat-browser-navigation")';
    const field = `${bar}.querySelector('[name="address"]')`;
    const find = 'document.getElementById("chat-browser-find")';
    const finder = `${find}.querySelector('[name="query"]')`;
    const count = `${find}.querySelector('output')`;
    const feedback = `${bar}.querySelector('[data-browser-nav-feedback]')`;
    const navigationState = (url, extra = '') => waitFor(
        `${field}.value === ${JSON.stringify(url)} && ${nav('reload')}.title === 'Recarregar' ${extra}`,
        'A barra não refletiu o endereço ou o fim do carregamento.');
    const click = name => evaluate(nav(name) + '.click()');
    const enter = (element, value) => evaluate(`(() => {
        const input = ${element};
        input.value = ${JSON.stringify(value)};
        input.dispatchEvent(new Event('input', {bubbles:true}));
        input.form.requestSubmit();
    })()`);
    await waitFor(`${field}.value === ${JSON.stringify(site + '/inicio')} && ${field}.readOnly`,
        'O endereço da aba em observação não apareceu.');
    await evaluate(take + '.click()');
    await navigationState(site + '/inicio', `&& !${field}.readOnly && ${nav('back')}.disabled`);
    await enter(field, site + '/redireciona');
    await navigationState(site + '/agenda', `&& !${nav('back')}.disabled`);
    await click('copy');
    await waitFor(`window.copiedAddress === ${JSON.stringify(site + '/agenda')}`, 'A cópia não usou o endereço sanitizado.');
    await click('back');
    await navigationState(site + '/inicio', `&& !${nav('forward')}.disabled`);
    await click('forward');
    await navigationState(site + '/agenda');
    await click('reload');
    await waitFor(`${nav('reload')}.title === 'Parar carregamento'`, 'Recarregar não iniciou um novo carregamento.');
    await navigationState(site + '/agenda', `&& !${nav('search')}.disabled`);
    await click('search');
    await enter(finder, 'Roteiro.+');
    await waitFor(`${count}.textContent === '1/2'`, 'A busca literal não encontrou os dois textos visíveis.');
    await waitFor(`(() => {
        const image = ${dialog}.querySelector('[data-browser-view-image]');
        if (!image.complete || !image.naturalWidth) return false;
        const canvas = document.createElement('canvas');
        canvas.width = 160;
        canvas.height = 100;
        const context = canvas.getContext('2d');
        context.drawImage(image, 0, 0);
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
        for (let i = 0; i < pixels.length; i += 4) {
            if (pixels[i] > 230 && pixels[i+1] > 130 && pixels[i+1] < 180 && pixels[i+2] < 100) return true;
        }
        return false;
    })()`, 'O destaque da busca não apareceu na captura remota.');
    await click('next');
    await waitFor(`${count}.textContent === '2/2'`, 'A busca não avançou.');
    await click('previous');
    await waitFor(`${count}.textContent === '1/2'`, 'A busca não voltou.');
    await click('end-search');
    await enter(field, site + '/lenta');
    await waitFor(`${nav('reload')}.title === 'Parar carregamento'`, 'O botão não passou a interromper o carregamento.');
    await click('reload');
    await navigationState(site + '/agenda');
    await enter(field, 'https://fora.example.test/pagina');
    await waitFor(`${feedback}.textContent.includes('origens autorizadas')`, 'O painel não rejeitou a origem fora do portal.');
    const back = await evaluate(nav('back') + '.getBoundingClientRect().toJSON()');
    const point = {x:Math.round(back.x+back.width/2), y:Math.round(back.y+back.height/2)};
    if (width < 820) {
        await command('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[point]});
    } else {
        await command('Input.dispatchMouseEvent', {type:'mousePressed', button:'left', clickCount:1, ...point});
    }
    await waitFor("!document.getElementById('chat-browser-history').hidden", 'O histórico não abriu ao segurar Voltar.');
    if (width < 820) {
        await command('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    } else {
        await command('Input.dispatchMouseEvent', {type:'mouseReleased', button:'left', clickCount:1, ...point});
    }
    await evaluate("document.getElementById('chat-browser-history').querySelector('button').click()");
    await navigationState(site + '/inicio');
    await evaluate(`${dialog}.querySelector('[data-browser-view-compact]').click()`);
    await waitFor(`${bar}.hidden && !${dialog}.querySelector('[data-browser-nav-toggle]').hidden`, 'O PiP não recolheu a barra.');
    await evaluate(`${dialog}.querySelector('[data-browser-nav-toggle]').click()`);
    await waitFor(`!${bar}.hidden && !${field}.readOnly`, 'O PiP não reabriu a barra em controle manual.');
    await evaluate(take + '.click()');
    await waitFor(`${field}.readOnly && ${nav('forward')}.disabled`, 'Devolver o controle manteve comandos ativos.');
"""


@pytest.mark.parametrize("width", [390, 1200])
def test_manual_navigation_uses_real_history_and_keeps_portal_boundaries(tmp_path, monkeypatch, width):
    pytest.importorskip("playwright.async_api")
    php = shutil.which("php")
    if not php or chrome_executable() is None:
        pytest.skip("PHP CLI e Chrome são necessários para o navegador remoto.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    configuration = gateway.browser.configuration
    current = configuration.load()
    configuration.save(current | {"enabled": True}, current)
    site = "https://portal.example.test"
    visited = []

    intercept_policy = BrowserRuntime._route

    async def intercept(route, origins):
        url = route.request.url
        if url == f"{site}/lenta":
            await asyncio.sleep(8)
        if not url.startswith(site + "/"):
            await intercept_policy(route, origins)
            return
        if "/agenda?" in url:
            await asyncio.sleep(0.45)
        visited.append(url)
        if url == f"{site}/redireciona":
            await route.fulfill(status=302, headers={"Location": f"{site}/agenda?token=ficticio#privado"})
        else:
            await route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                headers={"Content-Security-Policy": "script-src 'none'; style-src 'none'"},
                                body="<p>Roteiro.+</p><p>roteiro.+</p><p hidden>Roteiro.+</p>")

    monkeypatch.setattr(BrowserRuntime, "_route", staticmethod(intercept))
    runtime = gateway.browser.runtime
    with closing(gateway.database), closing(start_web_conversations(gateway)):
        target = gateway.store.web_create(owner, "Controles de navegação")["id"]
        grant, _ = gateway.browser._effective("web:" + target, owner)
        runtime.submit(runtime.navigate, grant.lane, ("portal", "fixture"), {"origins": [site]},
                       site + "/inicio", lambda: None)
        browser, cookies = new_browser()
        with panel(php, tmp_path, monkeypatch) as (url, process):
            csrf = csrf_from(sign_in(browser, url, server=process))
            endpoint = f"/?browser-api=conversation&conversation={target}"
            assert request(browser, url, endpoint, {"action": "navigate", "command": "reload",
                           "viewer": "fixture-only-observing"}, csrf=csrf)[0] == 409
            script = f"const target = {json.dumps(target)}, site = {json.dumps(site)}, width = {width};\n" + NAVIGATION_SCENARIO
            run_browser_check(tmp_path, url, cookies, script)
    assert visited.count(f"{site}/agenda?token=ficticio") >= 2


VIEWER_SCENARIO = r"""
    await command('Emulation.setDeviceMetricsOverride', {width, height:844, deviceScaleFactor:1, mobile:true});
    await command('Emulation.setTouchEmulationEnabled', {enabled:true, maxTouchPoints:2});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `
        const viewport = new EventTarget();
        Object.assign(viewport, {width:${width}, height:844, offsetTop:0, offsetLeft:0, scale:1});
        Object.defineProperty(window, 'visualViewport', {value:viewport});
    `});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`document.querySelector('[data-chat-thread="${target}"]')`, 'Faltou a conversa.');
    await evaluate(`document.querySelector('[data-chat-thread="${target}"]').click()`);
    const open = "document.querySelector('[data-chat-browser-open]')";
    await waitFor(`${open} && !${open}.hidden`, 'O navegador da conversa ficou indisponível.');
    await evaluate(open + '.click()');

    const dialog = "document.querySelector('[data-chat-browser-dialog]')";
    const item = name => `${dialog}.querySelector('[data-browser-view-${name}]')`;
    const image = item('image');
    const keyboard = item('keyboard');
    const expand = item('expand');
    const compact = item('compact');
    const typing = item('typing');
    const surface = item('surface');
    const click = name => evaluate(item(name) + '.click()');
    const box = element => evaluate(element + '.getBoundingClientRect().toJSON()');
    const pressed = element => `${element}.getAttribute('aria-pressed') === 'true'`;
    const tappable = element => `(() => {
        const el = ${element};
        const {x,y,width,height} = el.getBoundingClientRect();
        return width > 0 && height > 0 && el.contains(document.elementFromPoint(x + width/2, y + height/2));
    })()`;
    const touch = (type, touchPoints) => command('Input.dispatchTouchEvent', {type, touchPoints});
    const tap = async (x, y) => {
        await touch('touchStart', [{x,y}]);
        await touch('touchEnd', []);
    };
    const tapControl = async element => {
        await waitFor(tappable(element), 'O controle do visualizador ficou inacessível.');
        const {x,y,width,height} = await box(element);
        await tap(x + width/2, y + height/2);
    };

    await waitFor(`!${image}.hidden && ${image}.naturalWidth === 1280`, 'A imagem remota ficou indisponível.');
    if (!await evaluate(`${keyboard}.hidden || ${keyboard}.disabled`)) throw Error('O teclado ficou disponível antes da tomada de controle.');
    await click('take');
    await waitFor(`!${keyboard}.hidden && !${keyboard}.disabled`, 'O controle remoto não habilitou o teclado.');
    await tapControl(expand);
    await waitFor(`${pressed(expand)} && Math.abs(${dialog}.getBoundingClientRect().width - ${width}) < 2`,
        'O visualizador ampliado não ocupou a largura disponível.');
    if (await evaluate('document.fullscreenElement !== null')) throw Error('Ampliar abriu tela cheia nativa.');

    const initial = await box(image);
    const pinchX = initial.x + initial.width/2, pinchY = initial.y + initial.height/2;
    const fingers = span => [{id:1, x:pinchX-span, y:pinchY}, {id:2, x:pinchX+span, y:pinchY}];
    await touch('touchStart', fingers(30));
    for (const step of [1, 2, 3]) {
        await touch('touchMove', fingers(30).map(point => ({...point, x:point.x-10*step, y:point.y-6*step})));
    }
    await touch('touchEnd', []);
    if (Math.abs((await box(image)).width - initial.width) > 1) throw Error('A rolagem ampliou a imagem.');
    await touch('touchStart', fingers(30));
    for (const span of [40, 50, 60]) await touch('touchMove', fingers(span));
    await touch('touchEnd', []);
    await waitFor(`${image}.getBoundingClientRect().width > ${initial.width} * 1.5`, 'A pinça não ampliou a imagem.');
    const beforePan = await box(image);
    await touch('touchStart', [{x:pinchX, y:pinchY}]);
    await touch('touchMove', [{x:pinchX + 24, y:pinchY}]);
    await touch('touchEnd', []);
    await waitFor(`${image}.getBoundingClientRect().x > ${beforePan.x + 10}`, 'O arraste não deslocou a imagem ampliada.');

    const zoomed = await box(image);
    const stage = await box(surface);
    const remoteX = zoomed.x + zoomed.width * 0.36, remoteY = zoomed.y + zoomed.height * 0.52;
    if (remoteX <= stage.x || remoteX >= stage.right || remoteY <= stage.y || remoteY >= stage.bottom) {
        throw Error('O ponto de teste da imagem ampliada não ficou visível.');
    }
    await tap(remoteX, remoteY);
    await tapControl(keyboard);
    await waitFor(`document.activeElement === ${typing}`, 'O botão não deu foco a um editor local.');

    // Simula a redução e o deslocamento da área visível pelo teclado no Safari.
    const visible = `(() => {
        const {height,offsetTop} = visualViewport;
        return [${dialog}, ${surface}, ${keyboard}, ${expand}].every(el => {
            const box = el.getBoundingClientRect();
            return box.height > 0 && box.top >= offsetTop - 1 && box.bottom <= offsetTop + height + 1;
        });
    })()`;
    await evaluate("Object.assign(visualViewport, {height:320, offsetTop:80}); visualViewport.dispatchEvent(new Event('resize'))");
    await waitFor(visible, 'O teclado encobriu a área da imagem ou os controles.');
    await evaluate("visualViewport.offsetTop = 105; visualViewport.dispatchEvent(new Event('scroll'))");
    await waitFor(visible, 'O visualizador não acompanhou o deslocamento da área visível.');
    if (!await evaluate(`document.activeElement === ${typing}`)) throw Error('O redimensionamento tirou o foco da digitação.');
    await evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
    const resized = await box(image);
    await tap(resized.x + resized.width/2, resized.y + resized.height/2);
    if (!await evaluate(`document.activeElement === ${typing}`)) throw Error('Tocar na página remota fechou o teclado.');

    await command('Input.insertText', {text:'ação 🙂'});
    await command('Input.imeSetComposition', {text:'a', selectionStart:1, selectionEnd:1});
    await command('Input.imeSetComposition', {text:'あ', selectionStart:1, selectionEnd:1});
    await command('Input.insertText', {text:'あ'});
    await evaluate(`${typing}.dispatchEvent(new InputEvent('beforeinput', {inputType:'deleteContentBackward', cancelable:true}))`);
    for (const type of ['rawKeyDown','keyUp']) {
        await command('Input.dispatchKeyEvent', {type, key:'Enter', code:'Enter', windowsVirtualKeyCode:13});
    }
    await evaluate("Object.assign(visualViewport, {height:844, offsetTop:0}); visualViewport.dispatchEvent(new Event('resize'))");
    await tapControl(keyboard);
    await waitFor(`document.activeElement !== ${typing}`, 'Ocultar o teclado deixou o editor local em foco.');
    await tapControl(expand);
    await waitFor(`!(${pressed(expand)}) && ${dialog}.getBoundingClientRect().width < ${width}`,
        'Restaurar não retornou ao diálogo normal.');
    await tapControl(keyboard);
    await waitFor(`document.activeElement === ${typing}`, 'O teclado não abriu no diálogo normal.');
    await evaluate("Object.assign(visualViewport, {height:330, offsetTop:60}); visualViewport.dispatchEvent(new Event('resize'))");
    await waitFor(visible, 'O diálogo normal ficou encoberto pelo teclado.');
    await evaluate("Object.assign(visualViewport, {height:844, offsetTop:0}); visualViewport.dispatchEvent(new Event('resize'))");
    await click('take');
    await waitFor(`${keyboard}.hidden || ${keyboard}.disabled`, 'O teclado continuou disponível após devolver o controle.');
    if (await evaluate(`document.activeElement === ${typing}`)) throw Error('Devolver o controle manteve o editor em foco.');
    await click('take');
    await waitFor(`${item('take')}.textContent === 'Devolver ao agente' && !${item('take')}.disabled`,
        'A tomada de controle ficou indisponível.');
    await click('compact');
    const inPip = `${dialog}.open && ${dialog}.classList.contains('browser-dialog-compact')`;
    await waitFor(inPip, 'PiP não abriu o painel compacto.');
    await waitFor(`${open}.dataset.browserActivity === 'paused'`, 'O globo não sinalizou a pausa.');
    if (await evaluate(`${dialog}.matches(':modal')`)) throw Error('PiP bloqueou o chat com um modal.');
    if (await evaluate(`${item('take')}.textContent !== 'Devolver ao agente'`)) throw Error('PiP devolveu o controle.');

    const chatInput = "document.querySelector('[data-chat-input]')";
    await tapControl(chatInput);
    if (!await evaluate(`document.activeElement === ${chatInput}`)) throw Error('PiP impediu digitar no chat.');
    const beforeCompact = await box(dialog);
    const beforeImage = await box(image);
    if (width <= 820) {
        const grip = await box(item('resize'));
        const x = grip.x + grip.width/2, y = grip.y + grip.height/2;
        await touch('touchStart', [{x,y}]);
        await touch('touchMove', [{x,y:y-55}]);
        await touch('touchEnd', []);
        await waitFor(`${dialog}.offsetHeight < ${beforeCompact.height - 35}`, 'A alça não reduziu o painel.');
        await waitFor(`${image}.getBoundingClientRect().width < ${beforeImage.width - 8}`, 'A captura não acompanhou a altura.');
        const resizedImage = await box(image);
        if (Math.abs(resizedImage.width / resizedImage.height - 1.6) > 0.02) throw Error('A captura ficou deformada.');
        await evaluate("Object.assign(visualViewport, {height:340, offsetTop:75}); visualViewport.dispatchEvent(new Event('resize'))");
        await waitFor(tappable(chatInput), 'O painel acoplado encobriu a caixa de mensagem com o teclado aberto.');
        await evaluate("Object.assign(visualViewport, {height:844, offsetTop:0}); visualViewport.dispatchEvent(new Event('resize'))");
    } else {
        const header = await box(item('drag'));
        const x = header.x + header.width/2, y = header.y + header.height/2;
        await touch('touchStart', [{x,y}]);
        await touch('touchMove', [{x:x-85,y:y+70}]);
        await touch('touchEnd', []);
        await waitFor(`${dialog}.getBoundingClientRect().y > ${beforeCompact.y + 45}`, 'A miniatura não se moveu.');
    }
    await waitFor(`${image}.naturalWidth === 1280`, 'O PiP perdeu a captura.');
    const pipImage = await box(image);
    await command('Input.dispatchMouseEvent', {
        type:'mouseWheel', x:pipImage.x+pipImage.width/2, y:pipImage.y+pipImage.height/2, deltaX:-16, deltaY:34,
    });
    const retained = await box(dialog);
    const select = async id => {
        if (width <= 820) {
            await evaluate("document.querySelector('.chat-mobile-back').click()");
            await waitFor("document.querySelector('[data-chat-live]').dataset.chatPanel === 'threads'", 'A lista de conversas não abriu.');
            await waitFor("history.state?.onmyojiChatPanel === 'threads'", 'O histórico móvel não voltou à lista.');
        }
        await evaluate(`document.querySelector('[data-chat-thread="${id}"]').click()`);
        const title = id === target ? 'Controle do navegador remoto' : 'Outra conversa';
        await waitFor(`document.querySelector('[data-chat-title]').textContent === ${JSON.stringify(title)}`,
            'Não foi possível trocar de conversa.');
    };
    await select(other);
    await waitFor(`!${dialog}.open && ${open}.dataset.browserActivity === 'active'`, 'O painel ou o estado vazou para outra conversa.');
    await select(target);
    await waitFor(`${inPip} && ${item('take')}.textContent === 'Assumir controle' && !${item('take')}.disabled`,
        'O painel não voltou ao chat original em modo de observação.');
    const restored = await box(dialog);
    if (width <= 820 ? Math.abs(restored.height-retained.height) > 2 : Math.abs(restored.y-retained.y) > 2) {
        throw Error('A posição ou o tamanho do painel não foi preservado.');
    }
    await click('take');
    await waitFor(`${item('take')}.textContent === 'Devolver ao agente'`, 'Não foi possível retomar o controle no PiP.');
    await click('close');
    await waitFor(`!${dialog}.open && ${open}.dataset.browserActivity === 'idle'`, 'Fechar o PiP manteve o navegador pausado.');
    await evaluate(open + '.click()');
    await waitFor(`${dialog}.matches(':modal') && ${item('take')}.textContent === 'Assumir controle' && !${item('take')}.disabled`,
        'Reabrir após fechar não apresentou a ação correta.');
"""


@pytest.mark.parametrize("width", [390, 1024])
def test_browser_takeover_supports_mobile_keyboard_and_pinch(tmp_path, monkeypatch, width):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    monkeypatch.setattr("onmyoji_daemon.mcp.browser.service.diagnostics", lambda _root: {"ready": True})
    configuration = gateway.browser.configuration
    current = configuration.load()
    configuration.save(current | {"enabled": True}, current)

    with BytesIO() as buffer, Image.new("RGB", (1280, 800), "teal") as screenshot:
        screenshot.save(buffer, format="JPEG")
        frame = b64encode(buffer.getvalue()).decode("ascii")
    controller = None
    sequence = 1
    forwarded = []

    def viewer(operation, lane, *arguments, timeout):
        nonlocal controller, sequence
        if operation.__name__ == "user_activity":
            if lane.startswith(f"web:{other}:"):
                return "active"
            return "paused" if controller else "idle"
        action, payload, check = arguments
        check()
        identifier = payload["viewer"]
        if action == "close" and controller == identifier:
            controller = None
        if action == "release":
            controller = None
        if action == "take":
            controller = identifier
            sequence += 1
        if action == "input":
            assert controller == identifier
            forwarded.append({key: value for key, value in payload.items() if key not in {"viewer", "action"}})
        return {
            "status": "paused" if controller else "ready",
            "activity": "paused" if controller else "idle",
            "controlling": controller == identifier,
            "control_taken": controller is not None,
            "sequence": sequence,
            "frame": frame if action == "frame" and payload.get("after") != sequence else None,
        }

    monkeypatch.setattr(gateway.browser.runtime, "started", lambda: True)
    monkeypatch.setattr(gateway.browser.runtime, "submit", viewer)
    with closing(gateway.database):
        target = gateway.store.web_create(owner, "Controle do navegador remoto")["id"]
        other = gateway.store.web_create(owner, "Outra conversa")["id"]
        browser, cookies = new_browser()
        script = f"const width = {width}; const target = {json.dumps(target)}; const other = {json.dumps(other)};\n" + VIEWER_SCENARIO
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)

    wheel = [event for event in forwarded if event["kind"] == "wheel"]
    assert {key: wheel[-1][key] for key in ("dx", "dy")} == {"dx": -16, "dy": 34}
    assert all(item["x"] == pytest.approx(0.5, abs=0.01) and item["y"] == pytest.approx(0.5, abs=0.01) for item in wheel)
    assert sum(item["dx"] for item in wheel[:-1]) * width / 1280 == pytest.approx(30, abs=2)
    assert sum(item["dy"] for item in wheel[:-1]) * width / 1280 == pytest.approx(18, abs=2)
    assert [event for event in forwarded if event["kind"] != "wheel"] == [
        {"kind": "click", "x": pytest.approx(0.36, abs=0.01), "y": pytest.approx(0.52, abs=0.01)},
        {"kind": "click", "x": pytest.approx(0.50, abs=0.01), "y": pytest.approx(0.50, abs=0.01)},
        {"kind": "text", "text": "ação 🙂"},
        {"kind": "text", "text": "あ"},
        {"kind": "key", "key": "Backspace"},
        {"kind": "key", "key": "Enter"},
    ]


def test_browser_view_recovers_masked_frame_when_login_iframe_detaches(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")
    php = shutil.which("php")
    if not php or chrome_executable() is None:
        pytest.skip("PHP CLI e Chrome são necessários para capturar a aba.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    configuration = gateway.browser.configuration
    current = configuration.load()
    configuration.save(current | {"enabled": True}, current)
    runtime = gateway.browser.runtime
    login_url = "https://portal.example.test/login"
    iframe_url = "https://identity.example.test/challenge"

    async def intercept(route, _origins):
        html = '<input aria-label="Desafio">'
        if route.request.url == login_url:
            html = ('<input aria-label="Código" style="position:absolute;left:50px;top:100px;width:200px;height:28px">'
                    f'<iframe src="{iframe_url}"></iframe>')
        await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    monkeypatch.setattr(BrowserRuntime, "_route", staticmethod(intercept))
    with closing(gateway.database), closing(start_web_conversations(gateway)):
        target = gateway.store.web_create(owner, "Navegador com formulário")["id"]
        grant, _ = gateway.browser._effective("web:" + target, owner)
        lane = grant.lane
        check = lambda: None
        runtime.submit(runtime.navigate, lane, ("public", None, lane), None, login_url, check)
        page = runtime.selected[lane].page

        async def wait_for_iframe():
            await page.frame_locator("iframe").locator("input").wait_for()

        runtime.submit(wait_for_iframe)
        fields = runtime.submit(runtime.tool, lane, "inspect", {}, check)["elements"]
        field = next(item["target"] for item in fields if item["label"] == "Código")
        runtime.submit(runtime.tool, lane, "fill", {"target": field, "text": "fixture-secret", "sensitive": True}, check)

        evaluate_all = playwright.Locator.evaluate_all
        evaluated_frames = 0

        async def detach_during_mask(locator, *args, **kwargs):
            nonlocal evaluated_frames
            evaluated_frames += 1
            if evaluated_frames == 2:
                # O portal substitui o iframe enquanto a captura examina o formulário.
                await page.locator("iframe").evaluate("(iframe) => iframe.remove()")
            return await evaluate_all(locator, *args, **kwargs)

        monkeypatch.setattr(playwright.Locator, "evaluate_all", detach_during_mask)
        browser, _ = new_browser()
        with panel(php, tmp_path, monkeypatch) as (url, process):
            csrf = csrf_from(sign_in(browser, url, server=process))
            endpoint = f"/?browser-api=conversation&conversation={target}"
            viewer = {"action": "frame", "viewer": "masked-frame-viewer"}
            status, reply = request(browser, url, endpoint, viewer, csrf=csrf)
            assert status == 200, reply
            assert reply["status"] == "ready"
            with Image.open(BytesIO(b64decode(reply["frame"]))) as image:
                red, green, blue = image.getpixel((130, 115))
                assert red > 220 and green < 40 and blue > 220
