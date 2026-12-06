"""A Web entrega uma composição autenticada enquanto o turno continua ativo."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import shutil
import threading
import wave

import pytest

from onmyoji_daemon.telegram import AppServerTurn
from onmyoji_daemon.web_conversations.outbound import handle_web_outbound
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


CHECK = r"""
    const url = base + '/?section=conversas';
    const menuUrl = new URL('/assets/chat-menu.js', base).href;
    const {createHash} = await import('node:crypto');
    const {readFile} = await import('node:fs/promises');
    const menuVersion = createHash('sha256').update(await readFile('webui/public/assets/chat-menu.js')).digest('hex').slice(0, 16);
    const oldMenu = Buffer.from('export function bindConversationMenu() {}').toString('base64');
    const menuRequests = [];
    socket.addEventListener('message', ({data}) => {
        const {method, params} = JSON.parse(data);
        if (method !== 'Fetch.requestPaused') return;
        const {requestId, request} = params;
        const requestedUrl = new URL(request.url);
        menuRequests.push(requestedUrl);
        const response = requestedUrl.search
            ? command('Fetch.continueRequest', {requestId})
            : command('Fetch.fulfillRequest', {requestId, responseCode: 200, body: oldMenu, responseHeaders: [
                {name: 'Content-Type', value: 'application/javascript'},
                {name: 'Cache-Control', value: 'public, max-age=31536000, immutable'},
            ]});
        void response.catch(error => { scriptError = error.message; });
    });
    await command('Fetch.enable', {patterns: [{urlPattern: menuUrl + '*', requestStage: 'Request'}]});
    const responseActions = body => body.parentElement.querySelector('.chat-message-actions');
    const copyAndRead = '[data-chat-message-action="copy"], [data-chat-message-action="read"]';
    const composed = `(() => {
        const body = document.querySelector('.chat-message-body:has(.chat-table-scroll)');
        const blocks = [...(body?.children ?? [])];
        return blocks.length === 5
            && blocks[0].textContent === 'Relatório parcial'
            && blocks[1].querySelector('a[download]')?.download === 'resultado.txt'
            && blocks[2].querySelector('img.chat-sticker')?.naturalWidth === 16
            && blocks[3].querySelector('audio')?.src.endsWith('?view=audio')
            && blocks[4].querySelector('td')?.textContent === 'Em andamento'
            && getComputedStyle(body).borderTopWidth !== '0px'
            && [...(${responseActions})(body).querySelectorAll(${JSON.stringify(copyAndRead)})]
                .filter(button => button.getClientRects().length).length === 2;
    })()`;
    const standaloneSticker = `(() => {
        const sticker = document.querySelector('.chat-content-block:only-child > .chat-sticker');
        if (sticker?.naturalWidth !== 16) return false;
        const body = sticker.closest('.chat-message-body');
        const style = getComputedStyle(body);
        const actions = (${responseActions})(body);
        return style.backgroundColor === 'rgba(0, 0, 0, 0)'
            && style.borderTopWidth === '0px' && style.paddingTop === '0px'
            && getComputedStyle(actions).display === 'none'
            && [...actions.querySelectorAll(${JSON.stringify(copyAndRead)})]
                .every(button => getComputedStyle(button).display === 'none');
    })()`;
    const chatFailureText = 'Falha ao carregar as conversas. Recarregue a página para tentar novamente.';
    const chatFailed = `document.querySelector('#portal-notifications')?.textContent.includes(${JSON.stringify(chatFailureText)})`;
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const checkCommentsDisabled = async () => {
        await click('[data-chat-conversation-menu]');
        await click('[data-chat-customize-settings]');
        if (!await evaluate(`document.querySelector('[data-chat-customize-dialog]').open
            && document.querySelector('[data-chat-comments-select]').value === 'false'`)) {
            throw Error('A preferência de comentários deve estar desativada.');
        }
        await click('[data-chat-customize-cancel]');
    };
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
    const checkComposerLayout = async (width) => {
        await waitFor(`innerWidth === ${width} && document.querySelector('[data-chat-input]')?.getBoundingClientRect().width > 0`,
            `O campo de mensagem não ficou visível na janela de ${width}px.`);
        const layout = await evaluate(`(() => {
            const form = document.querySelector('[data-chat-live] [data-chat-composer]');
            const input = form.querySelector('[data-chat-input]');
            const formRect = form.getBoundingClientRect();
            const formStyle = getComputedStyle(form);
            const left = formRect.left + parseFloat(formStyle.borderLeftWidth) + parseFloat(formStyle.paddingLeft);
            const right = formRect.right - parseFloat(formStyle.borderRightWidth) - parseFloat(formStyle.paddingRight);
            const inputRect = input.getBoundingClientRect();
            const inputStyle = getComputedStyle(input);
            const buttons = ['attach', 'record', 'goal-open', 'send'].map(name =>
                form.querySelector('[data-chat-' + name + ']').getBoundingClientRect());
            const [attach, , , send] = buttons;
            const aligns = (actual, expected) => Math.abs(actual - expected) < 1;
            return {
                fullWidth: aligns(inputRect.left, left) && aligns(inputRect.right, right),
                borderless: ['Top', 'Right', 'Bottom', 'Left'].every(side => parseFloat(inputStyle['border' + side + 'Width']) === 0),
                inputAbove: buttons.every(button => button.height > 0 && button.top >= inputRect.bottom),
                actionsAligned: aligns(attach.left, left) && aligns(send.right, right)
                    && buttons.every((button, index) => button.top < send.bottom && button.bottom > send.top
                        && (!index || buttons[index - 1].right <= button.left)),
            };
        })()`);
        if (!layout.fullWidth || !layout.borderless || !layout.inputAbove || !layout.actionsAligned) {
            throw new Error(`O compositor de ${width}px deve ter campo sem borda em largura total acima dos controles alinhados às laterais. ${JSON.stringify(layout)}`);
        }
    };
    await resize(1440, 900);
    await command('Page.navigate', {url});
    await waitFor(`(${composed}) || (${chatFailed})`, 'A mensagem composta não apareceu com a atividade desativada.');
    if (await evaluate(chatFailed)) throw new Error(chatFailureText);
    if (!menuRequests.length || menuRequests.some(request => request.searchParams.get('v') !== menuVersion)) {
        throw new Error('O módulo de menu deve usar a versão publicada e evitar a cópia cacheada incompatível.');
    }
    await checkCommentsDisabled();
    await checkComposerLayout(1440);
    await waitFor(standaloneSticker, 'A figurinha avulsa deve aparecer sem balão ou ações de resposta.');
    await command('Page.reload', {ignoreCache: true});
    await waitFor(composed, 'A composição não foi preservada após recarregar.');
    await checkCommentsDisabled();
    await resize(360, 800);
    await checkComposerLayout(360);
    await waitFor(standaloneSticker, 'A figurinha avulsa deve aparecer sem balão ou ações de resposta no celular.');
