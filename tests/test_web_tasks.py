"""Exercita a área de Tarefas pelo painel PHP e pelo navegador."""

from contextlib import closing
import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlencode
from urllib.request import Request
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from onmyoji_daemon.tasks.service import TasksService
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check
from webui import start


@pytest.fixture
def tasks_panel(tmp_path, monkeypatch, request):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    config = tmp_path / "configs/onmyoji-system.toml"
    config.write_text("schema_version = 1\n" + config.read_text(encoding="utf-8")
                      + '\n[shikigami]\nidentity = "Shikigami Teste"\ninstalled = true\n', encoding="utf-8")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    gateway.store.projects.create(owner, "Revisão P4")
    if getattr(request, "param", False):
        monkeypatch.setattr(start, "TASK_PATH", re.compile(r"(?!)"))
    browser, cookies = new_browser()
    with closing(gateway.database), closing(start_web_conversations(gateway)):
        with panel(php, tmp_path, monkeypatch, proxied=True) as (url, process):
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
    status, data = request(browser, url, "/api/tasks/preview",
                           {"text": "P4 Revisar P10 P11 P2x p1 no caixa P3", "priority": 2}, csrf=csrf)
    assert status == 200
    assert data["preview"] == {"title": "P4 Revisar P10 P11 P2x p1 no caixa P3", "priority": 2}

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


def test_prompt_conflicts_keep_first_definition_and_manual_choices_keep_all_text(tasks_panel):
    url, browser, _, csrf = tasks_panel
    [project] = request(browser, url, "/api/tasks")[1]["projects"]

    def preview(entry, **fields):
        status, response = request(browser, url, "/api/tasks/preview", {"text": entry, **fields}, csrf=csrf)
        assert status == 200, response
        return response["preview"]

    title = "p2 revisar p4 documentos p3"
    assert preview(title) == {"title": "p2 revisar documentos", "priority": 3}
    assert preview(title, priority=1) == {"title": title, "priority": 1}
    title = r"/primeira revisar /segunda /sub\ pasta"
    assert preview(title) == {"title": "/primeira revisar", "folder_path": ["sub pasta"]}
    assert preview(title, folder="inbox") == {"title": title, "folder": "inbox"}
    title = 'revisar #"Revisão P4" #Ausente #"Revisão P4"'
    assert preview(title) == {"title": 'revisar #"Revisão P4" #Ausente', "project": project["id"]}
    assert preview(title, project=None) == {"title": title, "project": None}
    title = 'revisar +Você +Inválido +"Shikigami Teste"'
    assert preview(title) == {"title": "revisar +Você +Inválido", "responsible": "agent"}
    assert preview(title, responsible="user") == {"title": title, "responsible": "user"}
    title = "hoje revisar amanhã"
    auto = preview(title)
    assert auto["title"] == "hoje revisar" and auto["date"] == preview("revisar amanhã")["date"]
    assert preview(title, date="2027-01-05") == {"title": title, "date": "2027-01-05"}


def test_prompt_folder_path_is_created_only_with_a_valid_task_and_can_be_retried(tasks_panel):
    url, browser, _, csrf = tasks_panel
    status, result = request(browser, url, "/api/tasks/preview",
                             {"text": r"Conferir /pasta/sub\ pasta P2 ev wed, fri"}, csrf=csrf)
    assert status == 200 and not result["warnings"]
    assert result["preview"]["folder_path"] == ["pasta", "sub pasta"]
    assert [folder["name"] for folder in request(browser, url, "/api/tasks")[1]["folders"]] == ["Inbox"]
    invalid = {**result["preview"], "title": "", "request_id": uuid4().hex}
    assert request(browser, url, "/api/tasks", invalid, csrf=csrf)[0] == 400
    assert [folder["name"] for folder in request(browser, url, "/api/tasks")[1]["folders"]] == ["Inbox"]
    payload = {**result["preview"], "request_id": uuid4().hex}
    status, saved = request(browser, url, "/api/tasks", payload, csrf=csrf)
    assert status == 201 and saved["title"] == "Conferir" and saved["priority"] == 2
    assert request(browser, url, "/api/tasks", payload, csrf=csrf)[1]["id"] == saved["id"]
    folder = next(folder for folder in request(browser, url, "/api/tasks")[1]["folders"] if folder["id"] == saved["folder"])
    assert folder["path"] == r"\pasta\sub pasta"
    status, existing = request(browser, url, "/api/tasks/preview",
                               {"text": r"Conferir /PASTA/Sub\ Pasta"}, csrf=csrf)
    assert status == 200 and existing["preview"] == {"title": "Conferir", "folder": saved["folder"]}


