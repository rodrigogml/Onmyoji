"""Verifica os comentários públicos do turno no histórico responsivo do chat."""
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
        'Os dois comentários mais recentes não abriram com os anexos.');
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
    await evaluate(`window.previousEntry = ${entries}[0]`);
    await click('[data-chat-activity-more]');
    await waitFor(`${entries}[0]?.textContent.includes('Primeiro comentário')`, 'Os comentários anteriores não foram anexados ao início.');
    await evaluate("window.dispatchEvent(new Event('online'))");
    await waitFor(`${entries}.length === 5 && document.querySelector('[data-chat-live-history] > .chat-message-assistant')?.textContent.includes('Resposta final')`,
        'A conclusão perdeu o último comentário ou substituiu a página carregada.');
    if (!await evaluate(`!document.querySelector('.chat-activity').open && !${active}`)) {
        throw Error('A resposta final deve recolher os comentários e encerrar a animação.');
    }
    if (!await evaluate(`previousEntry === ${entries}[1] && ${entries}[4].querySelector('strong')?.textContent === 'Checagem final'
        && ${entries}[4].querySelector('table tbody td')?.textContent === 'Documento'
        && ${entries}[4].querySelector('.chat-code code')?.textContent.includes('confirmar')
        && ${entries}[2].nextElementSibling.querySelector('[data-chat-activity-more]')`)) {
        throw Error('A atualização perdeu um comentário anterior ou não renderizou o Markdown.');
    }
    await click('.chat-activity > summary');
    if (!await evaluate("document.querySelector('.chat-activity').open")) throw Error('O operador não conseguiu reabrir os comentários.');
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
    await click('[data-chat-activity-toggle]');
    await waitFor("!document.querySelector('.chat-activity')", 'A preferência não ocultou os comentários.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-activity-toggle]');
    await waitFor(`${entries}.length === 2 && ${entries}[1].querySelector('strong')`, 'Reativar não recuperou os comentários do turno encerrado.');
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
        store.web_update_preferences(owner, conversation, revision=chat["revision"], show_activity=True)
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
        for index, text in enumerate(("Primeiro comentário", "Conferindo o documento.", "Encontrei o registro.")):
            assert store.web_record_activity(execution, str(index), kind="commentary", text=text)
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
