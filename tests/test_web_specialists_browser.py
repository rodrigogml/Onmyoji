"""Navegação e autoria no painel real, com catálogo descartável e sem executar o Codex."""
import json
from uuid import uuid4

from PIL import Image

from onmyoji_daemon.specialists import SpecialistCatalog
from onmyoji_daemon.web_conversations.goals import WebConversationGoals
from tests.test_web_execution_controls import execution_panel
from tests.web_chromium import run_browser_check


def _catalog(tmp_path):
    source = tmp_path / "catálogo"
    person = source / "TLF" / "review"
    person.mkdir(parents=True)
    (person / "specialist.toml").write_text("""
[specialist]
id = "review"
name = "Revisão técnica"
short_description = "Revisa um texto."
version = 1

[[works]]
id = "audit"
category = "audit"
description = "Conferir o texto"
startup_prompt = "Revisar {{workflow.project_root}} com {{workflow.subject}}."
[[works.outcomes]]
id = "checked"
description = "Resultado da revisão"
""", encoding="utf-8")
    (person / "specialist.md").write_text("Assuma o papel do especialista Revisão técnica (review).\n", encoding="utf-8")
    (person / "input-schema.audit.json").write_text('{"type":"object","required":["subject"]}', encoding="utf-8")
    (person / "output-schema.json").write_text('{"type":"object"}', encoding="utf-8")
    Image.new("RGB", (300, 300), "black").save(person / "profile.png")
    return source


