"""Exercita os comandos no compositor autenticado em uma tela estreita."""
from contextlib import closing
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


COMMAND_CHECK = r"""
    const node = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const click = selector => evaluate(node(selector) + '.click()');
    const input = '[data-chat-input]';
    const goal = node('[data-chat-goal-panel]');
    const goalText = node('[data-chat-goal-objective]');
    const goalStatus = node('[data-chat-goal-status]');
    const confirm = node('[data-chat-goal-confirm-submit]');
    const enter = '[data-chat-send]';
    const setText = (selector, text, caret = text.length) => evaluate(`(() => {
        const field = ${node(selector)};
        field.focus();
        field.value = ${JSON.stringify(text)};
        field.setSelectionRange(${caret}, ${caret});
        field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 620, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${node(input)} && !${node(input)}.disabled`, 'O compositor não abriu a conversa.');

    await setText(input, 'Confira $revi hoje', 'Confira $revi'.length);
    await waitFor(`${node('[data-chat-skill-option]')}?.textContent.includes('revisao')`, 'As skills do Codex não apareceram ao digitar $.');
    await click('[data-chat-skill-option]');
    await waitFor(`${node(input)}.value === 'Confira $revisao hoje' && document.activeElement === ${node(input)}`,
        'A seleção deve completar a menção no cursor e preservar o restante do rascunho.');
    await click(enter);
    await waitFor("document.querySelector('.chat-message-user')?.textContent.includes('Confira $revisao hoje')", 'O envio da skill não chegou ao histórico.');

    await setText(input, 'Rascunho preservado');
    await click('[data-chat-goal-open]');
    await waitFor(`!${goal}.hidden && !${node('[data-chat-goal-form]')}.hidden`, 'O botão Meta não abriu o editor.');
    if (!await evaluate(`${goal}.getBoundingClientRect().width <= innerWidth && document.documentElement.scrollWidth <= innerWidth`)) {
        throw Error('O popover ultrapassou a largura do celular.');
    }
    await click('[data-chat-goal-close]');
    if (!await evaluate(`${node(input)}.value === 'Rascunho preservado'`)) throw Error('O editor alterou o rascunho do chat.');

    await setText(input, '/goal Validar juros e vencimento');
    await click(enter);
    await waitFor(`${confirm}.getClientRects().length && !${confirm}.disabled`, 'O comando de meta não ofereceu a confirmação.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`${goalStatus}.textContent === 'Ativa' && ${goalText}.textContent === 'Validar juros e vencimento' && !${node(input)}.value`,
        'A meta não foi confirmada no mesmo popover.');
    await click('[data-chat-goal-action=pause]');
    await waitFor(`${goalStatus}.textContent === 'Pausada' && ${node('[data-chat-goal-action=resume]')}.getClientRects().length`,
        'Pausar deve apresentar o controle Retomar.');
    await click('[data-chat-goal-action=resume]');
    await waitFor(`${goalStatus}.textContent === 'Ativa'`, 'A meta não retomou.');
    await click('[data-chat-goal-action=edit]');
    await waitFor(`${node('[data-chat-goal-input]')}.value === 'Validar juros e vencimento'`, 'O editor não trouxe o objetivo atual.');
    await setText('[data-chat-goal-input]', 'Validar juros e testar o atraso');
    await click('[data-chat-goal-save]');
    await waitFor(`${confirm}.getClientRects().length && !${confirm}.disabled`, 'Editar deve permitir revisar o objetivo antes de enviá-lo.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`${goalText}.textContent === 'Validar juros e testar o atraso'`, 'A edição não atualizou o objetivo.');
    await click('[data-chat-goal-action=clear]');
    await waitFor(`${confirm}.getClientRects().length && ${goalText}.textContent === 'Validar juros e testar o atraso'`, 'Remover deve pedir confirmação.');
    await click('[data-chat-goal-confirm-submit]');
    await waitFor(`!${node('[data-chat-goal-form]')}.hidden && !${goalText}.textContent`, 'O editor não refletiu a remoção.');
    if (!await evaluate("document.querySelectorAll('.chat-message-user').length === 1")) throw Error('Um comando de meta foi enviado como mensagem comum.');
"""


def test_skill_picker_and_goal_popover_on_mobile(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    workspace = gateway.settings.project
    skill = workspace / ".agents" / "skills" / "revisao" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: revisao\ndescription: Revisão de regras\n---\nConfira os testes.\n", encoding="utf-8")
    state = {"goal": None, "revision": 0}
    actions = []

    def rpc(method, params, **_kwargs):
        if method == "experimentalFeature/list":
            return {"data": [{"name": "goals", "enabled": True}]}
        if method == "skills/list":
            assert params["cwds"] == [str(workspace)]
            return {"data": [{"cwd": str(workspace), "errors": [], "skills": [
                {"name": "revisao", "description": "Revisão de regras", "enabled": True, "scope": "repo", "path": str(skill)},
            ]}]}
        assert method == "thread/goal/get" and params == {"threadId": "goal-test-thread"}
        return {"goal": state["goal"]}

    def admit(_owner, _conversation, action, objective, _expected, confirm, **_kwargs):
        actions.append(action)
        state["revision"] += 1
        if action == "clear":
            assert confirm
            state["goal"] = None
        else:
            status = "paused" if action == "pause" else "active"
            state["goal"] = {"threadId": "goal-test-thread", "objective": objective or state["goal"]["objective"],
                             "status": status, "updatedAt": state["revision"]}
        return {"pending": False, "goal": state["goal"]}

    client = SimpleNamespace(request=rpc, process_epoch="commands-fixture", running=lambda: True)
    monkeypatch.setattr(gateway, "_app_client", lambda: client)
    monkeypatch.setattr(gateway, "app_server", client)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    monkeypatch.setattr(gateway, "web_goal_admit", admit)
    browser, cookies = new_browser()
    with closing(gateway.database):
        conversation = gateway.store.web_create(owner, "Revisão de juros")["id"]
        with gateway.store.lock, gateway.database:
            gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?",
                                     ("goal-test-thread", "web:" + conversation))
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, COMMAND_CHECK)
        message, = gateway.store.web_history(owner, conversation)["messages"]
        assert message["text"] == "Confira $revisao hoje" and len(message["skill_ids"]) == 1
        assert actions == ["start", "pause", "resume", "edit", "clear"]