def test_preview_validates_assignee_project_and_schedule_through_panel_proxy(tasks_panel):
    url, browser, _, csrf = tasks_panel
    for fields, message in [
        ({"text": "Revisar #"}, "Comando de projeto incompleto"),
        ({"text": "Revisar #Ausente"}, "Projeto «Ausente» não encontrado"),
        ({"text": "Revisar +OutraPessoa"}, "Responsável «OutraPessoa» inválido"),
        ({"text": "Revisar every 32nd"}, "Recorrência não reconhecida"),
        ({"text": "Revisar", "date_text": "qualquer coisa"}, "Data ou recorrência não reconhecida"),
    ]:
        status, result = request(browser, url, "/api/tasks/preview", fields, csrf=csrf)
        assert status == 400 and message in result["error"]["message"]

    status, result = request(browser, url, "/api/tasks/preview", {
        "text": 'Revisar +"Shikigami Teste"', "date_text": "ev wed, fri às 9h",
    }, csrf=csrf)
    assert status == 200 and result["preview"]["responsible"] == "agent"
    assert result["preview"]["time"] == "09:00" and result["preview"]["recurrence"]["unit"] == "calendar"
    status, result = request(browser, url, "/api/tasks/preview", {"text": "Revisar +Você"}, csrf=csrf)
    assert status == 200 and result["preview"]["responsible"] == "user"

    status, result = request(browser, url, "/api/tasks/preview", {"text": "p3 ev wed, fri revisar"}, csrf=csrf)
    assert status == 200 and result["preview"]["title"] == "revisar" and result["preview"]["priority"] == 3
    assert result["preview"]["date"] and result["preview"]["recurrence"]["unit"] == "calendar"
    status, result = request(browser, url, "/api/tasks/preview", {"text": "amanhã", "draft": True}, csrf=csrf)
    assert status == 200 and result["preview"]["date"] and result["preview"]["title"] == ""
    assert request(browser, url, "/api/tasks/preview", {"text": "amanhã"}, csrf=csrf)[0] == 400


@pytest.mark.parametrize("tasks_panel", [True], indirect=True)
def test_tasks_recover_through_an_already_open_launcher(tasks_panel, tmp_path):
    url, browser, cookies, csrf = tasks_panel

    def location(path, method=None):
        values = {"tasks-api": "/api/tasks" + path}
        if method:
            values["tasks-method"] = method
        return "/?" + urlencode(values)

    assert open_panel(browser, url, "/api/tasks")[0] == 404
    assert request(new_browser()[0], url, location(""))[0] == 401
    assert request(browser, url, location("/settings", "PATCH"), {"timezone": "UTC"})[0] == 403
    assert request(browser, url, location("/settings", "PATCH"), {"timezone": "UTC"}, csrf=csrf)[0] == 200
    assert request(browser, url, location("/settings", "PATCH"))[0] == 400
    status, folder = request(browser, url, location("/folders"), {"name": "Temporária"}, csrf=csrf)
    assert status == 201
    assert request(browser, url, location("/folders/" + folder["id"], "DELETE"), method="POST", csrf=csrf)[0] == 200
    run_browser_check(tmp_path, url, cookies, r"""
        await command('Page.navigate', {url: base + '/?section=tarefas'});
        await waitFor("document.querySelector('[data-tasks-dates] [aria-current=date]')", 'Tarefas não carregou pelo lançador anterior.');
        await evaluate("document.querySelector('[data-tasks-open=create]').click()");
        await evaluate("document.querySelector('[data-tasks-quick-project]').click()");
        await waitFor("document.querySelector('#tasks-quick-projects:popover-open').textContent.includes('Revisão P4')", 'Projetos não carregou.');
        await evaluate(`document.querySelector('#tasks-quick-projects').hidePopover();
            const input = document.querySelector('#tasks-quick-text');
            input.value = 'p3 ev wed, fri revisar';
            input.dispatchEvent(new Event('input', { bubbles: true }));`);
        await waitFor("document.querySelector('[data-tasks-quick-summary]').textContent.includes('Primeira ocorrência:')",
            'A data inicial não foi explicada.');
        await evaluate("document.querySelector('[data-tasks-quick]').requestSubmit()");
        await waitFor("document.querySelector('[data-tasks-dialog=edit]').open", 'A revisão não abriu.');
        await evaluate("document.querySelector('[data-tasks-editor]').requestSubmit()");
        await waitFor("!document.querySelector('[data-tasks-dialog=edit]').open", 'A gravação pelo lançador anterior falhou.');
    """)
    [item] = request(browser, url, location(""))[1]["items"]
    assert item["title"] == "revisar" and item["priority"] == 3


