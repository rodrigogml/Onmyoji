"""Limites e interrupção na Web com o Gateway real e sem iniciar o Codex."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import shutil
from uuid import uuid4

import pytest

from onmyoji_daemon.telegram import ConversationExecution
from onmyoji_daemon.web_conversations import service
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


SETTINGS = "/api/conversations/execution-settings"


@contextmanager
def execution_panel(tmp_path, monkeypatch, *, chat=False):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    if chat:
        (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)

    def no_app_server():
        raise RuntimeError("O Codex está desligado durante o teste.")

    monkeypatch.setattr(gateway, "_app_client", no_app_server)
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    browser, cookies = new_browser()
    with closing(gateway.database), closing(service.start_web_conversations(gateway)), panel(
        php, tmp_path, monkeypatch, proxied=True,
    ) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        yield gateway, url, browser, cookies, csrf


def test_execution_settings_proxy_without_chat(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch) as (_, url, browser, _, csrf):
        assert request(new_browser()[0], url, SETTINGS)[0] == 401
        assert request(browser, url, "/api/conversations")[0] == 503
        status, _, page = open_panel(browser, url, "/?section=execucao")
        assert status == 200 and "data-execution-settings" in page
        assert page.index(">Codex CLI</span>") < page.index(">Execução das conversas</span>")
        status, current = request(browser, url, SETTINGS)
        assert status == 200
        edited = {"revision": current["revision"], "settings": dict(current["settings"], turn_timeout_seconds=3661)}
        assert request(browser, url, SETTINGS, edited)[0] == 403
        assert request(browser, url, SETTINGS, edited, method="PATCH", csrf=csrf)[0] == 405
        assert request(browser, url, SETTINGS, edited, csrf=csrf)[0] == 200
        assert request(browser, url, SETTINGS, edited, csrf=csrf)[0] == 409
        assert request(browser, url, SETTINGS)[1]["settings"] == edited["settings"]


def test_execution_screen_keeps_seconds_without_limit(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch) as (_, url, browser, cookies, csrf):
        current = request(browser, url, SETTINGS)[1]
        edited = {"revision": current["revision"], "settings": dict(current["settings"], turn_timeout_seconds=3661)}
        assert request(browser, url, SETTINGS, edited, csrf=csrf)[0] == 200
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 700, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=execucao'});
    const form = "document.querySelector('[data-execution-settings]')";
    await waitFor(`${form}?.querySelector('button[type=submit]:enabled')`, 'A tela não carregou os limites.');
    if (!await evaluate(`(() => {
        const form = ${form};
        const inputs = form.elements;
        if ([inputs.hours, inputs.minutes, inputs.seconds].some(input => input.value !== '1')) return false;
        for (const input of [inputs.hours, inputs.minutes, inputs.seconds]) input.value = 0;
        inputs.seconds.dispatchEvent(new Event('input', {bubbles: true}));
        if (form.checkValidity()) return false;
        inputs.turn_timeout_enabled.value = 'false';
        inputs.turn_timeout_enabled.dispatchEvent(new Event('input', {bubbles: true}));
        if (form.querySelector('[data-execution-warning]').hidden || !inputs.hours.matches(':disabled')
            || form.scrollWidth > form.clientWidth + 1) return false;
        form.requestSubmit();
        return true;
    })()`)) throw Error('A duração e o aviso de vaga única devem caber na tela e refletir a configuração.');
    await waitFor(`!${form}.querySelector('[type=submit]').disabled`, 'A gravação não terminou.');
""")
        assert request(browser, url, SETTINGS)[1]["settings"] == dict(edited["settings"], turn_timeout_enabled=False)