def test_settings_gallery_mention_drafts_and_queue(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        run_browser_check(tmp_path, url, cookies, r"""
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const spec = name => node('[data-specialist-' + name + ']');
    const click = target => evaluate(target + '.click()');
    const set = (target, value) => evaluate('(() => { const e = ' + target + '; e.focus(); e.value=' + JSON.stringify(value)
        + '; e.dispatchEvent(new Event("input", {bubbles:true})); })()');
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:680, deviceScaleFactor:1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(node('[data-chat-new]') + '?.matches(":enabled") && ' + spec('open') + '.hidden',
        'Especialistas apareceu antes da ativação.');
    await evaluate('window.originalChat = document.querySelector("[data-chat]"); true');
    await click(node('[data-settings-drawer] a[href="?section=especialistas"]'));
    await waitFor(spec('status') + '?.textContent.includes("desabilitados")', 'Falha ao consultar a configuração inicial.');
    if (!await evaluate(node('[data-specialists-settings]') + '.textContent.includes("Catálogo de Especialistas")'))
        throw Error('Título do catálogo incorreto.');
    await click(node('[name=enabled]'));
    await set(node('#specialist-source'), __ROOT__);
    await click(spec('browse'));
    await waitFor(node('[data-projects-browser-confirm]') + '.matches(":enabled")', 'Navegação de pastas indisponível.');
    await click(node('[data-projects-browser-confirm]'));
    await click(spec('add'));
    await click(spec('validate'));
    await waitFor(spec('totals') + '.textContent.startsWith("1 especialista")', 'A verificação perdeu a categoria.');
    await waitFor(spec('status') + '.textContent.includes("Salve as configurações")', 'A verificação sugeriu uma ativação ainda pendente.');
    await click(node('[data-specialists-settings] button[type=submit]'));
    await waitFor(spec('status') + '.textContent.includes("habilitado")', 'Não foi possível salvar.');
    await click(node('[data-settings-drawer] a[href="?section=conversas"]'));
    const input = node('[data-chat-input]');
    await waitFor(spec('open') + '?.matches(":enabled:not([hidden])") && !' + input + '.readOnly', 'Botão indisponível.');
    if (!await evaluate('window.originalChat === document.querySelector("[data-chat]")'))
        throw Error('A navegação deveria reutilizar a conversa.');
    await click(node('[data-chat-new]'));
    await waitFor(`(() => {
        const project = document.querySelector('[data-chat-project-open]').getBoundingClientRect();
        const button = document.querySelector('[data-specialist-open]');
        if (button.textContent.trim() || !button.querySelector('svg') || button.getAttribute('aria-label') !== 'Especialistas')
            throw Error('O botão deve mostrar somente o ícone e preservar o nome acessível.');
        const specialists = button.getBoundingClientRect();
        const planning = document.querySelector('[data-chat-planning-toggle]').getBoundingClientRect();
        return project.width && specialists.width && planning.width
            && project.right <= specialists.left && specialists.right <= planning.left;
    })()`, 'Especialistas deve aparecer entre Projeto e Planejamento.');
    await set(input, 'contato@example.org');
    const menu = node('[data-chat-skill-panel]');
    if (!await evaluate(menu + '.hidden')) throw Error('E-mail abriu sugestões.');
    await set(input, 'Texto original\n@revisao');
    const suggestion = node('[data-chat-specialist-option="0"]');
    await waitFor(suggestion + '?.textContent.includes("Revisão técnica")', 'Busca por nome sem acento.');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'Enter',windowsVirtualKeyCode:13});
    await waitFor(spec('works') + '.matches(":not([hidden])") && !' + spec('apply') + '.disabled', 'Trabalho indisponível.');
    await click(spec('cancel'));
    if (await evaluate(input + '.value') !== 'Texto original\n@revisao') throw Error('Cancelar alterou o texto.');
    await set(input, 'Texto original\n@rev');
    await waitFor(suggestion + '?.getClientRects().length', 'Segunda busca falhou.');
    await click(suggestion);
    await waitFor(spec('works') + '.matches(":not([hidden])")', 'A seleção não abriu os trabalhos.');
    await click(spec('back'));
    await waitFor(spec('card') + '?.getClientRects().length', 'O cartão não reapareceu.');
    if (!await evaluate(spec('dialog') + '.scrollWidth <= ' + spec('dialog') + '.clientWidth + 1')) throw Error('Galeria excede a tela.');
    await click(spec('card'));
    await click(spec('apply'));
    if (await evaluate(input + '.value') !== 'Texto original\nRevisar . com NULL.') throw Error('Inserção incorreta do prompt.');
    await click(spec('open'));
    await waitFor(spec('current') + '.matches(":not([hidden])")', 'Seleção não foi mantida.');
    await click(spec('remove'));
    await click(spec('apply'));
    if (await evaluate(input + '.value') !== 'Texto original\n') throw Error('A remoção alterou o texto manual.');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'Galeria indisponível pelo botão.');
    await click(spec('card'));
    await click(spec('apply'));
    await set(input, 'Texto original\nRevisar . com escopo.');
    await waitFor('!' + node('[data-chat-draft-files]') + '.hasAttribute("aria-busy")', 'Falha ao salvar rascunho.');
    await command('Page.reload');
    await waitFor(spec('open') + '?.hasAttribute("data-specialist-selected") && ' + input + '.value.endsWith("escopo.")',
        'O rascunho perdeu o destinatário.');
    await click(node('[data-chat-send]'));
    await waitFor(node('[data-chat-queued-preview]') + '.textContent.includes("Para Revisão técnica") && !'
        + spec('open') + '.hasAttribute("data-specialist-selected")', 'A fila perdeu o destino ou a seleção não voltou ao padrão.');
    await waitFor(spec('open') + '.matches(":enabled")', 'Não foi possível selecionar de novo.');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'Galeria indisponível na conversa existente.');
    await click(spec('card'));
    await click(spec('apply'));
    await set(input, 'Revisar o relatório de hoje.');
    await click(spec('open'));
    await waitFor(spec('current') + '.matches(":not([hidden])")', 'Seleção indisponível após edição.');
    await click(spec('remove'));
    if (!await evaluate(spec('clean-option') + '.hidden && !' + spec('warning') + '.hidden')) throw Error('O prompt editado não foi protegido.');
    await click(spec('apply'));
    if (await evaluate(input + '.value') !== 'Revisar o relatório de hoje.') throw Error('O prompt editado foi apagado.');
    await click(node('[data-chat-send]'));
    await waitFor(node('[data-chat-queued-items]') + '.options.length === 2', 'Uma mensagem comum se misturou à especializada.');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'A galeria não voltou a abrir.');
    await click(spec('card'));
    await click(spec('apply'));
    await click(spec('open'));
    await waitFor(spec('current') + '.matches(":not([hidden])")', 'A seleção não abriu para fixação.');
    await click(spec('keep'));
    await click(spec('apply'));
    await click(node('[data-chat-send]'));
    await waitFor(node('[data-chat-queued-items]') + '.options.length === 3 && ' + input + '.value === ""', 'O terceiro envio não terminou.');
    await command('Page.reload');
    await waitFor(spec('open') + '?.hasAttribute("data-specialist-pinned") && ' + input + '.value === ""',
        'A seleção persistente sumiu ou o prompt foi repetido.');
""".replace("__ROOT__", json.dumps(str(source))))
        conversation, = gateway.store.web_catalog(owner)["conversations"]
        message, ordinary, kept = gateway.store.web_history(owner, conversation["id"])["messages"]
        assert message["specialist"]["specialist_id"] == "review"
        assert message["specialist"]["work_id"] == "audit"
        assert message["text"] == "Texto original\nRevisar . com escopo."
        assert ordinary["text"] == "Revisar o relatório de hoje."
        assert ordinary["specialist_prompt"] is True and not ordinary.get("specialist")
        assert kept["specialist"]["work_id"] == "audit"


def test_catalogue_unavailable_then_recovers_in_existing_and_new_conversations(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        gateway.store.web_create(owner, "Existente")
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const original = window.fetch;
        window.fetch = async (path, options) => {
            if (path === '/api/specialists' && !window.recovered) {
                if (!window.releaseCatalogue) await new Promise(resolve => { window.releaseCatalogue = resolve; });
                return new Response('{}', {status:503});
            }
            return original(path, options);
        };
    })()`});
    const field = name => "document.querySelector('[data-" + name + "]')";
    const button = field('specialist-open');
    const input = field('chat-input');
    const option = field('chat-specialist-option');
    const type = async () => {
        await evaluate(input + '.focus(); ' + input + '.select()');
        await command('Input.insertText', {text:'@rev'});
    };
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor('typeof window.releaseCatalogue === "function"', 'A consulta ao catálogo não foi interceptada.');
    await waitFor(field('chat-title') + '.textContent === "Existente"', 'O chat existente não abriu.');
    await waitFor(button + '.matches(":enabled:not([hidden])")', 'Uma falha no catálogo escondeu o botão.');
    await type();
    await waitFor(field('chat-skill-feedback') + '.textContent.includes("Consultando especialistas")',
        'O @ digitado antes da chegada do catálogo foi ignorado.');
    await evaluate('window.releaseCatalogue()');
    await waitFor(option + '?.textContent.includes("Tentar novamente")', 'A menção não explicou a falha.');
    await evaluate(button + '.click()');
    await waitFor(field('specialist-retry') + '?.getClientRects().length', 'A galeria não ofereceu nova consulta.');
    await evaluate('window.recovered = true; ' + field('specialist-retry') + '.click()');
    await waitFor(field('specialist-card') + '?.textContent.includes("Revisão técnica")', 'A consulta não se recuperou.');
    await evaluate(field('specialist-cancel') + '.click()');
    await type();
    await waitFor(option + '?.textContent.includes("Revisão técnica")', 'Menção indisponível na conversa existente.');
    await evaluate(field('chat-new') + '.click()');
    await waitFor(button + '.matches(":enabled:not([hidden])") && !' + input + '.value', 'Conversa nova indisponível.');
    await type();
    await waitFor(option + '?.textContent.includes("Revisão técnica")', 'Menção indisponível na conversa nova.');
""")


def test_participant_filter_avatar_and_continuation(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        store = gateway.store
        store.web_create(owner, "Outra conversa")
        project = store.projects.create(owner, "Pesquisa", icon=6)
        conversation = store.web_create(owner, "Revisão", project_id=project["id"])["id"]
        store.web_submit(owner, conversation, uuid4().hex, "Revisar", specialist_id="review", work_id="audit",
                         resolve_specialist=lambda person, work: catalog.resolve(person, work).metadata())
        inbox = store.next_input("web:" + conversation, 0)["id"]
        execution = store.reserve("web:" + conversation, 0, inbox, 30)
        store.bind(execution, "epoch", "thread", "turn")
        store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
        store.save_terminal_output(execution, "completed", "Mais informações?", "item", "text", False)
        run_browser_check(tmp_path, url, cookies, r"""
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor('document.querySelector(".specialist-continue") && document.querySelector("[data-specialist-filter]").options.length === 4',
        'A resposta não identificou o especialista.');
    await waitFor('document.querySelector(".chat-message-assistant .specialist-portrait img")?.naturalWidth === 300'
        + ' && document.querySelectorAll("[data-specialist-overlay]").length === 2', 'Retrato ou sobreícone ausente.');
    if (!await evaluate('document.querySelector("[data-specialist-conversation-icon] [data-project-icon]")?.dataset.projectIcon === "6"'))
        throw Error('O retrato substituiu o ícone do projeto.');
    await evaluate('(() => {const e=document.querySelector("[data-specialist-filter]"); e.value="id:review"; e.dispatchEvent(new Event("change"));})()');
    await waitFor('document.querySelectorAll("[data-chat-thread]").length === 1', 'O filtro não restringiu a lista.');
    await evaluate('document.querySelector(".specialist-continue").click()');
    await evaluate('(() => {const e=document.querySelector("[data-chat-input]"); if(e.value) throw Error("Prompt repetido");'
        + 'e.value="Mais dados"; e.dispatchEvent(new Event("input", {bubbles:true})); document.querySelector("[data-chat-send]").click();})()');
    await waitFor('document.querySelector("[data-chat-queued-preview]").textContent.includes("Mais dados")', 'Continuação ausente.');
""")
        _, response, continued = store.web_history(owner, conversation)["messages"]
        assert continued["specialist"]["continue_from_message_id"] == response["id"]


def test_specialist_goal_uses_explicit_target_without_sending_the_draft(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    admissions = []
    monkeypatch.setattr(WebConversationGoals, "available", lambda _: True)

    def admit(owner, conversation, action, objective, expected, confirm, *, resolve_options, specialist):
        admissions.append((action, objective, confirm, specialist))
        return {"pending": False, "specialist": specialist, "goal": {"objective": objective, "status": "active"}}

    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        conversation = gateway.store.web_create(owner, "Verificação")["id"]
        monkeypatch.setattr(gateway, "web_goal_admit", admit)
        run_browser_check(tmp_path, url, cookies, r"""
    const item = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(item(name) + '.click()');
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(item('specialist-open') + '?.matches(":enabled:not([hidden])") && ' + item('chat-title') + '.textContent === "Verificação"',
        'A conversa de teste não abriu.');
    const button = item('specialist-open');
    await waitFor('!' + button + '.textContent.trim() && ' + button + '.title === "Especialistas" && '
        + button + '.offsetWidth === ' + item('chat-planning-toggle') + '.offsetWidth',
        'O botão de especialistas deve ter o mesmo formato dos outros ícones.');
    await click('specialist-open');
    await waitFor(item('specialist-card') + '?.getClientRects().length', 'O catálogo não abriu.');
    await click('specialist-card');
    await click('specialist-apply');
    await waitFor(button + '.querySelector("img")?.naturalWidth === 300 && !' + button + '.textContent.trim() && '
        + button + '.title.includes("Revisão técnica") && ' + button + '.getAttribute("aria-label") === ' + button + '.title',
        'A seleção deve mostrar somente o retrato e manter o nome na dica e no leitor de tela.');
    await click('chat-goal-open');
    await waitFor(item('chat-goal-save') + '.matches(":enabled")', 'A meta não está disponível.');
    await evaluate(item('chat-goal-input') + '.value = "Rever os pedidos"');
    await click('chat-goal-save');
    await waitFor(item('chat-goal-specialist') + '.textContent.includes("Revisão técnica") && !' + item('chat-goal-confirm') + '.hidden',
        'A confirmação não identificou o responsável.');
    await click('chat-goal-confirm-submit');
    await waitFor(item('chat-goal-status') + '.textContent === "Ativa" && !' + item('specialist-open')
        + '.hasAttribute("data-specialist-selected") && ' + item('chat-input') + '.value === "Revisar . com NULL."',
        'A meta perdeu o rascunho ou reteve uma seleção individual.');
""")
        assert admissions == [("start", "Rever os pedidos", True, catalog.resolve("review", "audit").metadata())]
        assert gateway.store.web_history(owner, conversation)["messages"] == []