def test_dictation_reserves_media_before_permission_and_releases_on_failure_or_close(tasks_panel, tmp_path):
    url, _, cookies, _ = tasks_panel
    run_browser_check(tmp_path, url, cookies, r"""
        await command('Page.navigate', {url: base + '/?section=tarefas'});
        await waitFor("document.querySelector('[data-tasks-dates] [aria-current=date]')", 'Tarefas não carregou.');
        await evaluate(`
            window.openQuick = () => document.querySelector('[data-tasks-open=create]').click();
            window.dictate = document.querySelector('[data-tasks-dictation]');
            window.reserved = async () => (await navigator.locks.query()).held
                .some(lock => lock.name === 'onmyoji.chat.media');
            navigator.mediaDevices.getUserMedia = () => new Promise((resolve, reject) => {
                window.deny = () => reject(new DOMException('denied', 'NotAllowedError'));
                window.grant = () => {
                    const audio = new AudioContext();
                    window.stream = audio.createMediaStreamDestination().stream;
                    resolve(stream);
                };
            });
            openQuick();
            dictate.click();
        `);
        await waitFor("reserved()", 'O ditado deve bloquear o rádio enquanto aguarda o microfone.');
        await evaluate("deny()");
        await waitFor("!dictate.disabled && reserved().then(busy => !busy)", 'A recusa do microfone manteve a reserva.');
        await evaluate("dictate.click(); dictate.closest('dialog').close()");
        await waitFor("reserved().then(busy => !busy)", 'O cancelamento da permissão manteve a reserva.');
        await evaluate("grant()");
        await waitFor("stream.getTracks()[0].readyState === 'ended' && !dictate.disabled", 'A permissão atrasada reabriu o microfone.');
        await evaluate("openQuick(); dictate.click(); grant()");
        await waitFor("dictate.ariaPressed === 'true' && reserved()", 'A gravação deixou de bloquear o rádio.');
        await evaluate("dictate.closest('dialog').close()");
        await waitFor("stream.getTracks()[0].readyState === 'ended' && reserved().then(busy => !busy)",
            'Encerrar o ditado manteve o microfone ou a reserva do rádio.');
        await evaluate("openQuick(); dictate.click()");
        await waitFor("reserved()", 'A nova solicitação não reservou o microfone.');
        await evaluate("document.querySelector('[data-tasks-workspace]').remove(); document.dispatchEvent(new Event('portal:section'))");
        await waitFor("reserved().then(busy => !busy)", 'Sair da seção manteve a reserva do ditado.');
    """)