def test_stop_pause_and_resume_conversation(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch, chat=True) as (gateway, url, browser, cookies, csrf):
        owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        conversation = gateway.store.web_create(owner)["id"]
        other = gateway.store.web_create(owner)["id"]
        address = "web:" + conversation
        gateway.store.web_submit(owner, conversation, uuid4().hex, "Turno em andamento")
        inbox = gateway.store.next_input(address, 0)
        execution = gateway.store.reserve(address, 0, inbox["id"], 30)
        gateway.store.bind(execution, "epoch", "thread", "turn")
        gateway.store.operation_result(gateway.store.operation(inbox["id"], execution, "turn/start", None), "accepted")
        gateway._slots[address] = ConversationExecution(execution, address, 0, inbox)
        path = f"/api/conversations/{conversation}"
        for action in ("stop", "resume-queue"):
            assert request(browser, url, path + "/" + action)[0] == 405
            assert request(browser, url, path + "/" + action, {})[0] == 403
        assert request(browser, url, path + "/stop", {"token": uuid4().hex}, csrf=csrf)[0] == 409

        # Só o término do turno é simulado. A requisição do navegador persiste a pausa normalmente.
        stop = service.stop

        def confirm(*args):
            result = stop(*args)
            gateway.store.save_terminal_output(execution, "interrupted", None, "", "text", False)
            return result

        monkeypatch.setattr(service, "stop", confirm)
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 700, deviceScaleFactor: 1, mobile: false});
    const node = name => `document.querySelector('[data-chat-${name}]')`;
    const stop = node('stop'), send = node('send'), resume = node('resume-queue');
    const input = node('input'), paused = node('paused'), picker = node('queued-items');
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(node('thread="__CID__"'), 'A conversa não apareceu.');
    await evaluate(`${node('thread="__CID__"')}.click()`);
    await waitFor(`!${stop}.hidden && !${stop}.disabled`, 'O turno ativo não ofereceu a parada.');
    if (!await evaluate(`(() => {
        const stop = ${stop}, send = ${send};
        const a = stop.getBoundingClientRect(), b = send.getBoundingClientRect();
        const buttons = [...stop.closest('.chat-compose-row').querySelectorAll('button:not([hidden])')];
        const aligned = buttons.every((button, i) => !i
            || buttons[i - 1].getBoundingClientRect().right <= button.getBoundingClientRect().left);
        return aligned && stop.type === 'button' && stop.nextElementSibling === send && stop.getAttribute('aria-label')
            && a.width === b.width && a.height === b.height && a.width > 0 && a.right < b.left
            && a.top === b.top && b.right <= innerWidth;
    })()`)) throw Error('O botão de parada deve ficar ao lado do envio, com o mesmo tamanho.');
    const label = node('composer-status-label');
    if (!await evaluate(`(() => {
        const badge = ${label}.parentElement;
        if (!badge.querySelector('[data-chat-elapsed]')) return false;
        ${stop}.click();
        return ${stop}.disabled && ${label}.textContent === 'Interrompendo…' && !badge.querySelector('[data-chat-elapsed]');
    })()`)) throw Error('A segunda parada deve ficar bloqueada durante a confirmação.');
    await waitFor(`${stop}.hidden && !${paused}.hidden && !${resume}.disabled`, 'A fila vazia não ficou pausada.');
    await evaluate(`${node('thread="__OTHER__"')}.click()`);
    await waitFor(`${stop}.hidden && ${paused}.hidden`, 'A pausa não deve ser exibida em outra conversa.');
    await evaluate(`${node('thread="__CID__"')}.click()`);
    await waitFor(`!${paused}.hidden && !${resume}.disabled`, 'A pausa se perdeu ao alternar entre as conversas.');
    for (const text of ['Primeiro', 'Segundo', 'Terceiro']) {
        await evaluate(`(() => {
            ${input}.value = '${text}';
            ${input}.dispatchEvent(new Event('input', {bubbles: true}));
            if ('${text}' === 'Segundo') ${input}.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', ctrlKey: true}));
            else ${send}.click();
        })()`);
        await waitFor(`!${input}.value && !${input}.readOnly && !${resume}.disabled`, 'A fila não recebeu ' + text);
    }
    const expected = '1. Primeiro|2. Segundo|3. Terceiro';
    const ordered = `[...${picker}.options].map(item => item.label).join('|') === '${expected}'`;
    await waitFor(`!${picker}.hidden && ${ordered}`, 'Os envios durante a pausa devem aparecer separados e em ordem.');
    const visiblePicker = `${picker}.getBoundingClientRect().width > 30 && ${picker}.getBoundingClientRect().right < innerWidth`;
    if (!await evaluate(visiblePicker)) throw Error('O seletor da fila deve caber na janela.');
    const previous = await evaluate('performance.timeOrigin');
    await command('Page.reload');
    await waitFor(`performance.timeOrigin !== ${previous} && ${paused} && !${paused}.hidden && ${stop}.hidden && ${ordered}`,
        'A pausa não persistiu após recarregar.');
    await evaluate(`(() => {
        ${picker}.selectedIndex = 1;
        ${picker}.dispatchEvent(new Event('change', {bubbles: true}));
        ${node('queued-menu')}.click();
    })()`);
    const steer = node('queue-action="steer"');
    if (!await evaluate(`${steer}.disabled`)) throw Error('Não se pode direcionar uma mensagem durante a pausa.');
    await evaluate(`${node('queue-action="discard"')}.click()`);
    await waitFor(`[...${picker}.options].map(item => item.label).join('|') === '1. Primeiro|2. Terceiro'
        && !${resume}.disabled`, 'O descarte deve remover somente o item selecionado.');
    await evaluate(`(() => {
        ${picker}.selectedIndex = 1;
        ${picker}.dispatchEvent(new Event('change', {bubbles: true}));
        ${node('queued-menu')}.click();
        ${node('queue-action="edit"')}.click();
    })()`);
    await waitFor(`${input}.value === 'Terceiro' && !${input}.readOnly && ${picker}.hidden`,
        'A edição deve recuperar somente a mensagem selecionada.');
    await evaluate(`(() => {
        ${input}.value += ' editado';
        ${input}.dispatchEvent(new Event('input', {bubbles: true}));
        ${send}.click();
    })()`);
    await waitFor(`[...${picker}.options].map(item => item.label).join('|') === '1. Primeiro|2. Terceiro editado'
        && !${resume}.disabled`, 'O reenvio precisa criar um novo item no fim da fila.');
    await evaluate(`${resume}.click()`);
    await waitFor(`${paused}.hidden && ${stop}.hidden`, 'Retomar a fila não deve reiniciar o turno interrompido.');
""".replace("__CID__", conversation).replace("__OTHER__", other))
        assert gateway._slots[address].cancel_requested
        assert gateway.store.next_input(address, 0)["text"] == "Primeiro"
