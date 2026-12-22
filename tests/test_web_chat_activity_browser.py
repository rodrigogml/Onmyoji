"""Verifica o log do trabalho e os detalhes do turno no histórico responsivo."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import shutil
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations import repository
from onmyoji_daemon.web_conversations.attachments import WebAttachmentFiles
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


ACTIVITY_CHECK = r"""
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride',
        {width, height, deviceScaleFactor: 1, mobile: false});
    const motion = value => command('Emulation.setEmulatedMedia',
        {features: [{name: 'prefers-reduced-motion', value}]});
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const choose = (selector, value) => evaluate(`(() => {
        const select = document.querySelector(${JSON.stringify(selector)});
        select.value = ${JSON.stringify(value)};
        select.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
    const entries = 'document.querySelectorAll("[data-chat-comment]")';
    const active = 'document.querySelector("[data-chat-context-active]")';
    const animated = `${active}?.getAnimations().some(animation => animation.animationName === 'chat-context-active')`;
    const measure = () => evaluate(`(() => {
        const attachment = document.querySelector('.chat-message-user [data-chat-message-files] a').getBoundingClientRect();
        return [attachment.width, attachment.height];
    })()`);
    const fits = () => evaluate(`(() => {
        const turn = document.querySelector('.chat-turn');
        const user = turn.querySelector('.chat-message-user');
        const notes = turn.querySelector('.chat-activity-turn');
        const history = document.querySelector('[data-chat-live-history]');
        const timeline = document.querySelector('[data-chat-timeline]');
        return user.nextElementSibling === notes && !user.contains(notes)
            && Math.abs(history.getBoundingClientRect().left - notes.getBoundingClientRect().left) < 1
            && user.getBoundingClientRect().right >= notes.getBoundingClientRect().right - 1
            && timeline.scrollWidth <= timeline.clientWidth && document.documentElement.scrollWidth <= innerWidth;
    })()`);
    await resize(1440, 900);
    await motion('no-preference');
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`${entries}.length === 2 && document.querySelector('[data-chat-message-files] a')`,
        'Os dois registros mais recentes não abriram com os anexos.');
    if (!await evaluate("document.querySelector('.chat-activity-turn summary').textContent.trim() === 'Log do Trabalho'")) {
        throw Error('A seção recolhível deve se chamar Log do Trabalho.');
    }
    await waitFor(`document.querySelector('.chat-activity')?.open && (${animated})
        && ${active}?.textContent === 'Executando…' && Number(getComputedStyle(${active}).fontWeight) >= 700`,
        'O turno ativo deve mostrar Executando… em negrito com brilho animado.');
    await motion('reduce');
    await waitFor(`${active} && !(${animated}) && matchMedia('(prefers-reduced-motion: reduce)').matches`,
        'O indicador de execução deve continuar presente e respeitar o movimento reduzido.');
    await motion('no-preference');
    const desktop = await measure();
    if (!await fits()) throw Error('Os comentários devem ficar no lado do assistente.');
    await resize(320, 568);
    await waitFor('innerWidth === 320', 'A página não entrou no modo estreito.');
    const mobile = await measure();
    if (!await fits()) throw Error('Os comentários não couberam na largura móvel.');
    await click('.chat-mcp-call');
    if (!await evaluate(`(() => {
        const dialog = document.querySelector('[data-chat-mcp-dialog]');
        return dialog.open && dialog.getBoundingClientRect().width <= innerWidth
            && dialog.querySelector('h2').textContent === 'find_invoice'
            && dialog.textContent.includes('mcp-example') && dialog.textContent.includes('24 ms')
            && dialog.querySelector('[aria-label="Parâmetros"]').textContent.includes('"page": 1')
            && dialog.querySelector('[aria-label="Retorno"]').textContent === '<b>Resultado</b>'
            && !dialog.querySelector('b');
    })()`)) throw Error('Os detalhes da chamada MCP devem caber no celular e renderizar o retorno como texto.');
    await click('[data-chat-mcp-dialog] button[type="submit"]');
    await waitFor("!document.querySelector('[data-chat-mcp-dialog]').open", 'O modal de chamada MCP deve fechar.');
    await evaluate(`window.previousEntry = ${entries}[0]`);
    await click('[data-chat-activity-more]');
    await waitFor(`${entries}[0]?.textContent.includes('Primeiro comentário')`, 'Os comentários anteriores não foram anexados ao início.');
    await evaluate(`(() => {
        const timeline = document.querySelector('[data-chat-timeline]');
        timeline.scrollTop = timeline.scrollHeight;
        window.dispatchEvent(new Event('online'));
    })()`);
    await waitFor(`${entries}.length === 5 && document.querySelector('[data-chat-live-history] > .chat-message-assistant')?.textContent.includes('Resposta final')`,
        'A conclusão perdeu o último comentário ou substituiu a página carregada.');
    if (!await evaluate(`!document.querySelector('.chat-activity').open && !${active}
        && !document.querySelector('.chat-live-message-state:not([hidden]) [data-chat-elapsed]:not([hidden])')`)) {
        throw Error('A resposta final deve recolher os comentários e encerrar a animação e os contadores.');
    }
    if (!await evaluate(`previousEntry === ${entries}[1] && ${entries}[4].querySelector('strong')?.textContent === 'Checagem final'
        && ${entries}[4].querySelector('table tbody td')?.textContent === 'Documento'
        && ${entries}[4].querySelector('.chat-code code')?.textContent.includes('confirmar')
        && ${entries}[2].nextElementSibling.querySelector('[data-chat-activity-more]')`)) {
        throw Error('A atualização perdeu um comentário anterior ou não renderizou o Markdown.');
    }
    await click('.chat-activity > summary');
    if (!await evaluate("document.querySelector('.chat-activity').open")) throw Error('O operador não conseguiu reabrir os comentários.');
    if (!await evaluate(`(() => {
        const firstKinds = Array.from(${entries}).slice(0, 3);
        const headings = firstKinds.map(row => row.querySelector('.chat-activity-type'));
        const icons = headings.map(heading => heading.querySelector('svg[aria-hidden="true"]').innerHTML);
        return headings.map(heading => heading.textContent.trim()).join(',') === 'Comentário,Raciocínio,Execução'
            && headings.every(heading => heading.nextElementSibling.matches('.chat-message-body'))
            && new Set(icons).size === 3;
    })()`)) throw Error('Cada registro do log deve ter tipo em linha própria e ícone distinto.');
    await click('[data-chat-activity-more]');
    await waitFor(`${entries}.length === 7 && ${entries}[3].textContent.includes('Intervalo 4') && ${entries}[4].textContent.includes('Intervalo 5')
        && document.querySelector('.chat-activity').open`,
        'A leitura do intervalo deve preservar a ordem e manter os comentários reabertos.');
    if (!await fits() || String(await measure()) !== String(mobile)) throw Error('O comentário longo alterou o anexo no celular.');
    await resize(1440, 900);
    if (!await fits() || String(await measure()) !== String(desktop)) throw Error('O comentário longo alterou o anexo no desktop.');
    await click('.chat-activity > summary');
    if (await evaluate("document.querySelector('.chat-activity').open")) throw Error('A seção não recolheu.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    if (!await evaluate(`(() => {
        const summary = document.querySelector('[data-chat-summary-select]');
        return summary.value === 'detailed'
            && [...summary.options].map(option => option.value).join(',') === 'none,auto,concise,detailed'
            && document.querySelector('[data-chat-comments-select]').value === 'true'
            && document.querySelector('[data-chat-execution-select]').value === 'true';
    })()`)) throw Error('A personalização não mostrou os três controles e as opções de resumo.');
    await choose('[data-chat-summary-select]', 'none');
    await click('[data-chat-customize-save]');
    await waitFor(`!document.querySelector('[data-chat-customize-dialog]').open
        && document.querySelector('[data-chat-activity-entry="reasoning_summary"]').hidden
        && !document.querySelector('[data-chat-activity-entry="execution"]').hidden`,
        'Desativar o resumo deve ocultar apenas a linha de raciocínio.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    await choose('[data-chat-execution-select]', 'false');
    await click('[data-chat-customize-save]');
    await waitFor("!document.querySelector('[data-chat-customize-dialog]').open", 'A preferência de execução não foi salva.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    await choose('[data-chat-comments-select]', 'false');
    await click('[data-chat-customize-save]');
    await waitFor("!document.querySelector('[data-chat-customize-dialog]').open && !document.querySelector('.chat-activity')",
        'A preferência não ocultou os comentários.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-customize-settings]');
    await choose('[data-chat-comments-select]', 'true');
    await click('[data-chat-customize-save]');
    await waitFor(`!document.querySelector('[data-chat-customize-dialog]').open
        && ${entries}.length === 2 && ${entries}[1].querySelector('strong')`,
        'Reativar não recuperou os comentários do turno encerrado.');
    await command('Page.reload');
    await waitFor(`${entries}.length === 2 && ${entries}[1].querySelector('strong')`, 'Recarregar perdeu o histórico de comentários.');
    if (await evaluate("document.querySelector('.chat-activity').open")) throw Error('Os comentários do turno encerrado devem iniciar recolhidos no histórico.');
    await click('.chat-activity > summary');
    for (const count of [4, 6, 7]) {
        await click('[data-chat-activity-more]');
        await waitFor(`${entries}.length === ${count}`, 'A página anterior não persistiu.');
    }
    if (!await evaluate(`${entries}[0].textContent.includes('Primeiro comentário')`)) throw Error('O início do turno não reapareceu.');
"""


def test_public_comments_stay_with_turn_and_preserve_user_attachment_layout(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    monkeypatch.setattr(repository, "ACTIVITY_PAGE", 2)
    store = gateway.store
    with closing(gateway.database):
        chat = store.web_create(owner, "Documentos")
        conversation = chat["id"]
        store.web_update_preferences(owner, conversation, revision=chat["revision"], show_activity=True,
                                     reasoning_summary="detailed", show_execution=True)
        files = WebAttachmentFiles(tmp_path, gateway.settings.project)
        generation = store.web.attachments.authorize_upload(owner, conversation)
        prepared = files.prepare(BytesIO(b"oi"), 2, "guia.txt")
        attachment = store.web.attachments.stage(owner, conversation, generation, None, prepared, retained_bytes=1024)
        store.web_submit(owner, conversation, uuid4().hex, "Confira o documento anexado.", attachment_ids=[attachment["id"]])
        address = "web:" + conversation
        inbox = store.next_input(address, generation)["id"]
        execution = store.reserve(address, generation, inbox, 30)
        store.bind(execution, "epoch", "thread-fixture", "turn-fixture")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        for index, (kind, text) in enumerate((
            ("commentary", "Primeiro comentário"),
            ("reasoning_summary", "Conferindo o documento."),
            ("execution", "find_invoice · Concluído"),
        )):
            details = {"tool": "find_invoice", "server": "mcp-example", "duration_ms": 24,
                       "arguments": '{"page": 1}', "result": "<b>Resultado</b>"} if kind == "execution" else None
            assert store.web_record_activity(execution, str(index), kind=kind, text=text, details=details)
        message_detail = store.web_message
        terminal = False

        def detail(*args, activity_before=None):
            nonlocal terminal
            page = message_detail(*args, activity_before=activity_before)
            if activity_before and not terminal:
                terminal = True
                for number in range(4, 7):
                    assert store.web_record_activity(execution, str(number), kind="commentary", text=f"Intervalo {number}")
                markdown = "**Checagem final**\n\n| Item |\n| --- |\n| Documento |\n\n```txt\nconfirmar\n```\n\n" + "resultado" * 140
                assert store.web_record_activity(execution, "ultimo", kind="commentary", text=markdown)
                store.save_terminal_output(execution, "completed", "Resposta final", "final", "text", False)
            return page

        monkeypatch.setattr(store, "web_message", detail)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, ACTIVITY_CHECK)
        assert terminal


TURN_DETAILS_CHECK = r"""
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const plan = node('[data-chat-turn-plan]');
    const context = node('[data-chat-context-open]');
    const contextPopover = node('[data-chat-context-usage]');
    const changes = node('[data-chat-turn-changes]');
    const dialog = node('[data-chat-diff-dialog]');
    const file = node('[data-chat-changed-file]');
    const click = target => evaluate(target + '.click()');
    const changesFollowReply = () => evaluate(`(() => {
        const summary = ${changes};
        const reply = summary.previousElementSibling;
        const actions = reply?.querySelector('.chat-message-actions');
        if (!reply?.matches('.chat-message-assistant') || !actions) return false;
        const box = summary.getBoundingClientRect();
        const history = summary.parentElement.getBoundingClientRect();
        return actions.getBoundingClientRect().bottom <= box.top
            && Math.abs(box.left + box.width / 2 - history.left - history.width / 2) < 1;
    })()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(`Boolean(${node(`[data-chat-thread="${conversationId}"]`)})`, 'A conversa de teste deve aparecer na lista.');
    await click(node(`[data-chat-thread="${conversationId}"]`));
    await waitFor(`${plan}?.textContent.includes('Conferir a regra') && ${context}?.textContent.includes('31%')`,
        'O plano e a medição inicial devem aparecer com os comentários desativados.');
    if (!await evaluate(`${plan}.closest('.chat-turn').querySelector('.chat-message-user').nextElementSibling === ${plan}
        && !document.querySelector('[data-chat-comment]')`)) throw Error('O plano deve ficar abaixo da solicitação.');
    if (!await evaluate(plan + '.open')) await click(plan + '.querySelector("summary")');
    await evaluate('window.turnPlan = ' + plan);
    const trigger = '/api/conversations/' + conversationId + '/messages?after=9999';
    if (!await evaluate(`fetch(${JSON.stringify(trigger)}).then(response => response.ok)`)) throw Error('Falha ao atualizar o turno.');
    await evaluate("window.dispatchEvent(new Event('online'))");
    await waitFor(`${plan}?.textContent.includes('Validar a alteração') && ${context}?.textContent.includes('10%') && ${changes}`,
        'A página deve acompanhar a alteração do plano, dos arquivos e do contexto.');
    if (!await evaluate(`${plan} === turnPlan && ${plan}.open`)) throw Error('A atualização recolheu ou substituiu o plano aberto.');
    if (!await changesFollowReply()) throw Error('O resumo deve ficar centralizado abaixo da resposta e de seus controles.');
    const changeRequests = () => evaluate("performance.getEntriesByType('resource').filter(entry => entry.name.includes('?change=')).length");
    await click(changes);
    await waitFor(`${file}?.textContent.includes('juros.py') && ${file}.getClientRects().length > 0`,
        'O resumo deve abrir os arquivos da resposta.');
    if (await changeRequests()) throw Error('A comparação deve ser carregada ao selecionar um arquivo.');
    await click(file);
    await waitFor(`${dialog}?.open && ${node('[data-chat-diff-text]')}?.textContent.includes('+return <novo>')`,
        'A comparação deve mostrar a alteração em texto.');
    if (!await evaluate(`${node('.chat-diff-added')}?.textContent === '+return <novo>'
        && ${node('.chat-diff-removed')}?.textContent === '-return antigo'
        && document.querySelectorAll('.chat-diff-added, .chat-diff-removed').length === 2`)) {
        throw Error('A comparação deve destacar somente as linhas incluídas e removidas.');
    }
    if (await changeRequests() !== 1) throw Error('O navegador deve buscar apenas a comparação selecionada.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 568, deviceScaleFactor: 1, mobile: false});
    await waitFor('innerWidth === 320', 'A página deve aceitar a largura móvel.');
    if (!await evaluate(`${dialog}.getBoundingClientRect().width <= innerWidth && document.documentElement.scrollWidth <= innerWidth`)) {
        throw Error('A comparação excedeu a largura do celular.');
    }
    await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await waitFor(`!${dialog}.open && document.activeElement === ${file}`, 'Fechar a comparação deve devolver o foco ao arquivo.');
    if (!await evaluate('document.documentElement.scrollWidth <= innerWidth')) throw Error('O painel de alterações excedeu a largura do celular.');
    const closePanel = node('[data-chat-close-files]');
    await click(closePanel);
    await waitFor(`document.activeElement === ${changes}`, 'Voltar das alterações deve devolver o foco ao resumo.');
    if (!await changesFollowReply()) throw Error('O resumo deve continuar centralizado abaixo da resposta no celular.');
    await click(context);
    await waitFor(`${contextPopover}.matches(':popover-open') && ${node('[data-chat-context-used]')}?.textContent.includes('24.000')
        && ${node('[data-chat-context-window]')}?.textContent.includes('128.000')
        && ${node('[data-chat-context-meter]')}?.value === 10
        && ${node('[data-chat-context-fill]')}?.getAttribute('stroke-dasharray') === '10 100'`,
        'O popover e o indicador devem mostrar a mesma medição.');
    if (!await evaluate(`(() => {
        const box = ${contextPopover}.getBoundingClientRect();
        return box.left >= 0 && box.right <= innerWidth && box.bottom <= innerHeight
            && !${node('[data-chat-region="messages"]')}.inert && ${closePanel}.closest('[inert]');
    })()`)) throw Error('O popover deve caber no celular e manter a conversa interativa.');
    await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await waitFor(`!${contextPopover}.matches(':popover-open') && document.activeElement === ${context}`,
        'Escape deve fechar o popover e devolver o foco ao cabeçalho.');
    await command('Page.reload');
    await waitFor(`${plan}?.textContent.includes('Validar a alteração') && ${context}?.textContent.includes('10%') && ${changes}`,
        'Recarregar a conversa deve restaurar as medições e alterações.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await click(node(`[data-chat-thread="${otherConversationId}"]`));
    await waitFor(`document.querySelector('[data-chat-title]')?.textContent === 'Conversa sem medição' && !${plan}
        && ${node('[data-chat-context-percent]')}.hidden`, 'Trocar de conversa deve descartar a medição anterior.');
    await click(node(`[data-chat-thread="${conversationId}"]`));
    await waitFor(`${plan}?.textContent.includes('Validar a alteração') && ${context}?.textContent.includes('10%')`,
        'Voltar à conversa deve restaurar sua própria medição.');
"""


def test_turn_details_update_live_and_restore_in_responsive_chat(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    store = gateway.store
    with closing(gateway.database):
        other = store.web_create(owner, "Conversa sem medição")["id"]
        conversation = store.web_create(owner, "Alteração de juros")["id"]
        store.web_submit(owner, conversation, uuid4().hex, "Corrija a regra de juros.")
        address = "web:" + conversation
        inbox = store.next_input(address, 0)["id"]
        execution = store.reserve(address, 0, inbox, 30)
        with store.db:
            store.db.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", ("thread", address))
        store.bind(execution, "epoch", "thread", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        assert store.web.record_turn_plan(inbox, execution, {"steps": [{"step": "Conferir a regra", "status": "inProgress"}]})
        assert store.web.record_context_usage(inbox, execution, {"used_tokens": 48000, "context_window": 128000, "percent_used": 31})
        real_history = store.web_history

        def history(*args, **kwargs):
            if kwargs.get("after") == 9999:
                assert store.web.record_turn_plan(inbox, execution, {"steps": [
                    {"step": "Conferir a regra", "status": "completed"},
                    {"step": "Validar a alteração", "status": "completed"},
                ]})
                assert store.web.record_turn_files(inbox, execution, [{
                    "path": "juros.py", "kind": "modified", "added": 1, "removed": 1,
                    "diff": "--- a/juros.py\n+++ b/juros.py\n@@ -1 +1 @@\n-return antigo\n+return <novo>\n", "truncated": False,
                }])
                assert store.web.record_context_usage(inbox, execution, {"used_tokens": 24000, "context_window": 128000, "percent_used": 10})
                store.save_terminal_output(execution, "completed", "A regra foi corrigida.", "item", "text", False)
            return real_history(*args, **kwargs)

        monkeypatch.setattr(store, "web_history", history)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            identifiers = f"const conversationId = {json.dumps(conversation)}, otherConversationId = {json.dumps(other)};\n"
            run_browser_check(tmp_path, url, cookies, identifiers + TURN_DETAILS_CHECK)