"""


COPY_CHECK = r"""
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(
        `document.querySelector('.chat-message-assistant:has(.chat-table-scroll) [data-chat-message-action="copy"]')
            && document.querySelector('.chat-message-user [data-chat-message-action="copy"]')`,
        'Os bot?es de c?pia n?o apareceram na conversa.'
    );
    const copied = await evaluate(`(async () => {
        const writes = [];
        Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: {writeText: async text => writes.push(text)},
        });
        try {
            document.querySelector('.chat-message-assistant:has(.chat-table-scroll) [data-chat-message-action="copy"] svg').dispatchEvent(
                new MouseEvent('click', {bubbles: true})
            );
            document.querySelector('.chat-message-user [data-chat-message-action="copy"]').click();
            return writes;
        } finally {
            delete navigator.clipboard;
        }
    })()`);
    if (copied.length !== 2 || !copied[0].includes('Relatório parcial') || copied[1] !== 'Envie os resultados') {
        throw new Error(`A cópia deve usar o texto da resposta e o da mensagem do usuário. ${JSON.stringify(copied)}`);
    }
"""


@pytest.mark.parametrize("scenario", [CHECK, COPY_CHECK], ids=["composition", "message-copy"])
def test_web_shows_composition_during_active_turn_and_after_reload(tmp_path, monkeypatch, scenario):
    from PIL import Image

    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway, "_wake_worker", lambda _: None)
    sticker_dir = gateway.settings.root / "configs/daemon/services/telegram/stickers"
    sticker_dir.mkdir()
    Image.new("RGBA", (16, 16), (0, 0, 128, 180)).save(sticker_dir / "ok.webp")
    (sticker_dir / "catalog.toml").write_text(
        'schema_version = 1\n[stickers.ok]\nfile = "ok.webp"\ncontext = "Confirmação"\n', encoding="utf-8")
    browser, cookies = new_browser()
    with closing(gateway.database):
        conversation = gateway.store.web_create(owner, "Composição")["id"]
        destination = "web:" + conversation
        gateway.store.web_submit(owner, conversation, "s" * 16, "Envie os resultados")
        inbox = gateway.store.next_input(destination, 0)["id"]
        execution = gateway.store.reserve(destination, 0, inbox, 300)
        gateway.store.bind(execution, "epoch", "thread", "turn")
        active = AppServerTurn(0, "thread", threading.Event(), conversation_id=destination, generation=0,
                               inbox_id=inbox, execution_id=execution, process_epoch="epoch", turn_id="turn",
                               channel_type="web", origin="web", source_trust="WEB_OPERATOR")

        def call(tool, **arguments):
            value = handle_web_outbound(gateway, active, tool, arguments)
            assert value["success"], value
            return json.loads(value["contentItems"][0]["text"])

        outbox = Path(call("get_outbox")["outbox"])
        (outbox / "resultado.txt").write_text("Parcial", encoding="utf-8")
        audio = BytesIO()
        with wave.open(audio, "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(b"\0" * 1600)
        (outbox / "voz.wav").write_bytes(audio.getvalue())
        call("send", request_id="parcial", blocks=[
            {"type": "text", "text": "Relatório parcial"},
            {"type": "file", "file_name": "resultado.txt"},
            {"type": "sticker", "sticker_id": "ok"},
            {"type": "voice", "file_name": "voz.wav"},
            {"type": "table", "columns": ["Status"], "rows": [["Em andamento"]]},
        ])
        call("send", request_id="figurinha", blocks=[{"type": "sticker", "sticker_id": "ok"}])
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, scenario)
