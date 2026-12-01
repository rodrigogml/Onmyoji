"""Valida opções de ciclo de vida e a prévia de conversas no navegador."""

from contextlib import closing
import json
from pathlib import Path
import shutil
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


BROWSER_ACTIONS = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const row = name => `Array.from(document.querySelectorAll('[data-chat-thread]')).find(e => e.getClientRects().length && e.querySelector('[data-chat-thread-title]').textContent === ${JSON.stringify(name)})`;
    const pick = async name => {
        await waitFor(row(name), 'A conversa não apareceu no catálogo selecionado.');
        await evaluate(`${row(name)}.click()`);
        await waitFor(`document.querySelector('[data-chat-title]').textContent === ${JSON.stringify(name)} && document.querySelector('[data-chat]').dataset.chatPanel === 'messages'`, 'A conversa não abriu.');
    };
    const action = async type => {
        await click('[data-chat-conversation-menu]');
        if (!await evaluate(`document.querySelector('[data-chat-${type}]').getClientRects().length`)) throw Error('A ação deve estar visível no menu.');
        await click(`[data-chat-${type}]`);
        await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open", 'A ação deve pedir confirmação.');
    };
    const checkTitle = async () => {
        await click('[data-chat-conversation-menu]');
        await click('[data-chat-rename]');
        for (const invalid of ['', '   ']) {
            await evaluate(`window.field = document.querySelector('[data-chat-rename-input]'); field.value = ${JSON.stringify(invalid)};`);
            await click('[data-chat-rename-save]');
            await waitFor("field.getAttribute('aria-invalid') === 'true' && document.activeElement === field && document.querySelector('[data-chat-rename-dialog] [data-portal-notification=error]')", 'A validação do título deve notificar no diálogo e focar o campo.');
            await evaluate("field.value = 'Título válido'; field.dispatchEvent(new Event('input', {bubbles: true}));");
            await waitFor("!field.hasAttribute('aria-invalid') && !document.querySelector('[data-chat-rename-dialog] [data-portal-notification]')", 'Corrigir o título deve limpar o erro.');
        }
        await click('[data-chat-rename-cancel]');
    };
    const confirm = () => click('[data-chat-lifecycle-confirm]');
    const closed = "!document.querySelector('[data-chat-lifecycle-dialog]').open";
    const typeDraft = value => evaluate(`(() => {
        const draft = document.querySelector('[data-chat-input]');
        draft.value = ${JSON.stringify(value)};
        draft.dispatchEvent(new Event('input', {bubbles:true}));
    })()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
"""

LIVE_CHECK = BROWSER_ACTIONS + r"""
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Primeira' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'O chat ativo não abriu.');
    if (!await evaluate("!document.querySelector('.chat-thread-subtitle') && document.documentElement.scrollWidth <= innerWidth")) throw Error('O título manteve subtítulo ou o chat móvel excedeu a largura.');
    await checkTitle();
    await typeDraft('Rascunho preservado');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-activity-toggle]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=info] p')?.textContent.includes('Comentários do agente visíveis')", 'Os comentários não mostraram confirmação no topo.');
    if (!await evaluate("!document.querySelector('[data-chat-composer] [data-portal-notification], [data-chat-live-feedback]')")) throw Error('A informação ficou no compositor.');
    await click('#portal-notifications [data-portal-notification=info] p');
    await waitFor("!document.querySelector('#portal-notifications [data-portal-notification=info]')", 'Tocar na informação do topo deve descartá-la.');

    await action('archive');
    if (!await evaluate("document.activeElement.matches('[data-chat-lifecycle-cancel]')")) throw Error('O foco inicial da confirmação deve ficar em Cancelar.');
    await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await waitFor(closed + " && document.querySelector('[data-chat-title]').textContent === 'Primeira'", 'Cancelar alterou a conversa.');
    await action('archive');
    await evaluate(`(async () => {
        const dialog = document.querySelector('[data-chat-lifecycle-dialog]');
        const closedEvent = new Promise(resolve => dialog.addEventListener('close', resolve, {once:true}));
        document.querySelector('[data-chat-lifecycle-cancel]').click();
        document.querySelector('[data-chat-conversation-menu]').click();
        document.querySelector('[data-chat-archive]').click();
        await closedEvent;
    })()`);
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open", 'A confirmação não reabriu.');
    await confirm();
    await waitFor(closed + " && document.querySelector('[data-chat]').dataset.chatPanel === 'threads' && !(" + row('Primeira') + ')', 'A conversa arquivada ficou no catálogo ativo.');
    await click('[data-chat-show-archived]');
    await pick('Primeira');
    if (!await evaluate("document.querySelector('[data-chat-composer]').hidden && !document.querySelector('[data-chat-restore-archived]').hidden && document.querySelector('[data-chat-live-history]').textContent.includes('Resposta preservada')")) throw Error('A conversa arquivada precisa manter histórico legível e compositor recolhido.');
    await action('restore');
    await confirm();
    await waitFor(closed + ' && !(' + row('Primeira') + ')', 'A conversa restaurada ficou no histórico arquivado.');
    await click('[data-chat-show-active]');
    await pick('Primeira');
    await waitFor("document.querySelector('[data-chat-send]').disabled && document.querySelector('[data-chat-input]').placeholder.includes('Sincronizando')", 'A sincronização deve impedir o envio enquanto estiver pendente.');
    await waitFor("document.querySelector('[data-chat-input]').value === 'Rascunho preservado' && !document.querySelector('[data-chat-send]').disabled", 'A restauração não liberou o envio ou perdeu o rascunho.');

    await evaluate(`window.removedId = document.querySelector('[data-chat-thread][aria-current=true]').dataset.chatThread;
        sessionStorage.setItem('onmyoji.chat.pending.' + removedId, 'fixture');
        sessionStorage.setItem('onmyoji.chat.anchor.' + removedId, 'fixture');`);
    await action('delete');
    if (!await evaluate("document.querySelector('[data-chat-lifecycle-effect]').textContent.includes('definitivamente')")) throw Error('A confirmação de exclusão não informa o efeito.');
    const edited = await evaluate(`(async () => {
        const path = '/api/conversations/' + removedId;
        const { conversation } = await fetch(path + '/messages').then(response => response.json());
        const updated = await fetch(path, {method:'PATCH', headers:{'Content-Type':'application/json', 'X-CSRF-Token':document.querySelector('[data-chat]').dataset.chatCsrf},
            body: JSON.stringify({revision:conversation.revision, title:'Primeira revisada'})});
        return updated.ok;
    })()`);
    if (!edited) throw Error('A outra sessão não conseguiu alterar a revisão.');
    await confirm();
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && document.querySelector('[data-chat-lifecycle-effect]').textContent.includes('Primeira revisada') && document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p')?.textContent.includes('alterada')", 'A revisão concorrente deve pedir nova confirmação.');
    await confirm();
    await waitFor(closed + ' && !(' + row('Primeira revisada') + ')', 'A excluída voltou ao catálogo.');
    if (!await evaluate("sessionStorage.getItem('onmyoji.chat.pending.' + removedId) === null && sessionStorage.getItem('onmyoji.chat.anchor.' + removedId) === null")) throw Error('A exclusão manteve rascunho pendente ou posição de leitura.');

    await pick('Em fila');
    await action('delete');
    await confirm();
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p')?.textContent.includes('andamento')", 'A exclusão de conversa ocupada deve manter o diálogo e explicar o bloqueio.');
    await click('[data-chat-lifecycle-dialog] [data-portal-notification=warning] p');
    await waitFor("document.querySelector('[data-chat-lifecycle-dialog]').open && !document.querySelector('[data-chat-lifecycle-dialog] [data-portal-notification]')", 'Descartar o aviso deve preservar a confirmação.');
    await click('[data-chat-lifecycle-cancel]');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Em fila' && !(" + row('Primeira revisada') + ')', 'A recarga restabeleceu a conversa excluída ou perdeu a seleção.');
"""

DEMO_CHECK = BROWSER_ACTIONS + r"""
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Prévia do portal' && !document.querySelector('[data-chat-conversation-menu]').disabled", 'A prévia não abriu.');
    if (!await evaluate(`document.querySelectorAll('[aria-controls="chat-details"]').length === 1
        && document.querySelector('[data-chat-menu] [data-chat-menu-action="files"]') !== null`)) {
        throw Error('Os arquivos da prévia devem ter uma única entrada no menu.');
    }
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-menu-action="files"]');
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'files'", 'O menu não abriu os arquivos da prévia.');
    await click('[data-chat-close-files]');
    await waitFor("document.querySelector('[data-chat]').dataset.chatPanel === 'messages' && document.activeElement.matches('[data-chat-conversation-menu]')", 'Fechar os arquivos da prévia não devolveu o foco ao botão de menu.');
    await checkTitle();
    await typeDraft('Rascunho local');
    await action('archive');
    await confirm();
    await waitFor(closed + ' && !(' + row('Prévia do portal') + ')', 'A prévia arquivada ficou no catálogo ativo.');
    await click('[data-chat-show-archived]');
    await pick('Prévia do portal');
    if (!await evaluate("document.querySelector('[data-chat-composer]').hidden")) throw Error('A prévia arquivada aceitou edição.');
    await action('restore');
    await confirm();
    await waitFor(closed + ' && !(' + row('Prévia do portal') + ')', 'A prévia restaurada ficou no catálogo arquivado.');
    await click('[data-chat-show-active]');
    await pick('Prévia do portal');
    if (!await evaluate("document.querySelector('[data-chat-input]').value === 'Rascunho local'")) throw Error('A prévia perdeu o rascunho.');
    await action('delete');
    await confirm();
    await waitFor(closed + ' && !(' + row('Prévia do portal') + ')', 'A conversa excluída continuou na prévia.');
    await click('[data-chat-show-archived]');
    if (await evaluate(row('Prévia do portal'))) throw Error('A conversa excluída voltou no arquivo da prévia.');
"""


@pytest.mark.parametrize("live", [True, False], ids=["real", "previa"])
def test_conversation_lifecycle_on_mobile(tmp_path, monkeypatch, live):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    if not live:
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, DEMO_CHECK)
        return

    gateway = gateway_for(tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    let_restore_finish = Event()
    codex_folder = "sessions"

    def codex_request(method, params, **_kwargs):
        nonlocal codex_folder
        thread_id = params["threadId"]
        assert thread_id == "thread-fixture"
        if method == "thread/read":
            return {"thread": {
                "id": thread_id,
                "path": str(tmp_path / codex_folder / "rollout-fixture.jsonl"),
                "status": {"type": "idle"},
            }}
        if method == "thread/unarchive":
            assert codex_folder == "archived_sessions"
            assert let_restore_finish.wait(12), "O navegador não consultou a restauração pendente."
            codex_folder = "sessions"
            return {"thread": {"id": thread_id}}
        if method == "thread/archive":
            assert codex_folder == "sessions"
            codex_folder = "archived_sessions"
            return {}
        assert method == "thread/delete" and codex_folder == "sessions"
        return {}

    monkeypatch.setattr(gateway, "_app_client", lambda: SimpleNamespace(request=codex_request))
    store = gateway.store
    with closing(gateway.database):
        busy = store.web_create(owner, "Em fila")
        store.web_submit(owner, busy["id"], uuid4().hex, "Aguardando execução")
        initial = store.web_create(owner, "Primeira")
        store.web_update_preferences(owner, initial["id"], revision=initial["revision"], pinned=True)
        store.web_submit(owner, initial["id"], uuid4().hex, "Mensagem preservada")
        conversation = "web:" + initial["id"]
        inbox = store.next_input(conversation, 0)["id"]
        execution = store.reserve(conversation, 0, inbox, 30)
        store.bind(execution, "fixture", "thread-fixture", "turn-fixture")
        operation = store.operation(inbox, execution, "turn/start", None)
        store.operation_result(operation, "accepted")
        store.save_terminal_output(execution, "completed", "Resposta preservada", "item-fixture", "text", False)
        with gateway.database:
            gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", ("thread-fixture", conversation))
        web_history = store.web_history

        def history(*args, **kwargs):
            result = web_history(*args, **kwargs)
            record = result["conversation"]
            if record["id"] == initial["id"] and record.get("sync_pending") and not record.get("archived"):
                let_restore_finish.set()
            return result

        monkeypatch.setattr(store, "web_history", history)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            try:
                sign_in(browser, url, server=process)
                run_browser_check(tmp_path, url, cookies, LIVE_CHECK)
                assert let_restore_finish.is_set()
            finally:
                let_restore_finish.set()
