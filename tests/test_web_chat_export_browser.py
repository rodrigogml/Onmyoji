"""Exporta o histórico completo pelo painel, incluindo atividade pública paginada."""
from contextlib import closing
import json
from pathlib import Path
import shutil
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


CHECK = r"""
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Revisão completa' && !document.querySelector('[data-chat-conversation-menu]').disabled",
        'A conversa de teste não abriu.');
    if (await evaluate("document.querySelector('[data-chat-thread-menu] [data-chat-export]')")) throw Error('A ação apareceu no menu da linha.');
    await evaluate(`(() => {
        const createUrl = URL.createObjectURL.bind(URL);
        URL.createObjectURL = blob => {
            window.exportText = blob.text();
            return createUrl(blob);
        };
        document.addEventListener('click', event => {
            const download = event.target.closest('a[download][href^="blob:"]');
            if (!download) return;
            event.preventDefault();
            window.exportName = download.download;
        });
        window.agentName = document.querySelector('[data-chat]').dataset.chatAgent;
        document.querySelector('[data-chat-conversation-menu]').click();
        document.querySelector('[data-chat-export]').click();
    })()`);
    await waitFor(`window.exportName === 'Conversa - Revisão completa.md'
        || document.querySelector('#portal-notifications [data-portal-notification=error]')?.textContent.includes('exportar')`,
        'O painel não disponibilizou o Markdown.');
    if (await evaluate('window.exportName') !== 'Conversa - Revisão completa.md') throw Error('O painel informou uma falha ao exportar.');
    const markdown = await evaluate('window.exportText');
    const agentName = await evaluate('window.agentName');
    const publicEntries = ['Pergunta 00', 'Comentário exportado 00', 'Comentário exportado 34',
        'Resumo público da execução', 'Log de execução público', 'Revisar o arquivo', 'arquivo.py', 'Resposta 00',
        'Pergunta 05', 'Preferências de execução', 'novo / high', 'Pergunta 11', 'Limite de uso do Codex atingido'];
    const positions = publicEntries.map(text => markdown.indexOf(text));
    for (const prefix of ['## Você → Revisora · ', '## Revisora · ']) {
        const entries = markdown.split('\n').filter(line => line.startsWith(prefix));
        if (entries.length !== 2 || !entries[0].startsWith(prefix + 'audit · ')
                || /audit|null|undefined/.test(entries[1])) {
            throw Error('O Markdown deve identificar a especialista e apenas o trabalho escolhido.');
        }
    }
    if (!markdown.startsWith('# Revisão completa\n') || !markdown.includes('## Você · ') || !markdown.includes(`## ${agentName} · `)
        || !positions.every((index, order) => index >= 0 && (!order || index > positions[order - 1]))
        || (markdown.match(/Comentário exportado \d{2}/g) ?? []).length !== 35
        || (markdown.match(/Pergunta \d{2}/g) ?? []).length !== 12
        || markdown.includes('Conteúdo interno') || markdown.includes('Diff interno para abertura sob demanda')) {
        throw Error('A exportação perdeu a ordem, páginas ou conteúdo público do histórico.');
    }
"""


def test_chat_exports_all_pages_and_stored_public_activity(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    store = gateway.store
    browser, cookies = new_browser()
    guest, _ = new_browser()

    def resolve(model, effort):
        return model or "fixture", effort or "medium"

    def resolve_specialist(person, work):
        return {"specialist_id": person, "work_id": work, "name": "Revisora", "version": 1, "revision": "a" * 64}

    with closing(gateway.database):
        other_owner = "f" * 64
        foreign = store.web_create(other_owner, "Outra conta")["id"]
        conversation = store.web_create(owner, "Revisão completa", show_activity=True,
                                        reasoning_summary="concise", show_execution=True)
        identifier = conversation["id"]
        address = "web:" + identifier
        for number in range(12):
            if number == 6:
                conversation = store.web_update_preferences(owner, identifier, revision=conversation["revision"],
                                                            model="novo", reasoning_effort="high", resolve_options=resolve,
                                                            show_activity=False, reasoning_summary="none", show_execution=False)
            message = store.web_submit(owner, identifier, uuid4().hex, f"Pergunta {number:02}", resolve_options=resolve,
                                       specialist_id="review" if number in (1, 2) else None,
                                       work_id="audit" if number == 1 else None, resolve_specialist=resolve_specialist)
            inbox = store.next_input(address, 0)["id"]
            execution = store.reserve(address, 0, inbox, 30)
            store.bind(execution, "epoch", "thread", f"turn-{number}")
            store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
            if number == 0:
                first_message = message["id"]
                for comment in range(35):
                    assert store.web_record_activity(execution, f"comment-{comment}", kind="commentary",
                                                     text=f"Comentário exportado {comment:02}")
                assert store.web_record_activity(execution, "summary", kind="reasoning_summary", text="Resumo público da execução")
                assert store.web_record_activity(execution, "execution", kind="execution", text="Log de execução público")
                assert not store.web_record_activity(execution, "internal", kind="reasoning", text="Conteúdo interno")
                assert store.web.record_turn_plan(inbox, execution, {"steps": [{"step": "Revisar o arquivo", "status": "completed"}]})
                assert store.web.record_turn_files(inbox, execution, [
                    {"path": "arquivo.py", "kind": "modified", "added": 1, "removed": 0, "truncated": False,
                     "diff": "@@ -0,0 +1 @@\n+Diff interno para abertura sob demanda\n"},
                ])
            if number == 11:
                store.save_terminal_output(execution, "failed", None, "", "text", False, web_failure_code="usage_limit_exceeded")
            else:
                store.save_terminal_output(execution, "completed", f"Resposta {number:02}", f"item-{number}", "text", False)

        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            path = f"/api/conversations/{identifier}/messages"
            assert request(guest, url, path + "?export=1")[0] == 401
            assert request(browser, url, f"/api/conversations/{foreign}/messages?export=1")[0] == 404
            assert "activity" not in request(browser, url, f"{path}/{first_message}")[1]["message"]
            run_browser_check(tmp_path, url, cookies, CHECK)
