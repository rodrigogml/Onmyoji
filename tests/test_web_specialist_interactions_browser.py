"""As falas da delegação conservam os dados autorizados no chat e no arquivo Markdown."""
import json
from uuid import uuid4

from tests.test_web_execution_controls import execution_panel
from tests.web_chromium import run_browser_check


def test_specialist_exchange_uses_live_protection_and_exports_collapsed_result(tmp_path, monkeypatch):
    with execution_panel(tmp_path, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        store = gateway.store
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
    await command('Emulation.setDeviceMetricsOverride', {width: 370, height: 740, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const history = node('[data-chat-live-history]');
    const request = node('[data-interaction=request]');
    const response = node('[data-interaction=response]');
    const result = node('.specialist-result');
    await waitFor(node('[data-chat-thread]'), 'A conversa não apareceu.');
    await evaluate(node('[data-chat-thread]') + '.click()');
    await waitFor(response + '?.getClientRects().length', 'A fala da especialista não apareceu.');
    const before = await evaluate(history + '.innerText');
    const ordered = ['Crie a imagem', 'Architect → Profile Designer', 'Criar retrato', 'Mudanças',
        '<img src=x>', 'overwrite: false', 'Segundo item', 'zero: 0', 'vazio: ""', 'ausente: null',
        'lista: []', 'objeto: {}', 'xyz-teste', 'Profile Designer → Architect', 'Gerei a imagem.', 'Ver resultado', 'Tudo pronto'];
    if (!ordered.every((word, index) => before.includes(word) && (!index || before.indexOf(word) > before.indexOf(ordered[index - 1])))
        || before.includes('profile.png') || await evaluate(request + '.querySelector(".chat-message-body img") !== null')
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
    await waitFor(`${marker} && ${status}.textContent === 'Interação'`, 'A decisão pendente não marcou a conversa.');
    if (!await evaluate(node('[data-chat-pause-status]') + '.innerText.includes("responder") && '
        + history + '.innerText.includes("Aprova a instalação?")')) throw Error('Faltou a orientação de resposta.');
    await evaluate(stop + '.click()');
    await waitFor(resume + '.matches(":enabled:not([hidden])") && ' + stop + '.hidden && !' + prompt
        + ' && ' + history + '.innerText.includes("Pedido cancelado.")', 'Parar deixou uma pergunta ativa.');
    await waitFor(`!${marker} && ${status}.textContent !== 'Interação'`, 'A decisão cancelada deixou a conversa marcada.');
    await evaluate(resume + '.click()');
    await waitFor(node('[data-chat-paused]') + '.hidden', 'A fila permaneceu pausada.');
""")
        assert store.next_input(address, 0)["text"] == "Teste depois"
