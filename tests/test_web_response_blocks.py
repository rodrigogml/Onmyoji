"""Exercita uma resposta final por blocos no navegador e o retorno à fila."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import threading
import wave

import pytest
from PIL import Image

from onmyoji_daemon.telegram import AppServerTurn
from onmyoji_daemon.web_conversations.outbound import handle_web_outbound
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


CHECK = r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride', {
        width, height: 800, deviceScaleFactor: 1, mobile: false,
    });
    const block = type => '[data-block-type="' + type + '"]';
    const visible = selector => '!!document.querySelector(' + JSON.stringify(selector) + ')';
    await resize(1280);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(visible(block('image_edit')), 'Os blocos não apareceram.');
    const questionMarker = visible('[data-chat-thread] .chat-thread-question[aria-label="Pergunta pendente"]');
    const status = 'document.querySelector("[data-chat-composer-status-label]").textContent';
    const waitingBadge = visible('[data-chat-thread] .chat-live-message-state[data-state="waiting_for_user"]');
    if (!await evaluate(`${visible(block('question') + ' form')} && !${questionMarker} && !${waitingBadge} && ${status} !== 'Interação'`)) {
        throw Error('Uma pergunta na resposta final, com a fila livre, não deve sinalizar Interação.');
    }
    const composition = await evaluate(`(() => {
        const first = document.querySelector('[data-block-type="text"]');
        const blocks = [...first.parentElement.children];
        return [blocks.map(part => part.dataset.blockType), !!first.querySelector('strong'),
            !!blocks[1].querySelector('strong'), !!blocks[2].querySelector('details'),
            !!blocks[2].querySelector('script, img'), blocks[7].querySelector('a[download]')?.download];
    })()`);
    const types = ['text', 'markdown', 'html', 'svg', 'mermaid', 'chart', 'sticker', 'file', 'audio', 'question', 'grid', 'image_edit'];
    if (JSON.stringify(composition) !== JSON.stringify([types, false, true, true, false, 'relatorio.pdf'])) {
        throw new Error('Composição incorreta ' + JSON.stringify(composition));
    }
    await waitFor('document.querySelector("[data-block-type=svg] img")?.naturalWidth > 0', 'O SVG não apareceu.');
    await evaluate('document.querySelector("[data-block-type=mermaid]").scrollIntoView()');
    await waitFor('document.querySelector(".chat-block-diagram")?.dataset.diagramState === "rendered"', 'Mermaid não renderizou.');
    await resize(360);
    await waitFor(`innerWidth === 360 && [...document.querySelectorAll('[data-block-id]')].every(part =>
        part.getBoundingClientRect().width > 0 && part.getBoundingClientRect().width <= 360)`,
        'Um componente excedeu a largura do celular.');

    await evaluate(`(() => {
        const form = document.querySelector('[data-block-type=question] form');
        form.querySelector('input[value=sim]').click();
        form.querySelector('textarea').value = 'Com uma nota.';
        form.requestSubmit();
    })()`);
    await waitFor('document.querySelector("[data-block-type=question]").textContent.includes("Resposta enviada")',
        'A escolha não entrou na conversa.');
    await waitFor(`!${questionMarker} && ${status} !== 'Interação'`, 'A escolha enviada deixou a conversa marcada.');

    await evaluate(`(() => {
        const form = document.querySelector('[data-block-type=grid] form');
        const search = form.querySelector('input[type=search]');
        search.value = 'Café';
        search.dispatchEvent(new Event('input'));
        if (form.querySelectorAll('tbody tr').length !== 1) throw new Error('Filtro do grid incorreto.');
        const price = form.querySelector('tbody td:nth-child(2) input');
        price.value = '7';
        price.dispatchEvent(new Event('input'));
        form.requestSubmit();
    })()`);
    await waitFor('document.querySelector("[data-block-type=grid]").textContent.includes("Alterações enviadas")',
        'A edição do grid não entrou na conversa.');

    await evaluate('document.querySelector(".chat-block-editor").open = true');
    await waitFor('document.querySelector(".chat-block-canvas")?.width === 32', 'O editor não carregou a imagem.');
    await evaluate(`(() => {
        const form = document.querySelector('.chat-block-editor form');
        [...form.querySelectorAll('button')].find(button => button.textContent === 'Girar 90°').click();
        if (form.querySelector('canvas').width !== 16) throw new Error('Rotação incorreta.');
        form.requestSubmit();
    })()`);
    await waitFor('document.querySelector("[data-block-type=image_edit]").textContent.includes("Imagem editada enviada")',
        'A imagem editada não entrou na conversa.');

    await command('Page.reload', {ignoreCache: true});
    await waitFor(`['question', 'grid', 'image_edit'].every(type =>
        document.querySelector('[data-block-type=' + type + ']')?.textContent.includes('enviad'))`,
        'O histórico não preservou as três ações.');
"""


