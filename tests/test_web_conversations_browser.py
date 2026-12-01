"""Valida navegação, concorrência e leitura pelo chat publicado pelo PHP."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
from uuid import uuid4

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


CHAT_CHECK = r"""
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: false
    });
    const click = (selector) => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const type = (selector, value) => evaluate(`(() => {
        const field = document.querySelector(${JSON.stringify(selector)});
        field.value = ${JSON.stringify(value)};
        field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await resize(3840, 2160);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor("document.querySelector('[data-chat-thread]') && document.querySelector('[data-chat-title]').textContent === 'Sessão longa'", 'A conversa mais recente não abriu.');
    await waitFor("document.querySelectorAll('.chat-message').length === 20", 'A abertura deve trazer somente a página recente.');
    if (await evaluate("document.querySelector('[data-chat-live-history]').textContent.includes('Etapa inicial 1.')")) throw Error('A primeira página exibiu mensagens antigas.');
    if (!await evaluate("document.querySelector('.chat-code code').textContent === '<b>texto</b>\\n' && !document.querySelector('.chat-code b') && document.querySelector('[data-chat-message-text] strong')?.textContent === 'Exemplo' && document.querySelector('[data-chat-live-history] li > code')")) throw Error('Formatação da mensagem ou escape de HTML incorretos.');
    if (!await evaluate("document.querySelector('[data-chat-message-text] a')?.href === 'https://example.org/guia' && document.querySelectorAll('[data-chat-message-text] a').length === 1")) throw Error('O histórico deve abrir apenas links HTTP e HTTPS.');
    if (!await evaluate(`(() => {
        const body = document.querySelector('.chat-message-assistant [data-chat-message-text] h2')?.parentElement;
        return body?.querySelector('h2')?.textContent === 'Acompanhamento'
            && body.querySelector('blockquote em')?.textContent === 'Em revisão'
            && body.querySelector('del')?.textContent === 'antigo'
            && body.querySelector('td[align=right]')?.textContent === '42'
            && body.querySelector('td[rowspan="2"] b')?.textContent === 'Concluído'
            && !body.querySelector('img, [style], [id], .classe-da-mensagem');
    })()`)) throw Error('Títulos, citação, tabelas ou formatação HTML incorretos.');
    await resize(320, 568);
    await waitFor(`document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.chat-table-scroll')]
        .some(region => region.scrollWidth > region.clientWidth)`, 'A tabela larga deve rolar dentro da mensagem no celular.');
    await resize(3840, 2160);
    await evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => { window.fixtureClipboard = text; }}})");
    await click('[data-chat-live-history] [data-chat-copy]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=success] p')?.textContent === 'Código copiado.'", 'O bloco de código não confirmou a cópia.');
    if (!await evaluate("window.fixtureClipboard === '<b>texto</b>\\n'")) throw Error('O conteúdo copiado difere do bloco.');
    await click('[data-chat-live-older]');
    await waitFor("document.querySelectorAll('.chat-message').length === 28 && document.querySelector('[data-chat-live-history]').textContent.includes('Etapa inicial 1.')", 'Faltam mensagens anteriores.');
    await resize(1366, 768);
    await evaluate("document.querySelector('[data-chat-sequence=\"3\"]').scrollIntoView({block: 'start'})");
    await waitFor("Object.entries(sessionStorage).some(([k,v]) => k.startsWith('onmyoji.chat.anchor.') && JSON.parse(v).sequence <= 3)", 'A posição de leitura não foi registrada.');
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-sequence=\"3\"]') && document.querySelector('[data-chat-live-latest]:not([hidden])')", 'A recarga perdeu o ponto de leitura antes da última página.');
    if (!await evaluate("Math.abs(document.querySelector('[data-chat-sequence=\"3\"]').getBoundingClientRect().top - document.querySelector('[data-chat-timeline]').getBoundingClientRect().top) < 8")) throw Error('A mensagem reapareceu fora da posição de leitura.');
    await click('[data-chat-live-latest]');
    await waitFor("document.querySelector('[data-chat-sequence=\"28\"]') && document.querySelector('[data-chat-live-latest]').hidden", 'O retorno às mensagens recentes falhou.');
    await click('[data-chat-live-more]');
    await waitFor("[...document.querySelectorAll('[data-chat-thread-title]')].some(e => e.textContent === 'Primeiro tópico')", 'O catálogo não trouxe a próxima página.');
    await type('[data-chat-search]', 'projecao');
    await waitFor("document.querySelectorAll('[data-chat-thread]').length === 1 && document.querySelector('[data-chat-thread-title]').textContent === 'Primeiro tópico'", 'A busca não encontrou o conteúdo antigo.');
    await click('[data-chat-live-pin]');
    await waitFor("document.querySelector('[data-chat-live-list=pinned] [data-chat-live-pin]')?.getAttribute('aria-pressed') === 'true'", 'A conversa não foi fixada.');
    await click('[data-chat-thread]');
    await waitFor("document.querySelector('[data-chat-title]').textContent === 'Primeiro tópico'", 'A busca não abriu a conversa selecionada.');
    await click('[data-chat-conversation-menu]');
    await click('[data-chat-rename]');
    await type('[data-chat-rename-input]', 'Revisão no celular');
    const concurrent = await evaluate(`(async () => {
        const id = document.querySelector('[data-chat-thread]').dataset.chatThread;
        const path = '/api/conversations/' + id;
        const { conversation } = await (await fetch(path + '/messages')).json();
        return (await fetch(path, {method: 'PATCH', headers: {'Content-Type': 'application/json',
            'X-CSRF-Token': document.querySelector('[data-chat-live]').dataset.chatCsrf},
            body: JSON.stringify({revision: conversation.revision, title: 'Título de outra aba'})})).status;
    })()`);
    if (concurrent !== 200) throw Error('A edição concorrente da segunda aba falhou.');
    await click('[data-chat-rename-save]');
    await waitFor("document.querySelector('dialog[open] [data-portal-notification=warning]') && document.querySelector('[data-chat-rename-input]').value === 'Revisão no celular'", 'O conflito descartou o texto digitado.');
    await click('[data-chat-rename-save]');
    await waitFor("!document.querySelector('[data-chat-rename-dialog]').open && document.querySelector('[data-chat-title]').textContent === 'Revisão no celular'", 'Não foi possível confirmar a renomeação.');
    await resize(320, 568);
    await command('Page.reload');
    await waitFor("document.querySelector('[data-chat-title]')?.textContent === 'Revisão no celular' && document.querySelector('[data-chat-live-list=pinned] [aria-current=true]')", 'A seleção e a fixação não sobreviveram à recarga.');
    await click('[data-chat-show=threads]');
    await waitFor("document.querySelector('[data-chat-live]').dataset.chatPanel === 'threads'", 'O menu de conversas não abriu no celular.');
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('[data-chat-region=messages]').inert")) throw Error('A lista móvel ultrapassou a tela ou reteve foco no painel fechado.');
    await click('[data-chat-live-list=pinned] [data-chat-thread]');
    await waitFor("document.querySelector('[data-chat-live]').dataset.chatPanel === 'messages' && document.querySelector('[data-chat-live-history]').textContent.includes('projeção')", 'A conversa não voltou à tela no celular.');
    if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('[data-chat-region=threads]').inert")) throw Error('O chat móvel ultrapassou a tela ou reteve foco no menu.');
    await click('[data-chat-show=threads]');
    await evaluate(`window.fixtureFetch = window.fetch; window.catalogueFailures = 0;
        window.fetch = (path, options) => {
            if (!String(path).startsWith('/api/conversations?')) return window.fixtureFetch(path, options);
            window.catalogueFailures++;
            return Promise.resolve(new Response('{}', {status: 503}));
        }`);
    await type('[data-chat-search]', 'projecao');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=error]')?.textContent.includes('Gateway Web indisponível') && document.querySelector('[data-chat-new]').disabled", 'A falha temporária do catálogo não foi exibida.');
    await click('#portal-notifications [data-portal-notification=error] p');
    await evaluate("window.previousFailures = window.catalogueFailures; window.dispatchEvent(new Event('online'))");
    await waitFor("window.catalogueFailures > window.previousFailures && !document.querySelector('[data-chat-live-catalogue]').hasAttribute('aria-busy')", 'A sondagem não consultou o Gateway novamente.');
    if (!await evaluate("!document.querySelector('#portal-notifications [data-portal-notification=error]') && !document.querySelector('[data-chat-live-retry]').hidden")) throw Error('A sondagem deve respeitar o descarte e manter o controle de nova tentativa.');
    await click('[data-chat-live-retry]');
    await waitFor("document.querySelector('#portal-notifications [data-portal-notification=error]')", 'Uma falha da nova tentativa explícita deve ser informada.');
    await evaluate("window.fetch = window.fixtureFetch; window.dispatchEvent(new Event('online'))");
    await waitFor("!document.querySelector('#portal-notifications [data-portal-notification=error]') && !document.querySelector('[data-chat-new]').disabled", 'O catálogo não se recuperou ao reconectar o celular.');
    await click('[data-chat-new]');
    await waitFor("document.querySelector('[data-chat-title]').textContent === 'Nova conversa' && !document.querySelector('[data-chat-input]').disabled", 'A nova conversa não abriu.');
    await type('[data-chat-input]', 'Conferir agenda');
    await waitFor("!document.querySelector('[data-chat-send]').disabled", 'O compositor não habilitou o envio.');
    await click('[data-chat-send]');
    await waitFor("document.querySelector('[data-chat-title]').textContent === 'Conferir agenda' && document.querySelector('.chat-message-user [data-chat-message-text]')?.textContent === 'Conferir agenda'", 'O primeiro envio não gerou o título da conversa.');
"""


def test_operator_manages_and_reads_conversations_across_screen_sizes(tmp_path: Path, monkeypatch) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    logo = Path("etc/ID Visual/logo_small.png")
    (tmp_path / logo.parent).mkdir(parents=True)
    shutil.copyfile(root / logo, tmp_path / logo)
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _conversation: None)
    store = gateway.store
    with closing(gateway.database):
        oldest = store.web_create(owner, "Primeiro tópico")["id"]
        store.web_submit(owner, oldest, uuid4().hex, "A projeção de novembro")
        for index in range(54):
            store.web_create(owner, f"Conversa {index}")
        current = store.web_create(owner, "Sessão longa")["id"]
        for number in range(1, 15):
            store.web_submit(owner, current, uuid4().hex, f"Etapa inicial {number}.")
            inbox = store.next_input("web:" + current, 0)["id"]
            execution = store.reserve("web:" + current, 0, inbox, 30)
            store.bind(execution, "fixture", "thread-fixture", f"turn-{number}")
            reply = ("**Exemplo**\n\n- `arquivo.txt`\n- [Guia](https://example.org/guia)\n"
                     "- [Entrada](data:text/plain,teste)\n\n~~~html\n<b>texto</b>\n~~~\n\n"
                     "## Acompanhamento\n\n> *Em revisão*\n\n~~antigo~~\n\n"
                     "| Chave | Valor |\n| --- | ---: |\n| " + "identificador" * 8 + " | 42 |\n\n"
                     '<table><tbody><tr><td rowspan="2"><b class="classe-da-mensagem" style="color:red">Concluído</b></td>'
                     '<td>Web</td></tr><tr><td>Telegram</td></tr></tbody></table>\n\n'
                     '<img alt="Ilustração" src="https://example.org/ilustracao.png">') if number == 14 else f"Resposta {number}."
            store.save_terminal_output(execution, "completed", reply, f"item-{number}", "text", False)
        browser, cookies = new_browser()
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, CHAT_CHECK)
