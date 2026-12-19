"""Exercita o controle por toque, a digitação e a área visível do navegador remoto."""

from base64 import b64encode
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import shutil

from PIL import Image
import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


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
    await click('take');
    await waitFor(`${keyboard}.hidden || ${keyboard}.disabled`, 'O teclado continuou disponível após devolver o controle.');
    if (await evaluate(`document.activeElement === ${typing}`)) throw Error('Devolver o controle manteve o editor em foco.');
    await click('close');
    await waitFor(`!${dialog}.open`, 'O visualizador continuou aberto.');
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
    controlling = False
    sequence = 1
    forwarded = []

    def viewer(_operation, _lane, action, payload, check, *, timeout):
        nonlocal controlling, sequence
        check()
        if action in {"take", "release"}:
            controlling = action == "take"
        if action == "take":
            sequence += 1
        if action == "input":
            assert controlling
            forwarded.append({key: value for key, value in payload.items() if key not in {"viewer", "action"}})
        return {
            "status": "paused" if controlling else "ready",
            "controlling": controlling,
            "sequence": sequence,
            "frame": frame if action == "frame" and payload.get("after") != sequence else None,
        }

    monkeypatch.setattr(gateway.browser.runtime, "started", lambda: True)
    monkeypatch.setattr(gateway.browser.runtime, "submit", viewer)
    with closing(gateway.database):
        target = gateway.store.web_create(owner, "Controle do navegador remoto")["id"]
        browser, cookies = new_browser()
        script = f"const width = {width}; const target = {json.dumps(target)};\n" + VIEWER_SCENARIO
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)

    assert forwarded == [
        {"kind": "click", "x": pytest.approx(0.36, abs=0.01), "y": pytest.approx(0.52, abs=0.01)},
        {"kind": "click", "x": pytest.approx(0.50, abs=0.01), "y": pytest.approx(0.50, abs=0.01)},
        {"kind": "text", "text": "ação 🙂"},
        {"kind": "text", "text": "あ"},
        {"kind": "key", "key": "Backspace"},
        {"kind": "key", "key": "Enter"},
    ]
