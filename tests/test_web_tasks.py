"""Exercita a área de Tarefas pelo painel PHP e pelo navegador."""

from contextlib import closing
import json
from pathlib import Path
import shutil
from urllib.request import Request
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.tasks.service import TasksService
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


@pytest.fixture
def tasks_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with closing(gateway.database), closing(start_web_conversations(gateway)):
        with panel(php, tmp_path, monkeypatch) as (url, process):
            page = sign_in(browser, url, server=process)
            yield url, browser, cookies, csrf_from(page)


def test_tasks_api_reuses_admin_session_and_csrf(tasks_panel):
    url, browser, _, csrf = tasks_panel
    unsigned, _ = new_browser()
    assert request(unsigned, url, "/api/tasks")[0] == 401
    assert request(browser, url, "/api/tasks", {"title": "Revisar"})[0] == 403
    status, _, html = open_panel(browser, url, "/?section=tarefas")
    assert status == 200 and "Criação rápida" in html
    assert html.index(">Conversas</span>") < html.index(">Tarefas</span>")
    status, item = request(browser, url, "/api/tasks", {"title": "Revisar", "request_id": uuid4().hex}, csrf=csrf)
    assert status == 201 and item["folder"] == "inbox"
    assert item["priority"] == 4 and item["responsible"] == "user"
    assert [row["id"] for row in request(browser, url, "/api/tasks?view=undated&priority=4")[1]["items"]] == [item["id"]]
    assert request(browser, url, f"/api/tasks/{item['id']}/run", {"request_id": uuid4().hex}, csrf=csrf)[0] == 503
    assert request(browser, url, f"/api/tasks/{item['id']}/complete", {"request_id": uuid4().hex}, csrf=csrf)[1]["closed_at"]
    assert request(browser, url, "/api/tasks?view=completed")[1]["items"][0]["id"] == item["id"]


def test_quick_entry_accepts_mixed_syntax_and_automatic_dictation(tasks_panel, monkeypatch):
    url, browser, _, csrf = tasks_panel
    status, data = request(browser, url, "/api/tasks/preview",
                           {"text": "Revisar td qua, fri às 20h %relatório p2"}, csrf=csrf)
    assert status == 200 and not data["warnings"]
    preview = data["preview"]
    assert (preview["title"], preview["time"], preview["priority"], preview["new_tags"]) == (
        "Revisar", "20:00", 2, ["relatório"])
    assert preview["recurrence"]["selectors"] == [{"kind": "weekday", "value": 2}, {"kind": "weekday", "value": 4}]
    status, data = request(browser, url, "/api/tasks/preview", {"text": "Revisar +5 days"}, csrf=csrf)
    assert status == 200 and not data["warnings"] and data["preview"]["date"]

    def transcribe_auto(self, stream, size, audio_format, language):
        assert stream.read(size) == b"audio"
        assert (audio_format, language) == ("webm", None)
        return {"text": "Revisar ev wed"}

    monkeypatch.setattr(TasksService, "transcribe", transcribe_auto)
    upload = Request(url + "/api/tasks/dictation?format=webm", data=b"audio", headers={
        "Content-Type": "application/octet-stream", "X-CSRF-Token": csrf, "Accept": "application/json",
    })
    with browser.open(upload, timeout=10) as response:
        assert json.load(response)["text"] == "Revisar ev wed"


