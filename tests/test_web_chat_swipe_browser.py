"""Gestos de toque com confirmação no catálogo responsivo."""
from contextlib import closing
import json
from pathlib import Path
import shutil

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


@pytest.mark.parametrize("width", [390, 1024])
def test_swipe_confirms_archive_and_delete_on_phone_and_tablet(tmp_path, monkeypatch, width):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    with closing(gateway.database):
        target = gateway.store.web_create(owner, "Chat para deslizar")["id"]
        gateway.store.web_create(owner, "Outro chat")
        browser, cookies = new_browser()
        script = f"const width = {width}; const target = {json.dumps(target)};\n" + r"""
            await command('Emulation.setDeviceMetricsOverride', {width, height: 844, deviceScaleFactor: 1, mobile: false});
            await command('Emulation.setTouchEmulationEnabled', {enabled: true});
            await command('Page.navigate', {url: base + '/?section=conversas'});
            const row = `document.querySelector('[data-chat-thread="${target}"]')?.closest('[data-chat-item]')`;
            const open = "document.querySelector('[data-chat-lifecycle-dialog]').open";
            const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
            await waitFor(row, 'Faltou o chat na lista.');
            if (width < 821) await click('[data-chat-show=threads]');
            const swipe = async (direction, short = false, vertical = false) => {
                await waitFor(`getComputedStyle((${row}).querySelector('.chat-thread-swipe-content')).transform === 'matrix(1, 0, 0, 1, 0, 0)'`, 'A linha não retornou à posição inicial.');
                await waitFor(`(() => { const r = (${row}); const b = r.getBoundingClientRect(); return r.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)); })()`, 'A linha deve estar acessível após fechar o diálogo.');
                const bounds = await evaluate(`(() => { const r = (${row}).getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2,w:r.width}; })()`);
                const delta = short ? 22 : Math.min(120, bounds.w * 0.42);
                const point = (step) => ({x: bounds.x + (vertical ? 0 : direction * delta * step), y: bounds.y + (vertical ? delta * step : 0), id: 1});
                await command('Input.dispatchTouchEvent', {type:'touchStart',touchPoints:[point(0)]});
                for (const step of [0.25, 0.5, 0.75, 1]) {
                    await command('Input.dispatchTouchEvent', {type:'touchMove',touchPoints:[point(step)]});
                }
                if (!short && !vertical) {
                    const action = direction < 0 ? 'delete' : 'archive';
                    await waitFor(`(${row})?.dataset.chatSwipe === '${action}'`, 'O gesto não expôs a ação correta.');
                    if (!await evaluate(`(() => {
                        const r = (${row});
                        const icon = r.querySelector('[data-chat-swipe-action="${action}"] svg');
                        const color = getComputedStyle(r.querySelector('.chat-thread-swipe-action')).backgroundColor;
                        return icon.getClientRects().length > 0 && color === '${direction < 0 ? 'rgb(189, 37, 45)' : 'rgb(242, 191, 56)'}';
                    })()`)) throw Error('Cor ou ícone do gesto incorreto.');
                }
                await command('Input.dispatchTouchEvent', {type:'touchEnd',touchPoints:[]});
            };
            await swipe(-1, true);
            if (await evaluate(open)) throw Error('Um gesto curto não deve abrir confirmação.');
            await swipe(1, false, true);
            if (await evaluate(open)) throw Error('Rolagem vertical não deve abrir confirmação.');
            await swipe(-1);
            await waitFor(open, 'Excluir deve pedir confirmação.');
            if (!await evaluate("document.querySelector('[data-chat-lifecycle-title]').textContent === 'Excluir conversa?'")) throw Error('Diálogo errado.');
            await click('[data-chat-lifecycle-cancel]');
            await waitFor('!' + open, 'Cancelar não fechou o diálogo.');
            if (!await evaluate(row)) throw Error('Cancelar excluiu o chat.');
            await swipe(1);
            await waitFor(open, 'Arquivar deve pedir confirmação.');
            await click('[data-chat-lifecycle-confirm]');
            await waitFor(`!(${row}) && !${open}`, 'Confirmar não arquivou o chat.');
            await click('[data-chat-show-archived]');
            await waitFor(row, 'O chat não apareceu nas arquivadas.');
            await swipe(-1);
            await waitFor(open, 'Excluir arquivada deve pedir confirmação.');
            await click('[data-chat-lifecycle-confirm]');
            await waitFor(`!(${row}) && !${open}`, 'Confirmar não excluiu o chat.');
        """
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, script)
