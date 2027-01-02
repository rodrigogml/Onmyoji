"""As falas da delegação conservam os dados autorizados no chat e no arquivo Markdown."""
import json
from uuid import uuid4

from onmyoji_daemon.specialists import SpecialistCatalog
from tests.test_web_execution_controls import execution_panel
from tests.test_web_specialists_browser import _catalog
from tests.web_chromium import run_browser_check


def test_specialist_exchange_uses_live_protection_and_exports_collapsed_result(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        store = gateway.store
        source = _catalog(tmp_path, "architect", "Architect")
        _catalog(tmp_path, "designer", "Profile Designer")
        catalog = SpecialistCatalog(tmp_path)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        chat = store.web_create(owner, "Delegação", show_execution=False)["id"]
        store.web_submit(owner, chat, uuid4().hex, "Crie a imagem", resolve_options=lambda *_: ("fixture", "medium"))
        address = "web:" + chat
        inbox = store.next_input(address, 0)["id"]
        execution = store.reserve(address, 0, inbox, 30)
        store.bind(execution, "epoch", "thread", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        people = {"caller": {"name": "Architect", "specialist_id": "architect"},
                  "specialist": {"name": "Profile Designer", "specialist_id": "designer"},
                  "work_id": "create-profile", "work_name": "Criar retrato"}
        deep = "Última folha"
        for _ in range(36):
            deep = {"nested": deep}
        inputs = {"changes": [{"text": "<img src=x>", "overwrite": False}, {"text": "Segundo item"}],
                  "zero": 0, "vazio": "", "ausente": None, "lista": [], "objeto": {}, "password": "xyz-teste"}
        assert store.web.record_specialist_interaction(
            execution, "call", phase="request", payload=inputs,
            schema={"properties": {"changes": {"title": "Mudanças"}}}, **people)
        assert store.web.record_specialist_interaction(
            execution, "call", phase="response", payload={"summary": "Gerei a imagem.",
                "result": {"status": "completed", "outputs": {"path": "profile.png", "info": deep}}}, **people)
        store.save_terminal_output(execution, "completed", "Tudo pronto", "final", "text", False)
        run_browser_check(tmp_path, url, cookies, r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride', {width, height: 740, deviceScaleFactor: 1, mobile: false});
    await resize(1280);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const history = node('[data-chat-live-history]');
    const request = node('[data-interaction=request]');
    const response = node('[data-interaction=response]');
    const result = node('.specialist-result');
    await waitFor(node('[data-chat-thread]'), 'A conversa não apareceu.');
    await evaluate(node('[data-chat-thread]') + '.click()');
    const headerFits = `(() => {
        const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
        const near = (a, b) => Math.abs(a - b) < 1;
        const checks = [
            [${request}, 'Architect', 'architect', 'Profile Designer', 'designer', 'Pedido'],
            [${response}, 'Profile Designer', 'designer', 'Architect', 'architect', 'Concluído'],
        ];
        return checks.every(([message, sender, senderId, recipient, recipientId, state]) => {
            const header = message?.querySelector('.chat-message-body > header');
            if (!header) return false;
            const byline = message.querySelector('.chat-message-meta strong');
            const senderImage = message.querySelector(':scope > .chat-message-avatar img');
            const firstLine = header.querySelector('.specialist-message-recipient');
            const recipientName = firstLine.querySelector('[data-interaction-recipient]');
            const recipientImage = firstLine.querySelector('.chat-message-avatar img');
            const title = header.querySelector('.specialist-work-heading');
            const status = firstLine.querySelector('.specialist-work-status');
            const style = getComputedStyle(status);
            const statusBox = status.getBoundingClientRect();
            const firstLineBox = firstLine.getBoundingClientRect();
            const titleBox = title.getBoundingClientRect();
            const headerBox = header.getBoundingClientRect();
            const bodyBox = header.parentElement.getBoundingClientRect();
            const bodyStyle = getComputedStyle(header.parentElement);
            const divider = parseFloat(getComputedStyle(header).borderBottomWidth);
            return byline.textContent === sender && recipientName.textContent === recipient
                && ['fontFamily', 'fontSize', 'fontWeight', 'color'].every(property =>
                    getComputedStyle(byline)[property] === getComputedStyle(recipientName)[property])
                && [[senderImage, senderId], [recipientImage, recipientId]].every(([img, id]) =>
                    img?.naturalWidth === 300 && new URL(img.src).pathname === '/api/specialists/' + id + '/profile')
                && title.textContent === 'Criar retrato' && status.textContent === state
                && recipientName.getBoundingClientRect().right <= statusBox.left && near(statusBox.right, firstLineBox.right)
                && near(statusBox.top + statusBox.height / 2, firstLineBox.top + firstLineBox.height / 2)
                && parseFloat(style.borderTopWidth) > 0 && parseFloat(style.borderTopLeftRadius) >= statusBox.height / 2
                && style.backgroundColor === 'rgba(0, 0, 0, 0)' && divider > 0
                && near(headerBox.left, bodyBox.left + parseFloat(bodyStyle.borderLeftWidth))
                && near(headerBox.right, bodyBox.right - parseFloat(bodyStyle.borderRightWidth))
                && near(titleBox.top - firstLineBox.bottom, .275 * rem)
                && near(headerBox.bottom - divider - titleBox.bottom, .325 * rem)
                && near(header.nextElementSibling.getBoundingClientRect().top - headerBox.bottom, .75 * rem);
        });
    })()`;
    await waitFor(headerFits, 'O pedido e a resposta devem identificar remetente e destinatário e alinhar o status no desktop.');
    await resize(370);
    await waitFor('innerWidth === 370 && ' + headerFits, 'O cabeçalho deve manter a disposição no celular.');
    const before = await evaluate(history + '.innerText');
    const ordered = ['Crie a imagem', 'Architect', 'Profile Designer', 'Pedido', 'Criar retrato', 'Mudanças',
        '<img src=x>', 'overwrite: false', 'Segundo item', 'zero: 0', 'vazio: ""', 'ausente: null',
        'lista: []', 'objeto: {}', 'xyz-teste', 'Profile Designer', 'Architect', 'Concluído', 'Criar retrato',
        'Gerei a imagem.', 'Ver resultado', 'Tudo pronto'];
    let offset = 0;
    if (!ordered.every(word => {
        const index = before.indexOf(word, offset);
        offset = index + word.length;
        return index >= 0;
    }) || before.includes('profile.png') || await evaluate(request + '.querySelector(".specialist-values img") !== null')
        || await evaluate(history + '.scrollWidth > ' + history + '.clientWidth + 1')) {
        throw Error('Ordenação, rótulos, largura, escape ou valores incorretos. ' + before);
    }
    await evaluate(request + '.querySelector("input").click()');
    if (!await evaluate(request + '.innerText.includes("changes")')) throw Error('A chave original não apareceu.');
    await evaluate('(' + function installExport() {
        const create = URL.createObjectURL.bind(URL);
        URL.createObjectURL = blob => { window.exportText = blob.text(); return create(blob); };
        document.addEventListener('click', event => {
            if (event.target.closest('a[download][href^="blob:"]')) event.preventDefault();
        });
    } + ')()');
    const download = async () => {
        await evaluate('window.exportText = null; ' + node('[data-chat-export]') + '.click()');
        await waitFor('Boolean(window.exportText)', 'Não foi possível exportar as interações.');
        return evaluate('window.exportText');
    };
    const file = await download();
    if (!['Architect → Profile Designer', 'Profile Designer → Architect', 'xyz-teste', '**overwrite**: false',
        'profile.png', 'Última folha'].every(text => file.includes(text))) throw Error('A exportação perdeu dados recolhidos.');
    await evaluate(result + '.querySelector("summary").click()');
    await waitFor(result + '.innerText.includes("profile.png")', 'O resultado não pôde ser expandido.');
    if (file !== await download()) throw Error('A exportação variou ao expandir um grupo local.');
    const protect = async level => evaluate('(' + async function changeProtection(protection) {
        const endpoint = '/api/specialists/settings';
        const {enabled, roots, revision} = await (await fetch(endpoint)).json();
        const reply = await fetch(endpoint, {method:'POST', headers: {'Content-Type':'application/json',
            'X-CSRF-Token':document.querySelector('[data-chat]').dataset.chatCsrf},
            body:JSON.stringify({enabled, roots, revision, protection})});
        if (!reply.ok) throw Error('Não foi possível salvar a proteção.');
        document.dispatchEvent(new Event('visibilitychange'));
    } + ')(' + JSON.stringify(level) + ')');
    await protect('sensitive');
    await waitFor(request + '?.innerText.includes("[oculto]")', 'A alteração de proteção não atingiu o pedido anterior.');
    if ((await download()).includes('xyz-teste') || await evaluate(history + '.textContent.includes("xyz-teste")'))
        throw Error('O valor protegido ainda está no chat ou no arquivo.');
    await protect('hidden');
    await waitFor(response + '?.innerText.includes("[oculto]")', 'A ocultação não atingiu o resumo.');
    if ((await download()).includes('profile.png')) throw Error('Os detalhes deveriam estar ocultos.');
    await protect('off');
    await waitFor(request + '?.innerText.includes("xyz-teste")', 'Os dados originais não voltaram ao chat.');
    if (file !== await download()) throw Error('Os dados originais não voltaram à exportação.');
""")


def test_stopping_decision_closes_question_but_preserves_queue(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        store = gateway.store
        owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        chat = store.web_create(owner, "Instalação")["id"]
        store.web_submit(owner, chat, uuid4().hex, "Crie o especialista")
        address = "web:" + chat
        inbox = store.next_input(address, 0)["id"]
        execution = store.reserve(address, 0, inbox, 30)
        store.bind(execution, "epoch", "thread", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.web_submit(owner, chat, uuid4().hex, "Teste depois")
        answer = {"summary": "Pronto para instalar.", "result": {
            "status": "needs_creator", "message_to_creator": "Aprova a instalação?"}}
        people = {"caller": None, "specialist": {"name": "Architect", "specialist_id": "architect"},
                  "work_id": "install"}
        assert store.web.record_specialist_interaction(execution, "call", phase="request", payload={}, **people)
        assert store.web.record_specialist_interaction(execution, "call", phase="response", payload=answer, **people)
        with store.lock, store.db:
            store.db.execute("""INSERT INTO web_delegation_roots(root,gateway_id,generation,execution,max_depth,max_calls)
                VALUES (?,?,0,?,3,16)""", (execution, address, execution))
            store.db.execute("""INSERT INTO web_delegation_calls(call_id,root,parent,delegation,target,inputs,status,response)
                VALUES ('call',?,'','specialist','target','{}','needs_creator',?)""", (execution, json.dumps(answer)))
        store.save_terminal_output(execution, "completed", "Aguardo sua decisão.", "final", "text", False)
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const stop = node('[data-chat-stop]');
    const resume = node('[data-chat-resume-queue]');
    const history = node('[data-chat-live-history]');
    const prompt = node('.chat-block-form textarea');
    const status = node('[data-chat-composer-status-label]');
    const marker = node('[data-chat-thread] .chat-thread-question[aria-label="Pergunta pendente"]');
    await waitFor(stop + '?.matches(":enabled:not([hidden])") && ' + resume + '.hidden && ' + prompt,
        'A pergunta não pausou a fila com possibilidade de cancelamento.');
    if (!await evaluate(`(() => {
        const agent = document.querySelector('[data-chat]').dataset.chatAgent;
        const request = document.querySelector('[data-interaction=request]');
        const response = document.querySelector('[data-interaction=response]');
        return request.querySelector('.chat-message-meta strong').textContent === agent
            && response.querySelector('[data-interaction-recipient]').textContent === agent
            && response.querySelector('.specialist-message-recipient .specialist-work-status').textContent === 'Aguardando decisão'
            && new URL(response.querySelector('.specialist-message-recipient img').src).searchParams.get('asset') === 'logo';
    })()`)) throw Error('O agente deve aparecer como remetente no pedido e destinatário na resposta.');
    if (!await evaluate(node('[data-chat-pause-status]') + '.innerText.includes("responder") && '
        + history + '.innerText.includes("Aprova a instalação?")')) throw Error('Faltou a orientação de resposta.');
    await waitFor(`${marker} && ${status}.textContent === 'Interação'`, 'A decisão pendente não marcou a conversa.');
    await evaluate(stop + '.click()');
    await waitFor(resume + '.matches(":enabled:not([hidden])") && ' + stop + '.hidden && !' + prompt
        + ' && ' + history + '.innerText.includes("Pedido cancelado.")', 'Parar deixou uma pergunta ativa.');
    await waitFor(`!${marker} && ${status}.textContent !== 'Interação'`, 'A decisão cancelada deixou a conversa marcada.');
    await evaluate(resume + '.click()');
    await waitFor(node('[data-chat-paused]') + '.hidden', 'A fila permaneceu pausada.');
""")
        assert store.next_input(address, 0)["text"] == "Teste depois"