def test_quick_entry_date_range_and_completion_in_mobile_browser(tasks_panel, tmp_path):
    url, browser, cookies, csrf = tasks_panel
    status, folder = request(browser, url, "/api/tasks/folders", {"name": "Financeiro"}, csrf=csrf)
    assert status == 201
    run_browser_check(tmp_path, url, cookies, r"""
        await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
        await command('Page.navigate', {url: base + '/?section=tarefas'});
        await waitFor("document.querySelector('[data-tasks-dates] [aria-current=date]')", 'A régua de datas não abriu.');
        const headerGap = `document.querySelector('.tasks-page > header').getBoundingClientRect().top
            - document.querySelector('.topbar').getBoundingClientRect().bottom`;
        if (Math.abs(await evaluate(headerGap)) > 1) throw Error('Há espaço acima da barra de Tarefas no celular.');
        if (!await evaluate(`(() => {
            const create = document.querySelector('.tasks-page [data-tasks-open=create]');
            const reference = document.createElement('button');
            reference.className = 'chat-new-button';
            document.body.append(reference);
            const sameBackground = getComputedStyle(create).backgroundColor === getComputedStyle(reference).backgroundColor;
            reference.remove();
            return sameBackground;
        })()`)) throw Error('O botão de nova tarefa perdeu o estilo primário de Nova conversa.');
        for (const [action, dialog] of [['settings', 'settings'], ['create', 'edit']]) {
            const button = `document.querySelector('.chat-conversation-header [data-tasks-open=${action}]')`;
            const target = `document.querySelector('[data-tasks-dialog=${dialog}]')`;
            if (!await evaluate(`${button}.querySelector('svg') && !${button}.textContent.trim() && ${button}.ariaLabel`)) {
                throw Error(`A ação ${action} deve ter ícone e nome acessível na barra de Tarefas.`);
            }
            await evaluate(`${button}.click()`);
            await waitFor(`${target}.open`, `A ação ${action} não abriu o diálogo.`);
            await evaluate(`${target}.close()`);
        }
        await evaluate(`document.querySelector('#tasks-quick-text').value = 'Revisar proposta amanhã';
            document.querySelector('[data-tasks-quick]').requestSubmit()`);
        await waitFor("document.querySelector('[data-tasks-dialog=edit]').open", 'A prévia da tarefa não abriu.');
        await evaluate("document.querySelector('[data-tasks-editor]').requestSubmit()");
        await waitFor("!document.querySelector('[data-tasks-dialog=edit]').open", 'A tarefa não foi salva.');
        await evaluate(`document.querySelector('[data-tasks-dates] [aria-current=date]').nextElementSibling
            .dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', shiftKey: true, bubbles: true}))`);
        await waitFor("!document.querySelector('[data-tasks-range]').hidden", 'A opção de estender o período não apareceu.');
        await evaluate("document.querySelector('[data-tasks-extend]').click()");
        await waitFor("document.querySelector('[data-tasks-items]').textContent.includes('Revisar proposta')",
            'A tarefa de amanhã não apareceu no período.');
        await evaluate("document.querySelector('[aria-label=\"Concluir Revisar proposta\"]').click()");
        await waitFor("document.querySelector('[data-tasks-items]').textContent.includes('Nenhuma tarefa')",
            'A tarefa concluída ficou na lista aberta.');
        await evaluate("document.querySelector('[data-tasks-view=completed]').click()");
        await waitFor("document.querySelector('[data-tasks-items]').textContent.includes('Revisar proposta')",
            'A tarefa não entrou em Concluídas.');
        if (!await evaluate("document.querySelector('[data-tasks-quick].chat-composer > textarea') && !document.querySelector('[data-tasks-language]')")) {
            throw Error('A criação rápida deve usar o compositor sem seletor de idioma.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-priority]').click()");
        await waitFor("document.querySelector('#tasks-quick-priorities').matches(':popover-open')", 'O menu de prioridade não abriu.');
        await evaluate("document.querySelector('[data-priority=\"2\"]').click()");
        await evaluate("document.querySelector('[data-tasks-quick-folder]').click()");
        await waitFor("document.querySelector('#tasks-quick-folders').matches(':popover-open')", 'O menu de pastas não abriu.');
        await evaluate(`Array.from(document.querySelectorAll('#tasks-quick-folders button'))
            .find((button) => button.textContent.includes('Financeiro')).click()`);
        await evaluate(`document.querySelector('#tasks-quick-text').value = 'Conferir extrato ev wed, sex at 8am p1';
            document.querySelector('[data-tasks-quick]').requestSubmit()`);
        await waitFor("document.querySelector('[data-tasks-dialog=edit]').open", 'A prévia bilíngue não abriu.');
        if (!await evaluate(`(() => {
            const fields = document.querySelector('[data-tasks-editor]').elements;
            return fields.priority.value === '2' && fields.folder.selectedOptions[0].textContent.includes('Financeiro')
                && fields.time.value === '08:00' && fields.recurrence.value === 'custom';
        })()`)) throw Error('As escolhas da barra ou a recorrência se perderam na prévia.');
        await evaluate("document.querySelector('[data-tasks-editor]').requestSubmit()");
        await waitFor("!document.querySelector('[data-tasks-dialog=edit]').open", 'A regra personalizada não foi salva.');
        if (!await evaluate("document.documentElement.scrollWidth <= innerWidth")) throw Error('Tarefas transbordou no celular.');
        await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
        await evaluate('window.scrollTo(0, 0)');
        if (Math.abs(await evaluate(headerGap)) > 1) throw Error('Há espaço acima da barra de Tarefas no desktop.');
    """)
    status, saved = request(browser, url, "/api/tasks?view=folder&folder=" + folder["id"])
    assert status == 200
    [item] = saved["items"]
    assert item["title"] == "Conferir extrato" and item["priority"] == 2
    assert item["recurrence"]["selectors"] == [{"kind": "weekday", "value": 2}, {"kind": "weekday", "value": 4}]