def test_quick_entry_date_range_and_completion_in_mobile_browser(tasks_panel, tmp_path):
    url, browser, cookies, csrf = tasks_panel
    status, folder = request(browser, url, "/api/tasks/folders", {"name": "Financeiro"}, csrf=csrf)
    assert status == 201
    [project] = request(browser, url, "/api/tasks")[1]["projects"]
    run_browser_check(tmp_path, url, cookies, r"""
        await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
        await command('Page.navigate', {url: base + '/?section=tarefas'});
        await waitFor("document.querySelector('[data-tasks-dates] [aria-current=date]')", 'A régua de datas não abriu.');
        const headerGap = `document.querySelector('.tasks-page > header').getBoundingClientRect().top
            - document.querySelector('.topbar').getBoundingClientRect().bottom`;
        const fullWidth = `(() => {
            const bar = document.querySelector('.tasks-page > header').getBoundingClientRect();
            const main = document.querySelector('#main-content').getBoundingClientRect();
            return Math.abs(bar.left - main.left) < 1 && Math.abs(bar.right - main.right) < 1;
        })()`;
        if (Math.abs(await evaluate(headerGap)) > 1) throw Error('Há espaço acima da barra de Tarefas no celular.');
        if (!await evaluate(fullWidth)) throw Error('Há margens laterais na barra de Tarefas no celular.');
        if (await evaluate("document.querySelector('[data-tasks-quick]').getClientRects().length")) {
            throw Error('O compositor apareceu fora do diálogo.');
        }
        if (!await evaluate(`(() => {
            const create = document.querySelector('.tasks-page [data-tasks-open=create]');
            const reference = document.createElement('button');
            reference.className = 'chat-new-button';
            document.body.append(reference);
            const sameBackground = getComputedStyle(create).backgroundColor === getComputedStyle(reference).backgroundColor;
            reference.remove();
            return sameBackground;
        })()`)) throw Error('O botão de nova tarefa perdeu o estilo primário de Nova conversa.');
        for (const [action, dialog] of [['settings', 'settings'], ['create', 'quick']]) {
            const button = `document.querySelector('.chat-conversation-header [data-tasks-open=${action}]')`;
            const target = `document.querySelector('[data-tasks-dialog=${dialog}]')`;
            if (!await evaluate(`${button}.querySelector('svg') && !${button}.textContent.trim() && ${button}.ariaLabel`)) {
                throw Error(`A ação ${action} deve ter ícone e nome acessível na barra de Tarefas.`);
            }
            await evaluate(`${button}.click()`);
            await waitFor(`${target}.open`, `A ação ${action} não abriu o diálogo.`);
            await evaluate(`${target}.close()`);
        }
        await evaluate("document.querySelector('[data-tasks-open=create]').click()");
        await evaluate(`Object.defineProperties(visualViewport, {
            height: { configurable: true, value: 355 }, offsetTop: { configurable: true, value: 25 }
        }); visualViewport.dispatchEvent(new Event('resize'));`);
        await waitFor(`(() => {
            const modal = document.querySelector('[data-tasks-dialog=quick]:modal');
            const rect = modal?.getBoundingClientRect();
            return rect && rect.top > 25 && rect.top < 75 && rect.bottom <= 380;
        })()`, 'O diálogo não ficou perto do topo da área acima do teclado.');
        await evaluate(`delete visualViewport.height; delete visualViewport.offsetTop;
            visualViewport.dispatchEvent(new Event('resize'));`);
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
        await evaluate("document.querySelector('[data-tasks-open=create]').click()");
        if (!await evaluate("document.querySelector('[data-tasks-quick].chat-composer textarea') && !document.querySelector('[data-tasks-language]')")) {
            throw Error('A criação rápida deve usar o compositor sem seletor de idioma.');
        }
        async function typePrompt(value) {
            await evaluate(`(() => {
                const input = document.querySelector('#tasks-quick-text');
                input.value = ${JSON.stringify(value)};
                input.dispatchEvent(new Event('input', { bubbles: true }));
            })()`);
        }
        const menu = '[data-tasks-quick-suggestions]:popover-open #tasks-quick-options';
        await evaluate("document.querySelector('[data-tasks-quick-project]').click()");
        await waitFor("document.querySelector('#tasks-quick-projects:popover-open button[data-value]:not([data-value=\"\"])')?.textContent.includes('Revisão P4')",
            'O botão de projetos não mostrou os projetos ativos.');
        await evaluate("document.querySelector('#tasks-quick-projects').hidePopover()");
        if (!await evaluate("document.querySelector('[data-tasks-quick-owner]').textContent.trim() === ''")) {
            throw Error('O botão de responsável deve exibir somente o ícone.');
        }
        await waitFor(`document.querySelector('[data-tasks-dialog=quick]').style.getPropertyValue('--portal-viewport-top')
            === visualViewport.offsetTop + 'px'`, 'O diálogo não se ajustou à área visível.');
        const modalPosition = "document.querySelector('[data-tasks-dialog=quick]').getBoundingClientRect().top";
        const modalTop = await evaluate(modalPosition);
        await typePrompt('amanhã');
        await waitFor("document.querySelector('[data-tasks-quick-summary]').textContent.includes('Início:')",
            'Digitar só a data não mostrou a explicação.');
        if (Math.abs(await evaluate(modalPosition) - modalTop) > 1) {
            throw Error('A explicação da data deslocou o diálogo.');
        }
        if (!await evaluate(`(() => {
            const date = document.querySelector('[data-tasks-quick-date]');
            return !date.textContent.trim() && date.classList.contains('tasks-tool-selected');
        })()`)) throw Error('A data selecionada deve destacar o ícone sem acrescentar texto.');
        await typePrompt('Revisar #');
        await waitFor(`document.querySelector('${menu} [role=option]')?.textContent.includes('Revisão P4')`,
            'O menu de projetos não abriu com #.');
        if (!await evaluate(`(() => {
            const picker = document.querySelector('[data-tasks-quick-suggestions]:popover-open');
            const prompt = document.querySelector('[data-tasks-quick]');
            return !prompt.contains(picker) && picker.getBoundingClientRect().top > prompt.getBoundingClientRect().bottom;
        })()`)) throw Error('As sugestões devem flutuar abaixo do prompt.');
        await evaluate(`for (const key of ['ArrowDown', 'Enter']) {
            document.querySelector('#tasks-quick-text').dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
        }`);
        if (!await evaluate("document.querySelector('[data-tasks-quick-project]').ariaLabel.includes('Revisão P4')")) {
            throw Error('A escolha do projeto pelo teclado não atualizou a barra.');
        }
        if (!await evaluate(`(() => {
            const project = document.querySelector('[data-tasks-quick-project]');
            return !project.textContent.trim() && project.classList.contains('tasks-tool-selected');
        })()`)) throw Error('O projeto selecionado deve destacar o ícone sem acrescentar texto.');
        await evaluate("document.querySelector('[data-tasks-quick-project]').click()");
        await evaluate("document.querySelector('#tasks-quick-projects [data-value=\"\"]').click()");
        if (!await evaluate("document.querySelector('[data-tasks-quick-project]').ariaLabel.includes('Sem projeto')")) {
            throw Error('A escolha manual de nenhum projeto não prevaleceu.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-project]').click()");
        await evaluate("document.querySelector('[data-clear-selection=project]').click()");
        if (!await evaluate("document.querySelector('[data-tasks-quick-project]').ariaLabel.includes('Revisão P4')")) {
            throw Error('Limpar o projeto não restaurou a definição do prompt.');
        }
        await typePrompt('Revisar /');
        await waitFor(`document.querySelector('${menu}')?.textContent.includes('/Financeiro')`, 'O menu de pastas não abriu com /.');
        await typePrompt('Revisar +');
        await waitFor(`document.querySelector('${menu}')?.textContent.includes('Você')
            && document.querySelector('${menu} img')?.getAttribute('src') === '?asset=logo'`,
            'O menu de responsáveis não mostrou Você e o avatar de Conversas.');
        await evaluate(`[...document.querySelectorAll('${menu} [role=option]')]
            .find(option => option.textContent === 'Shikigami Teste').click()`);
        if (!await evaluate("document.querySelector('[data-tasks-quick-owner]').ariaLabel.includes('Shikigami Teste')")) {
            throw Error('O responsável selecionado não atualizou o botão.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-owner]').click()");
        await evaluate("document.querySelector('#tasks-quick-owners [data-value=user]').click()");
        if (!await evaluate("document.querySelector('[data-tasks-quick-owner]').ariaLabel.includes('Você')")) {
            throw Error('A escolha manual do responsável não prevaleceu.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-owner]').click()");
        await evaluate("document.querySelector('[data-tasks-clear-owner]').click()");
        if (!await evaluate("document.querySelector('[data-tasks-quick-owner]').ariaLabel.includes('Shikigami Teste')")) {
            throw Error('Limpar o responsável não restaurou a definição do prompt.');
        }
        await typePrompt('Revisar #Inexistente');
        await evaluate("document.querySelector('[data-tasks-quick]').requestSubmit()");
        await waitFor("document.querySelector('[data-tasks-quick-feedback]').textContent.includes('Projeto «Inexistente»')",
            'O erro do projeto inválido não apareceu.');
        if (await evaluate("document.querySelector('[data-tasks-dialog=edit]').open")) throw Error('A revisão aceitou um projeto inválido.');
        await typePrompt('Revisar amanhã');
        await waitFor("document.querySelector('[data-tasks-quick-owner]').ariaLabel.includes('Você')", 'O responsável não voltou para Você.');
        const dateTool = "document.querySelector('[data-tasks-quick-date]')";
        await waitFor(`${dateTool}.dataset.date`, 'A data do prompt não foi reconhecida.');
        const promptDate = await evaluate(`${dateTool}.dataset.date`);
        await evaluate("document.querySelector('[data-tasks-quick-date]').click()");
        await waitFor("document.querySelector('#tasks-quick-schedule:popover-open [data-tasks-calendar-days] button')",
            'O calendário no seletor de data não abriu.');
        const shortcuts = await evaluate("[...document.querySelectorAll('[data-date-shortcut]')].filter(button => button.querySelector('svg') && !button.textContent.trim()).map(button => button.ariaLabel)");
        if (shortcuts.join('|') !== 'Hoje|Amanhã|Próxima semana|+7 dias') throw Error('Faltam atalhos de data.');
        const exactDay = await evaluate("document.querySelector('[data-tasks-calendar-days] [data-date]').dataset.date");
        await evaluate("document.querySelector('[data-tasks-calendar-days] [data-date]').click()");
        await waitFor(`document.querySelector('[data-tasks-quick-date]').dataset.date === '${exactDay}'`,
            'Escolher um dia no calendário não atualizou a data.');
        await evaluate("document.querySelector('[data-tasks-quick-date]').click()");
        await evaluate("document.querySelector('[data-date-shortcut=seven-days]').click()");
        const sevenDays = await evaluate(`(async () => {
            const today = new Date((await (await fetch('/api/tasks')).json()).today);
            today.setUTCDate(today.getUTCDate() + 7);
            return today.toISOString().slice(0, 10);
        })()`);
        await waitFor(`document.querySelector('[data-tasks-quick-date]').dataset.date === '${sevenDays}'`,
            'O atalho +7 dias não atualizou a data.');
        await evaluate(`document.querySelector('[data-tasks-quick-date]').click();
            const input = document.querySelector('[name=date_text]');
            input.value = 'ev wed, fri';
            input.dispatchEvent(new Event('input', { bubbles: true }));`);
        await waitFor("document.querySelector('[data-tasks-quick-summary]').textContent.includes('quarta-feira e sexta-feira')",
            'O seletor não interpretou a recorrência digitada.');
        await evaluate("document.querySelector('[data-tasks-quick-clear-date]').click()");
        await waitFor(`${dateTool}.dataset.date === '${promptDate}'`, 'Limpar a data não restaurou a definição do prompt.');
        const priority = "document.querySelector('[data-tasks-quick-priority]')";
        const marks = "[...document.querySelectorAll('[data-tasks-quick-highlight] mark')].map(mark => mark.textContent)";
        for (const [value, expected] of [['P1 Revisar', 1], ['Revisar p2 hoje', 2], ['Revisar P3', 3], ['Revisar P4', 4]]) {
            await typePrompt(value);
            if (Number(await evaluate(`${priority}.dataset.priority`)) !== expected || (await evaluate(marks)).length !== 1) {
                throw Error('Uma prioridade isolada não atualizou a bandeira e o destaque.');
            }
        }
        await typePrompt('Revisar P10 P11 P4x XP1 P2,');
        if (await evaluate(`${priority}.dataset.priority`) !== '0' || (await evaluate(marks)).length) {
            throw Error('Uma prioridade embutida em outra palavra foi reconhecida incorretamente.');
        }
        if (!await evaluate(`${priority}.querySelector('svg') && !${priority}.textContent.trim()`)) {
            throw Error('O botão fechado deve mostrar somente a bandeira.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-priority]').click()");
        await waitFor("document.querySelector('#tasks-quick-priorities').matches(':popover-open')", 'O menu de prioridade não abriu.');
        if (!await evaluate("Array.from(document.querySelectorAll('#tasks-quick-priorities button')).every(button => button.querySelector('svg') && button.textContent.trim())")) {
            throw Error('O menu de prioridade deve mostrar bandeira e texto em cada opção.');
        }
        await evaluate("document.querySelector('#tasks-quick-priorities [data-priority=\"2\"]').click()");
        await evaluate("document.querySelector('[data-tasks-quick-folder]').click()");
        await waitFor("document.querySelector('#tasks-quick-folders').matches(':popover-open')", 'O menu de pastas não abriu.');
        await evaluate(`Array.from(document.querySelectorAll('#tasks-quick-folders button'))
            .find((button) => button.textContent.includes('Financeiro')).click()`);
        await typePrompt('Conferir P1 extrato /Financeiro/sub\\ pasta #"Revisão P4" ev wed, sex at 8am');
        if (await evaluate(`${priority}.dataset.priority`) !== '2'
            || (await evaluate(marks)).join('|') !== '#"Revisão P4"') {
            throw Error('As seleções manuais devem prevalecer e retirar o destaque dos comandos correspondentes.');
        }
        await evaluate("document.querySelector('[data-tasks-quick-priority]').click()");
        await evaluate("document.querySelector('[data-tasks-clear-priority]').click()");
        await evaluate("document.querySelector('[data-tasks-quick-folder]').click()");
        await evaluate("document.querySelector('[data-clear-selection=folder]').click()");
        if (await evaluate(`${priority}.dataset.priority`) !== '1'
            || (await evaluate(marks)).join('|') !== 'P1|/Financeiro/sub\\ pasta|#"Revisão P4"'
            || !await evaluate("document.querySelector('[data-tasks-quick-project]').ariaLabel.includes('Revisão P4')")) {
            throw Error('A prioridade do texto ou o projeto não apareceu na barra de ferramentas.');
        }
        await waitFor(`(() => {
            const summary = document.querySelector('[data-tasks-quick-summary]').textContent;
            return summary.includes('será criada') && summary.includes('quarta-feira e sexta-feira')
                && summary.includes('Primeira ocorrência:') && summary.includes('08:00')
                && document.querySelector('[data-tasks-quick-date]').ariaLabel.includes('08:00');
        })()`, 'A prévia ao digitar não exibiu a pasta e a recorrência.');
        await evaluate("document.querySelector('[data-tasks-quick]').requestSubmit()");
        await waitFor("document.querySelector('[data-tasks-dialog=edit]').open", 'A prévia bilíngue não abriu.');
        if (!await evaluate(`(() => {
            const fields = document.querySelector('[data-tasks-editor]').elements;
            return fields.priority.value === '1' && fields.folder.selectedOptions[0].textContent.startsWith('Criar /Financeiro/')
                && fields.project.selectedOptions[0].textContent === 'Revisão P4'
                && fields.time.value === '08:00' && fields.recurrence.value === 'custom';
        })()`)) throw Error('As escolhas da barra ou a recorrência se perderam na prévia.');
        await evaluate("document.querySelector('[data-tasks-dialog=edit] [data-tasks-cancel]').click()");
        await waitFor("document.querySelector('[data-tasks-dialog=quick]').open", 'Cancelar a revisão não trouxe o rascunho de volta.');
        if (!await evaluate("document.querySelector('#tasks-quick-text').value.includes('Conferir P1 extrato')")) {
            throw Error('Cancelar a revisão limpou o rascunho.');
        }
        await evaluate("document.querySelector('[data-tasks-quick]').requestSubmit()");
        await waitFor("document.querySelector('[data-tasks-dialog=edit]').open", 'A revisão não reabriu.');
        await evaluate("document.querySelector('[data-tasks-editor]').requestSubmit()");
        await waitFor("!document.querySelector('[data-tasks-dialog=edit]').open", 'A regra personalizada não foi salva.');
        if (!await evaluate("document.documentElement.scrollWidth <= innerWidth")) throw Error('Tarefas transbordou no celular.');
        await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
        await evaluate('window.scrollTo(0, 0)');
        if (Math.abs(await evaluate(headerGap)) > 1) throw Error('Há espaço acima da barra de Tarefas no desktop.');
        if (!await evaluate(fullWidth)) throw Error('Há margens laterais na barra de Tarefas no desktop.');
    """)
    [child] = [item for item in request(browser, url, "/api/tasks")[1]["folders"] if item["parent"] == folder["id"]]
    assert child["name"] == "sub pasta"
    status, saved = request(browser, url, "/api/tasks?view=folder&folder=" + child["id"])
    assert status == 200
    [item] = saved["items"]
    assert item["title"] == "Conferir extrato" and item["priority"] == 1
    assert item["project"] == project["id"]
    assert item["recurrence"]["selectors"] == [{"kind": "weekday", "value": 2}, {"kind": "weekday", "value": 4}]