def test_structured_final_blocks_render_and_return_actions_at_mobile_width(tmp_path, monkeypatch):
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
    Image.new("RGBA", (16, 16), "blue").save(sticker_dir / "ok.webp")
    (sticker_dir / "catalog.toml").write_text(
        'schema_version = 1\n[stickers.ok]\nfile = "ok.webp"\ncontext = "Confirmação"\n', encoding="utf-8")
    browser, cookies = new_browser()
    with closing(gateway.database):
        conversation = gateway.store.web_create(owner, "Blocos finais")["id"]
        destination = "web:" + conversation
        gateway.store.web_submit(owner, conversation, "s" * 16, "Envie os resultados")
        inbox = gateway.store.next_input(destination, 0)["id"]
        execution = gateway.store.reserve(destination, 0, inbox, 300)
        gateway.store.bind(execution, "epoch", "thread", "turn")
        active = AppServerTurn(0, "thread", threading.Event(), conversation_id=destination, generation=0,
                               inbox_id=inbox, execution_id=execution, process_epoch="epoch", turn_id="turn",
                               channel_type="web", origin="web", source_trust="WEB_OPERATOR", response_schema=1)
        reply = handle_web_outbound(gateway, active, "get_outbox", {})
        outbox = Path(json.loads(reply["contentItems"][0]["text"])["outbox"])
        (outbox / "relatorio.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        Image.new("RGB", (32, 16), "teal").save(outbox / "original.png")
        with wave.open(str(outbox / "audio.wav"), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(b"\0" * 1600)
        active.status = "completed"
        active.final_text = json.dumps({"version": 1, "blocks": [
            {"type": "text", "text": "**Literal**"},
            {"type": "markdown", "text": "**Formatado**"},
            {"type": "html", "caption": "", "description": "Detalhes",
             "source": "<details><summary>Detalhes</summary><p>Valor</p></details><script>invalid()</script>"},
            {"type": "svg", "caption": "", "description": "Um círculo",
             "source": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><circle cx="20" cy="20" r="15"/></svg>'},
            {"type": "mermaid", "caption": "", "description": "Fluxograma", "source": "flowchart LR\n A --> B"},
            {"type": "chart", "caption": "Volumes", "unit": "un.", "values": [{"label": "Caixas", "value": 6}]},
            {"type": "sticker", "sticker_id": "ok"},
            {"type": "file", "source": "outbox", "reference": "relatorio.pdf", "caption": ""},
            {"type": "audio", "source": "outbox", "reference": "audio.wav", "caption": "Gravação"},
            {"type": "question", "question": "Quer continuar?", "multiple": False, "free_text": True,
             "options": [{"id": "sim", "label": "Sim"}, {"id": "nao", "label": "Não"}]},
            {"type": "grid", "caption": "Orçamento", "columns": ["Produto", "Preço"],
             "rows": [["Chá", "5"], ["Café", "6"]], "editable": True},
            {"type": "image_edit", "source": "outbox", "reference": "original.png", "caption": "Imagem inicial"},
        ]}, ensure_ascii=False)
        gateway._save_turn_output(active, "completed", False)
        with closing(start_web_conversations(gateway)), panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            run_browser_check(tmp_path, url, cookies, CHECK)
        submitted = gateway.store.web_history(owner, conversation)["messages"]
        replies = [message for message in submitted if "block_reply" in message]
        assert len(replies) == 3
        assert "Com uma nota." in replies[0]["text"]
        assert '"linha": 2, "coluna": 2' in replies[1]["text"]
        assert replies[2]["attachments"][0]["name"] == "imagem-editada.png"
