"""Navegação e autoria no painel real, com catálogo descartável e sem executar o Codex."""
import json
from uuid import uuid4

import pytest
from PIL import Image

from onmyoji_daemon.specialists import SpecialistCatalog
from onmyoji_daemon.web_conversations.goals import WebConversationGoals
from tests.test_web_execution_controls import execution_panel
from tests.web_chromium import run_browser_check


def _catalog(tmp_path, identifier="review", name="Revisão técnica"):
    source = tmp_path / "catálogo"
    person = source / "TLF" / identifier
    person.mkdir(parents=True)
    (person / "specialist.toml").write_text(f"""
[specialist]
id = "{identifier}"
name = "{name}"
short_description = "Revisa um texto."
version = 1

[[works]]
id = "audit"
category = "audit"
description = "Conferir o texto"
startup_prompt = "Revisar {{{{workflow.project_root}}}} com {{{{workflow.subject}}}}."
[[works.outcomes]]
id = "checked"
description = "Resultado da revisão"
""", encoding="utf-8")
    (person / "specialist.md").write_text(f"Assuma o papel do especialista {name} ({identifier}).\n", encoding="utf-8")
    (person / "input-schema.audit.json").write_text('{"type":"object","required":["subject"]}', encoding="utf-8")
    (person / "output-schema.json").write_text('{"type":"object"}', encoding="utf-8")
    Image.new("RGB", (300, 300), "black").save(person / "profile.png")
    return source


def test_settings_gallery_mention_drafts_and_queue(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        skin = root / "configs/web-ui"
        (skin / "logos").mkdir()
        Image.new("RGB", (60, 36), "purple").save(skin / "logos/custom.png")
        (skin / "appearance.toml").write_text(
            'schema_version = 1\n[brand]\nlogo = "logos/custom.png"\n', encoding="utf-8",
        )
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
    const settings = node('[data-specialists-settings]');
    const depth = node('[name=max_depth]');
    const calls = node('[name=max_calls]');
    const protection = node('[name=protection]');
    if (!await evaluate(`${depth}.value === '3' && ${calls}.value === '16' && ${protection}.value === 'off'
        && ${spec('protection-help')}.textContent.includes('senhas') && ${settings}.scrollWidth <= ${settings}.clientWidth + 1`))
        throw Error('Limites iniciais, aviso de exposição ou largura da tela incorretos.');
    await set(depth, '0');
    await set(calls, '1001');
    if (await evaluate(`${depth}.checkValidity() || ${calls}.checkValidity()`)) throw Error('Limites inválidos foram aceitos.');
    await set(depth, '4');
    await set(calls, '20');
    await set(protection, 'sensitive');
    if (!await evaluate(spec('protection-help') + '.textContent.includes("texto livre")'))
        throw Error('O aviso não acompanha a proteção.');
    await click(node('[name=enabled]'));
    await set(node('#specialist-source'), __ROOT__);
    await click(spec('browse'));
    await waitFor(node('[data-projects-browser-confirm]') + '.matches(":enabled")', 'Navegação de pastas indisponível.');
    await click(node('[data-projects-browser-confirm]'));
    await click(spec('add'));
    await click(spec('validate'));
    await waitFor(spec('totals') + '.textContent.startsWith("1 especialista")', 'A verificação perdeu a categoria.');
    if (!await evaluate(spec('problems') + '.textContent.includes("Somente uso manual")'))
        throw Error('O diagnóstico deve informar o trabalho sem contrato de saída suficiente.');
    await waitFor(spec('status') + '.textContent.includes("Salve as configurações")', 'A verificação sugeriu uma ativação ainda pendente.');
    await click(node('[data-specialists-settings] button[type=submit]'));
    await waitFor(spec('status') + '.textContent.includes("habilitado")', 'Não foi possível salvar.');
    if (!await evaluate(`${depth}.value === '4' && ${calls}.value === '20' && ${protection}.value === 'sensitive'`))
        throw Error('Os limites de delegação ou a proteção não foram salvos.');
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
    await waitFor(`${suggestion}?.textContent.includes('Revisão técnica') && ${suggestion}.getAttribute('aria-selected') === 'true'
        && ${input}.getAttribute('aria-activedescendant') === ${suggestion}.id`,
        'A busca sem acento deve destacar o primeiro especialista.');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'Enter',windowsVirtualKeyCode:13});
    await waitFor(spec('open') + '.title === "Revisão técnica" && ' + menu + '.hidden', 'Enter não selecionou o especialista sem trabalho.');
    if (await evaluate(spec('dialog') + '.open || document.activeElement !== ' + input)
        || await evaluate(input + '.value') !== 'Texto original\n')
        throw Error('A menção abriu um diálogo, deslocou o foco ou alterou o texto além da busca.');
    await click(spec('open'));
    await waitFor(spec('switch-work') + '.getClientRects().length && ' + spec('switch-work') + '.textContent === "Escolher trabalho"',
        'O retrato não ofereceu a seleção posterior de trabalho.');
    await click(spec('switch-work'));
    await waitFor(spec('works') + '.matches(":not([hidden])") && !' + spec('apply') + '.disabled', 'Trabalho indisponível.');
    await click(spec('apply'));
    if (await evaluate(input + '.value') !== 'Texto original\nRevisar . com NULL.') throw Error('Inserção incorreta do prompt.');
    await set(input, 'Texto original\nRevisar . com NULL.\n@');
    const agentOption = '[...document.querySelectorAll("[data-chat-specialist-option]")]'
        + '.find(option => option.querySelector("strong").textContent === document.querySelector("[data-chat]").dataset.chatAgent)';
    await waitFor(`(() => {
        const logo = ${agentOption}?.querySelector('.chat-message-avatar img');
        const avatar = document.querySelector('[data-chat-message-template="assistant"]').content.querySelector('img');
        return logo?.naturalWidth === 60 && logo.naturalHeight === 36 && logo.getClientRects().length
            && logo.getAttribute('src') === avatar.getAttribute('src') && getComputedStyle(logo).objectFit === 'contain';
    })()`, 'A opção do Shikigami não exibiu o mesmo logo da skin usado na conversa.');
    await evaluate(agentOption + '.click()');
    await waitFor(spec('open') + '.title === "Especialistas" && ' + menu + '.hidden', 'O Shikigami não removeu o especialista.');
    if (await evaluate(input + '.value') !== 'Texto original\n\n'
        || await evaluate(spec('dialog') + '.open || document.activeElement !== ' + input + ' || '
            + input + '.selectionStart !== ' + input + '.value.length'))
        throw Error('O atalho deve retirar o prompt intacto sem alterar o texto manual ou abrir um diálogo.');
    await set(input, 'Texto original\n');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'Galeria indisponível pelo botão.');
    await click(spec('card'));
    await click(spec('back'));
    await waitFor(spec('card') + '?.getClientRects().length', 'O cartão não reapareceu.');
    if (!await evaluate(spec('dialog') + '.scrollWidth <= ' + spec('dialog') + '.clientWidth + 1')) throw Error('Galeria excede a tela.');
    await click(spec('cancel'));
    if (await evaluate(input + '.value') !== 'Texto original\n') throw Error('Cancelar alterou o texto.');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'A galeria não reabriu.');
    await click(spec('card'));
    await click(spec('apply'));
    await set(input, 'Texto original\nRevisar . com escopo.');
    await waitFor('!' + node('[data-chat-draft-files]') + '.hasAttribute("aria-busy")', 'Falha ao salvar rascunho.');
    await command('Page.reload');
    await waitFor(spec('open') + '?.hasAttribute("data-specialist-selected") && ' + input + '.value.endsWith("escopo.")',
        'O rascunho perdeu o destinatário.');
    await click(node('[data-chat-send]'));
    const selected = spec('open') + '?.matches(":enabled[data-specialist-selected]")';
    const queue = node('[data-chat-queued-items]');
    await waitFor(node('[data-chat-queued-preview]') + '.textContent.includes("Para Revisão técnica") && '
        + selected + ' && !' + input + '.value', 'O primeiro envio não manteve o destinatário ou repetiu o prompt.');
    await waitFor(node('[data-chat-send]') + '.matches(":enabled")', 'A conversa não liberou o segundo envio.');
    await set(input, 'Confira também o segundo capítulo.');
    await click(node('[data-chat-send]'));
    await waitFor(queue + '.options.length === 2 && ' + selected + ' && !' + input + '.value',
        'A segunda chamada perdeu a seleção ou repetiu o prompt.');
    await click(spec('open'));
    await waitFor(spec('current') + '.matches(":not([hidden])")', 'A seleção atual não abriu.');
    if (await evaluate(spec('keep') + ' !== null')) throw Error('A seleção ainda exige uma opção de fixação.');
    await click(spec('reinsert'));
    await click(spec('apply'));
    await set(input, 'Revisar o relatório de hoje.');
    await click(spec('open'));
    await waitFor(spec('current') + '.matches(":not([hidden])")', 'Seleção indisponível após edição.');
    await click(spec('remove'));
    if (!await evaluate(spec('clean-option') + '.hidden && !' + spec('warning') + '.hidden')) throw Error('O prompt editado não foi protegido.');
    await click(spec('cancel'));
    await set(input, 'Revisar o relatório de hoje.\n@');
    await waitFor(agentOption, 'O Shikigami não apareceu após editar o prompt.');
    await evaluate(agentOption + '.click()');
    if (await evaluate(input + '.value') !== 'Revisar o relatório de hoje.\n') throw Error('O prompt editado foi apagado.');
    await set(input, 'Revisar o relatório de hoje.');
    await click(node('[data-chat-send]'));
    await waitFor(queue + '.options.length === 3 && !' + spec('open') + '.hasAttribute("data-specialist-selected")',
        'A mensagem após a remoção deveria ir ao Shikigami.');
    await click(spec('open'));
    await waitFor(spec('card') + '?.getClientRects().length', 'A galeria não voltou a abrir.');
    await click(spec('card'));
    await click(spec('apply'));
    await click(node('[data-chat-send]'));
    await waitFor(queue + '.options.length === 4 && ' + selected + ' && !' + input + '.value', 'O quarto envio não terminou.');
    await command('Page.reload');
    await waitFor(selected + ' && !' + input + '.value && ' + queue + '.options.length === 4',
        'A seleção persistente sumiu ou o prompt foi repetido.');
    await evaluate(queue + '.selectedIndex = 2; ' + queue + '.dispatchEvent(new Event("change"))');
    await click(node('[data-chat-queued-menu]'));
    await click(node('[data-chat-queue-action="edit"]'));
    await waitFor(spec('recover') + '?.getClientRects().length', 'A edição trocou o destinatário sem confirmação.');
    await click(spec('close'));
    await waitFor(selected + ' && !' + input + '.value && ' + queue + '.options.length === 4',
        'Cancelar a edição perdeu a seleção ou retirou a mensagem da fila.');
""".replace("__ROOT__", json.dumps(str(source))))
        conversation, = gateway.store.web_catalog(owner)["conversations"]
        message, followup, ordinary, kept = gateway.store.web_history(owner, conversation["id"])["messages"]
        assert followup["specialist"]["specialist_id"] == "review"
        assert followup["specialist"]["work_id"] == "audit"
        assert followup["text"] == "Confira também o segundo capítulo."
        assert message["specialist"]["specialist_id"] == "review"
        assert message["specialist"]["work_id"] == "audit"
        assert message["text"] == "Texto original\nRevisar . com escopo."
        assert ordinary["text"] == "Revisar o relatório de hoje."
        assert ordinary["specialist_prompt"] is True and not ordinary.get("specialist")
        assert kept["specialist"]["work_id"] == "audit"


def test_switch_remove_and_restore_specialist_per_conversation(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    _catalog(tmp_path, "second", "Segundo especialista")
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        (root / "configs/onmyoji-system.toml").write_text(
            'schema_version = 2\n[shikigami]\nidentity = "Ákuma dos Testes, QA"\ninstalled = true\n', encoding="utf-8",
        )
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        gateway.store.web_create(owner, "Outro chat")
        chat = gateway.store.web_create(owner, "Principal")["id"]
        run_browser_check(tmp_path, url, cookies, r"""
    const field = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(field(name) + '.click()');
    const open = field('specialist-open');
    const input = field('chat-input');
    const ready = open + '?.matches(":enabled:not([hidden])") && !' + input + '.value && !' + field('chat-send') + '.disabled';
    const recipient = name => ready + ' && ' + open + '.title.startsWith(' + JSON.stringify(name) + ')';
    const changeChat = async title => {
        await evaluate('[...document.querySelectorAll("[data-chat-thread]")].find(button => '
            + 'button.querySelector("[data-chat-thread-title]").textContent === "' + title + '").click()');
        await waitFor(field('chat-title') + '.textContent === "' + title + '" && ' + ready, 'Falha ao abrir ' + title);
    };
    const send = async (text, count) => {
        await evaluate(input + '.focus(); ' + input + '.select()');
        await command('Input.insertText', {text});
        await click('chat-send');
        const arrived = count === 1 ? field('chat-queued-preview') + '.textContent.includes("Primeiro")'
            : field('chat-queued-items') + '.options.length === ' + count;
        await waitFor(ready + ' && ' + arrived, 'A fila não recebeu ' + text);
    };
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor(ready + ' && ' + field('chat-title') + '.textContent === "Principal"', 'O compositor não abriu.');
    await click('specialist-open');
    await waitFor(field('specialist-card=review') + '?.getClientRects().length', 'A galeria não abriu.');
    await click('specialist-card=review');
    await click('specialist-apply');
    await send('Primeiro pedido', 1);
    await changeChat('Outro chat');
    if (!await evaluate(recipient('Especialistas'))) throw Error('O outro chat herdou o especialista.');
    await changeChat('Principal');
    await waitFor(recipient('Revisão técnica'), 'O chat perdeu seu especialista ao voltar.');
    await click('specialist-open');
    await waitFor(field('specialist-reinsert') + '.getClientRects().length', 'Não foi possível reinserir o prompt.');
    await click('specialist-reinsert');
    await click('specialist-apply');
    await command('Input.insertText', {text:'\n@segundo'});
    await waitFor(field('chat-specialist-option') + '?.textContent.includes("Segundo especialista")', 'Menção indisponível.');
    await click('chat-specialist-option');
    await waitFor(open + '.title === "Segundo especialista" && !' + field('specialist-dialog') + '.open',
        'A menção não trocou o especialista diretamente.');
    if (await evaluate(input + '.value') !== 'Revisar . com NULL.\n') throw Error('A menção apagou ou substituiu o prompt anterior.');
    await send('Segunda etapa', 2);
    await waitFor(recipient('Segundo especialista'), 'A troca não se manteve após o envio.');
    await send('Terceira etapa', 3);
    await evaluate(input + '.focus()');
    const mention = '@akuma dos testes';
    await command('Input.insertText', {text:mention});
    const agentOption = field('chat-specialist-option="0"') + '?.querySelector("strong").textContent === "Ákuma dos Testes, QA"';
    await waitFor(agentOption,
        'O nome configurado não foi encontrado ao digitá-lo sem acento.');
    await command('Input.insertText', {text:','});
    await waitFor(field('chat-skill-panel') + '.hidden && ' + input + '.value === ' + JSON.stringify(mention + ','),
        'A vírgula deve fechar o menu de especialistas mesmo quando consta no nome configurado.');
    await evaluate(input + '.select()');
    await command('Input.insertText', {text:mention});
    await waitFor(agentOption, 'A busca deve voltar ao remover a vírgula.');
    await command('Input.dispatchKeyEvent', {type:'keyDown',key:'Enter',windowsVirtualKeyCode:13});
    await waitFor(recipient('Especialistas') + ' && !' + field('chat-draft-files') + '.hasAttribute("aria-busy")',
        'A remoção não foi gravada.');
    await command('Page.reload');
    await waitFor(field('chat-queued-items') + '?.options.length === 3 && ' + recipient('Especialistas'),
        'A seleção removida voltou ao recarregar.');
    await send('Com o Shikigami', 4);
""")
        messages = gateway.store.web_history(owner, chat)["messages"]
        assert [(row["text"], (row.get("specialist") or {}).get("specialist_id")) for row in messages] == [
            ("Primeiro pedido", "review"), ("Segunda etapa", "second"), ("Terceira etapa", "second"),
            ("Com o Shikigami", None)]
        assert [row["specialist"]["work_id"] for row in messages[:3]] == ["audit", None, None]


def test_specialist_without_work_by_button_and_mention(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    _catalog(tmp_path, "second", "Segundo especialista")
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        run_browser_check(tmp_path, url, cookies, r"""
    const field = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(field(name) + '.click()');
    const input = field('chat-input');
    const button = field('specialist-open');
    const free = field('specialist-without-work');
    const ready = button + '?.matches(":enabled:not([hidden])") && !' + input + '.readOnly && !' + field('chat-send') + '.disabled';
    const type = async text => {
        await evaluate(input + '.focus()');
        await command('Input.insertText', {text});
    };
    const checkFree = async (name, text) => {
        await waitFor(ready + ' && ' + button + '.title === ' + JSON.stringify(name)
            + ' && ' + button + '.getAttribute("aria-label") === ' + JSON.stringify(name)
            + ' && !' + button + '.hasAttribute("data-specialist-unavailable")', 'Seleção livre indisponível ou com título incorreto.');
        if (await evaluate(input + '.value') !== text) throw Error('Usar sem trabalho alterou o pedido ou inseriu o prompt.');
        if (await evaluate('/\\b(null|undefined)\\b/.test(document.querySelector("[data-chat]").innerText)'))
            throw Error('Um campo sem trabalho apareceu como null ou undefined.');
    };
    const send = async (count, person, work) => {
        await click('chat-send');
        const arrived = count === 1 ? field('chat-queued-preview') + '.textContent.includes("Pedido livre")'
            : field('chat-queued-items') + '.options.length === ' + count;
        await waitFor(ready + ' && !' + input + '.value && ' + arrived, 'Falha no envio ' + count);
        const message = await evaluate('window.sentMessage');
        if (message.specialist_id !== person || message.work_id !== work || 'continue_from_message_id' in message)
            throw Error('O envio incluiu campos diferentes da seleção no compositor.');
    };
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const original = window.fetch;
        window.fetch = (path, options) => {
            if (options?.method === 'POST' && String(path).endsWith('/messages')) window.sentMessage = JSON.parse(options.body);
            return original(path, options);
        };
    })()`});
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:680, deviceScaleFactor:1, mobile:false});
    await command('Page.navigate', {url:base + '/?section=conversas'});
    await waitFor(ready, 'O compositor não abriu.');
    await click('chat-new');
    const original = 'Pedido livre\n  Sem modelo predefinido.';
    await type(original);
    await click('specialist-open');
    await waitFor(field('specialist-card=review') + '?.getClientRects().length', 'A galeria não abriu.');
    await click('specialist-card=review');
    await waitFor(free + '?.matches("footer button:enabled") && ' + free + '.getClientRects().length && '
        + free + '.textContent.trim() === "Usar sem trabalho"', 'Faltou o botão no rodapé com um único trabalho.');
    const point = await evaluate(`(() => {
        const action = document.querySelector('[data-specialist-without-work]');
        const rect = action.getBoundingClientRect();
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
        return rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight
            && action.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
    })()`);
    if (!point) throw Error('A ação livre não está acessível em 320 px.');
    for (const type of ['mousePressed', 'mouseReleased'])
        await command('Input.dispatchMouseEvent', {type, ...point, button:'left', clickCount:1});
    await checkFree('Revisão técnica', original);
    await send(1, 'review');
    await checkFree('Revisão técnica', '');
    await command('Emulation.clearDeviceMetricsOverride');
    await command('Page.reload');
    await waitFor('!window.sentMessage && ' + field('chat-queued-preview') + '?.textContent.includes("Pedido livre")',
        'A fila não voltou após recarregar.');
    await checkFree('Revisão técnica', '');
    await type('Continue sem modelo.');
    await send(2, 'review');
    await click('specialist-open');
    await waitFor(field('specialist-current') + '.getClientRects().length && '
        + field('specialist-current-work') + '.textContent.includes("Sem trabalho selecionado") && '
        + field('specialist-switch-work') + '.textContent.trim() === "Escolher trabalho" && '
        + field('specialist-warning') + '.hidden', 'A conversa sem trabalho foi tratada como indisponível.');
    await click('specialist-switch-work');
    await click('specialist-apply');
    if (await evaluate(input + '.value') !== 'Revisar . com NULL.') throw Error('Escolher o trabalho não inseriu seu prompt.');
    await send(3, 'review', 'audit');
    await type('Antes\n\nDepois');
    await evaluate(input + '.setSelectionRange(6, 6)');
    await type('@segundo');
    await waitFor(field('chat-specialist-option') + '?.textContent.includes("Segundo especialista")', 'Busca no meio do texto falhou.');
    await click('chat-specialist-option');
    await checkFree('Segundo especialista', 'Antes\n\nDepois');
    if (await evaluate(field('specialist-dialog') + '.open || document.activeElement !== ' + input
        + ' || ' + input + '.selectionStart !== 6 || ' + input + '.selectionEnd !== 6'))
        throw Error('A menção abriu um diálogo ou deslocou o cursor do ponto de edição.');
    await send(4, 'second');
    await click('specialist-open');
    await waitFor(field('specialist-current') + '.getClientRects().length', 'O novo destinatário não foi mantido.');
    await click('specialist-remove');
    await click('specialist-apply');
    await waitFor(button + '.title === "Especialistas"', 'A remoção não restaurou o destinatário padrão.');
    await type('De volta ao chat comum.');
    await send(5);
""")
        conversation, = gateway.store.web_catalog(owner)["conversations"]
        messages = gateway.store.web_history(owner, conversation["id"])["messages"]
        assert [(m["text"], (m.get("specialist") or {}).get("specialist_id"),
                 (m.get("specialist") or {}).get("work_id")) for m in messages] == [
            ("Pedido livre\n  Sem modelo predefinido.", "review", None),
            ("Continue sem modelo.", "review", None),
            ("Revisar . com NULL.", "review", "audit"),
            ("Antes\n\nDepois", "second", None),
            ("De volta ao chat comum.", None, None),
        ]


def test_project_switch_ignores_late_specialists_and_keeps_distinct_origins(tmp_path, monkeypatch):
    source = _catalog(tmp_path)
    other = _catalog(tmp_path / "outra", "late", "Não exibir")
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        _catalog(gateway.settings.project)
        store = gateway.store
        first = store.projects.create(owner, "Projeto anterior", workspace=str(other.parent), specialists_folder=other.name)
        second = store.projects.create(owner, "Projeto atual", specialists_folder="catálogo")
        previous = store.web_create(owner, "Primeira", project_id=first["id"])["id"]
        current = store.web_create(owner, "Segunda", project_id=second["id"])["id"]
        run_browser_check(tmp_path, url, cookies, r"""
    const field = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(field(name) + '.click()');
    const input = field('chat-input');
    const open = field('specialist-open');
    const menu = field('chat-skill-panel');
    const profile = open + '.querySelector("img")';
    const ready = open + '?.matches(":enabled:not([hidden])") && !' + field('chat-send') + '.disabled';
    const type = async text => {
        await evaluate(input + '.focus(); ' + input + '.select()');
        await command('Input.insertText', {text});
    };
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: '(' + (() => {
        const original = window.fetch;
        window.fetch = async (path, options) => {
            const response = await original(path, options);
            if (path === '/api/specialists?project_id=__FIRST__') {
                await new Promise(resolve => { window.releasePrevious = resolve; });
                window.released = true;
            }
            return response;
        };
    }).toString() + ')()'});
    await command('Page.navigate', {url:base + '/?section=conversas&conversation=__PREVIOUS__'});
    await waitFor(ready + ' && window.releasePrevious && ' + field('chat-title') + '.textContent === "Primeira"',
        'O catálogo do projeto anterior não foi solicitado.');
    await type('@');
    await waitFor(field('chat-skill-feedback') + '.textContent.includes("Consultando especialistas")', 'O @ não está em consulta.');
    await evaluate('[...document.querySelectorAll("[data-chat-thread]")].find(button => '
        + 'button.querySelector("[data-chat-thread-title]").textContent === "Segunda").click()');
    await waitFor(ready + ' && ' + field('chat-title') + '.textContent === "Segunda"', 'O segundo projeto não abriu.');
    await type('Pedido\n@rev');
    await waitFor(menu + '.textContent.includes("Revisão técnica · Projeto") && '
        + menu + '.textContent.includes("Revisão técnica · Global")', 'O @ não distinguiu os homônimos.');
    await evaluate('window.releasePrevious()');
    await waitFor('window.released', 'O primeiro catálogo não foi liberado.');
    await type('@');
    await waitFor(`${input}.value === '@' && ${menu}.textContent.includes("Revisão técnica · Projeto")`,
        'A resposta atrasada substituiu o catálogo ativo.');
    if (await evaluate(menu + '.textContent.includes("Não exibir")')) throw Error('O @ misturou dois projetos.');
    await evaluate('[...document.querySelectorAll("[data-chat-specialist-option]")]'
        + '.find(option => option.textContent.includes("· Projeto")).click()');
    await waitFor(open + '.title === "Revisão técnica · Projeto" && ' + profile + '?.naturalWidth === 300 && !'
        + input + '.value && !' + field('specialist-dialog') + '.open', 'Seleção local ou retrato incorreto.');
    if (!await evaluate(profile + '.src.includes("project_id=__SECOND__")')) throw Error('O retrato usou o catálogo global.');
    await type('Primeiro');
    await click('chat-send');
    await waitFor(ready + ' && ' + field('chat-queued-preview') + '.textContent.includes("Projeto · Primeiro")', 'Falha no primeiro envio.');
    await type('Segundo');
    await click('chat-send');
    await waitFor(ready + ' && ' + field('chat-queued-items') + '.options.length === 2', 'Falha no segundo envio.');
    await click('specialist-open');
    await waitFor(field('specialist-switch') + '.getClientRects().length', 'A seleção local não se manteve.');
    await click('specialist-switch');
    await waitFor('document.querySelectorAll("[data-specialist-card=review]").length === 2', 'A galeria perdeu uma origem.');
    await evaluate('document.querySelector("[data-specialist-card=review]:not([data-specialist-project])").click()');
    await click('specialist-apply');
    await waitFor(open + '.title === "Revisão técnica · Global · audit" && ' + profile + '?.naturalWidth === 300',
        'A escolha global manteve o especialista do projeto.');
    if (await evaluate(profile + '.src.includes("project_id")')) throw Error('O retrato global usou o catálogo local.');
    await click('chat-send');
    await waitFor(ready + ' && ' + field('chat-queued-items') + '.options.length === 3', 'Falha no envio global.');
    await click('chat-new');
    await waitFor(ready + ' && ' + open + '.title === "Especialistas"', 'O chat novo herdou a seleção local.');
    await type('@');
    await waitFor(menu + '.textContent.includes("Revisão técnica")', 'Catálogo global indisponível.');
    if (await evaluate('document.querySelectorAll("[data-chat-specialist-option]").length') !== 3)
        throw Error('A conversa sem projeto recebeu um especialista local.');
""".replace("__FIRST__", first["id"]).replace("__SECOND__", second["id"]).replace("__PREVIOUS__", previous))
        queued = store.web_history(owner, current)["queued_messages"]
        assert [(item["specialist"].get("specialist_project_id"), item["specialist"]["work_id"]) for item in queued] == [
            (second["id"], None), (second["id"], None), (None, "audit")]


def test_project_queue_recovery_confirms_new_origin_even_for_same_specialist(tmp_path, monkeypatch):
    old = _catalog(tmp_path / "anterior")
    new = _catalog(tmp_path / "novo")
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [], "enabled": True, "revision": catalog.settings()["revision"]})
        store = gateway.store
        project = store.projects.create(owner, "Pesquisa", workspace=str(old.parent), specialists_folder=old.name)
        conversation = store.web_create(owner, "Revisão", project_id=project["id"])["id"]
        message = store.web_submit(owner, conversation, uuid4().hex, "Revisar", specialist_id="review",
                                   specialist_project_id=project["id"],
                                   resolve_specialist=lambda person, work, context: catalog.resolve(person, work, context).metadata())
        store.projects.update(owner, project["id"], revision=project["revision"], changes={"workspace": str(new.parent)})
        run_browser_check(tmp_path, url, cookies, r"""
    const field = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(field(name) + '.click()');
    const input = field('chat-input');
    const ready = field('chat-queued-menu') + '?.matches(":enabled") && !' + field('chat-queued') + '.hidden';
    const edit = async () => {
        await click('chat-queued-menu');
        await click('chat-queue-action="edit"');
        await waitFor(field('specialist-recover') + '.getClientRects().length && '
            + field('specialist-recover-description') + '.textContent.includes("pasta atual")',
            'Mudança de diretório não foi informada antes da retirada da fila.');
    };
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(ready + ' && ' + field('specialist-open') + '.matches(":enabled:not([hidden])")', 'A fila não abriu.');
    await evaluate(input + '.focus()');
    await command('Input.insertText', {text:'@rev'});
    await waitFor(field('chat-specialist-option') + '?.textContent.includes("Projeto")', 'A menção perdeu o projeto.');
    await click('chat-specialist-option');
    await edit();
    await click('specialist-close');
    await waitFor(ready + ' && !' + input + '.value', 'Cancelar alterou a fila ou o rascunho.');
    await edit();
    await click('specialist-apply');
    await waitFor(field('chat-queued') + '.hidden && ' + input + '.value === "Revisar" && !' + input + '.readOnly',
        'A confirmação não devolveu o pedido ao compositor.');
    await click('chat-send');
    await waitFor(ready + ' && !' + input + '.value', 'Não foi possível reenviar a mensagem com o contexto atual.');
""")
        revised, = store.web_history(owner, conversation)["queued_messages"]
        assert revised["id"] != message["id"]
        assert revised["specialist"]["specialist_project_id"] == project["id"]
        assert not revised.get("specialist_context_changed")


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
    const gallery = field('chat-specialist-option="1"');
    await waitFor(gallery + '?.textContent.includes("Ver galeria e categorias")', 'A menção não ofereceu a galeria.');
    await evaluate(gallery + '.click()');
    await waitFor(field('specialist-card') + '?.getClientRects().length', 'A galeria não abriu pela menção.');
    await evaluate(field('specialist-card') + '.click()');
    await waitFor(button + '.title === "Revisão técnica" && !' + field('specialist-dialog') + '.open && !' + input + '.value',
        'A galeria aberta pelo @ não selecionou diretamente o especialista sem trabalho.');
""")


@pytest.mark.parametrize("work_id, local", [("audit", False), (None, False), (None, True)])
def test_participant_filter_and_message_avatar_without_thread_badges(tmp_path, monkeypatch, work_id, local):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        logo = root / "etc/ID Visual/logo_small.png"
        logo.parent.mkdir(parents=True)
        Image.new("RGB", (60, 36), "purple").save(logo)
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        catalog.save({"roots": [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        store = gateway.store
        store.web_create(owner, "Outra conversa")
        _catalog(gateway.settings.project)
        project = store.projects.create(owner, "Pesquisa", icon=6, specialists_folder="catálogo")
        conversation = store.web_create(owner, "Revisão", project_id=project["id"])["id"]
        store.web_submit(owner, conversation, uuid4().hex, "Revisar", specialist_id="review", work_id=work_id,
                         specialist_project_id=project["id"] if local else None,
                         resolve_specialist=lambda person, work, context=None: catalog.resolve(person, work, context).metadata())

        def record_reply(turn, reply):
            inbox = store.next_input("web:" + conversation, 0)["id"]
            execution = store.reserve("web:" + conversation, 0, inbox, 30)
            store.bind(execution, "epoch", "thread", turn)
            store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
            store.save_terminal_output(execution, "completed", reply, "item-" + turn, "text", False)

        record_reply("specialist", "Mais informações?")
        store.web_submit(owner, conversation, uuid4().hex, "Continue em conversa comum")
        record_reply("agent", "Resposta do Shikigami.")
        run_browser_check(tmp_path, url, cookies, r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride', {width, height:720, deviceScaleFactor:1, mobile:false});
    await resize(1280);
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor('document.querySelector("[data-specialist-filter]")?.options.length === 4'
        + ' && document.querySelector(".chat-message-assistant .specialist-portrait img")?.naturalWidth === 300',
        'A autoria e o retrato da resposta devem continuar disponíveis.');
    const avatarsFit = `(() => {
        const user = document.querySelector('article.chat-message-user .chat-message-avatar');
        const logo = document.querySelector('article.chat-message-assistant .chat-message-avatar > img');
        const photo = document.querySelector('article.chat-message-assistant .specialist-portrait img');
        const userBox = user.getBoundingClientRect();
        const corner = getComputedStyle(user).borderTopLeftRadius;
        return logo?.naturalWidth === 60 && logo.naturalHeight === 36 && photo?.naturalWidth === 300
            && [logo, photo].every(img => {
                const avatar = img.closest('.chat-message-avatar');
                const style = getComputedStyle(avatar);
                const box = avatar.getBoundingClientRect();
                const image = img.getBoundingClientRect();
                return box.width === userBox.width && box.height === userBox.height
                    && style.borderTopLeftRadius === corner && style.overflow === 'hidden' && style.borderTopWidth === '0px'
                    && getComputedStyle(img).objectFit === 'cover'
                    && ['left', 'top', 'width', 'height'].every(key => Math.abs(box[key] - image[key]) < 0.1);
            });
    })()`;
    await waitFor(avatarsFit, 'O logo e a foto devem preencher o bloco no desktop com os mesmos cantos de Você.');
    await resize(320);
    await waitFor(`innerWidth === 320 && ${avatarsFit}`, 'O formato e o preenchimento devem ser iguais no celular.');
    await resize(1280);
    const project = __SOURCE__;
    const image = await evaluate('document.querySelector(".chat-message-assistant .specialist-portrait img").src');
    if (new URL(image).searchParams.get('project_id') !== project) throw Error('O retrato usou outra origem.');
    for (const selector of ['.chat-message-user', '.chat-message-assistant']) {
        const byline = await evaluate('document.querySelector("' + selector + ' .chat-message-meta strong").textContent');
        if (!byline.includes('Revisão técnica · ' + (project ? 'Projeto' : 'Global')) || /\b(null|undefined)\b/.test(byline))
            throw Error('A identificação do participante apresentou um trabalho inválido.');
    }
    if (await evaluate('document.querySelector(".specialist-continue, [data-specialist-overlay], [data-specialist-header], '
        + '.chat-thread-avatar .specialist-portrait, .chat-conversation-header .specialist-portrait") !== null'))
        throw Error('A conversa recebeu sobreícone ou ação de continuação.');
    if (!await evaluate('document.querySelector("[data-chat-thread-project-icon] [data-project-icon]")?.dataset.projectIcon === "6"'))
        throw Error('O ícone do projeto desapareceu.');
    const option = await evaluate('document.querySelector("[data-specialist-filter]").options[3].textContent');
    if (!option.includes(project ? 'Projeto Pesquisa' : 'Global')) throw Error('O filtro não identifica a origem.');
    await evaluate('(() => {const e=document.querySelector("[data-specialist-filter]"); e.selectedIndex=3; e.dispatchEvent(new Event("change"));})()');
    await waitFor('document.querySelectorAll("[data-chat-thread]").length === 1', 'O filtro não restringiu a lista.');
    if (await evaluate('document.querySelector("[data-specialist-open]").hasAttribute("data-specialist-selected")'))
        throw Error('A autoria antiga não deve selecionar um destinatário automaticamente.');
""".replace("__SOURCE__", json.dumps(project["id"] if local else None)))


@pytest.mark.parametrize("work_id, local", [("audit", False), (None, False), ("audit", True)])
def test_specialist_goal_uses_explicit_target_without_sending_the_draft(tmp_path, monkeypatch, work_id, local):
    source = _catalog(tmp_path)
    root = tmp_path / "instancia"
    admissions = []
    monkeypatch.setattr(WebConversationGoals, "available", lambda _: True)

    def admit(owner, conversation, action, objective, expected, confirm, *, resolve_options, specialist, expected_project=None):
        admissions.append((action, objective, confirm, specialist, expected_project))
        return {"pending": False, "specialist": specialist, "goal": {"objective": objective, "status": "active"}}

    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        catalog = SpecialistCatalog(root)
        project = None
        if local:
            _catalog(gateway.settings.project)
            created = gateway.store.projects.create(owner, "Projeto da meta", specialists_folder="catálogo")
            project = gateway.store.projects.context(owner, created["id"], gateway.settings)
        catalog.save({"roots": [] if local else [str(source)], "enabled": True, "revision": catalog.settings()["revision"]})
        conversation = gateway.store.web_create(owner, "Verificação", project_id=project["id"] if project else None)["id"]
        monkeypatch.setattr(gateway, "web_goal_admit", admit)
        run_browser_check(tmp_path, url, cookies, r"""
    const item = name => "document.querySelector('[data-" + name + "]')";
    const click = name => evaluate(item(name) + '.click()');
    const workId = __WORK_ID__;
    await command('Page.navigate', {url: base + '/?section=conversas'});
    await waitFor(item('specialist-open') + '?.matches(":enabled:not([hidden])") && ' + item('chat-title') + '.textContent === "Verificação"',
        'A conversa de teste não abriu.');
    const button = item('specialist-open');
    await waitFor('!' + button + '.textContent.trim() && ' + button + '.title === "Especialistas" && '
        + button + '.offsetWidth === ' + item('chat-planning-toggle') + '.offsetWidth',
        'O botão de especialistas deve ter o mesmo formato dos outros ícones.');
    if (!workId) {
        await evaluate(item('chat-input') + '.focus()');
        await command('Input.insertText', {text:'Pedido separado da meta.'});
    }
    await click('specialist-open');
    await waitFor(item('specialist-card') + '?.getClientRects().length', 'O catálogo não abriu.');
    await click('specialist-card');
    await click(workId ? 'specialist-apply' : 'specialist-without-work');
    await waitFor(button + '.querySelector("img")?.naturalWidth === 300 && !' + button + '.textContent.trim() && '
        + button + '.title.includes("Revisão técnica") && ' + button + '.getAttribute("aria-label") === ' + button + '.title',
        'A seleção deve mostrar somente o retrato e manter o nome na dica e no leitor de tela.');
    await click('chat-goal-open');
    await waitFor(item('chat-goal-save') + '.matches(":enabled")', 'A meta não está disponível.');
    await evaluate(item('chat-goal-input') + '.value = "Rever os pedidos"');
    await click('chat-goal-save');
    await waitFor(item('chat-goal-specialist') + '.textContent.includes("Revisão técnica") && !' + item('chat-goal-confirm') + '.hidden',
        'A confirmação não identificou o responsável.');
    if (/\b(null|undefined)\b/.test(await evaluate(item('chat-goal-specialist') + '.textContent')))
        throw Error('A confirmação da meta exibiu um trabalho inválido.');
    await click('chat-goal-confirm-submit');
    const expectedDraft = workId ? 'Revisar . com NULL.' : 'Pedido separado da meta.';
    await waitFor(item('chat-goal-status') + '.textContent === "Ativa" && ' + item('specialist-open')
        + '.hasAttribute("data-specialist-selected") && ' + item('chat-input') + '.value === ' + JSON.stringify(expectedDraft),
        'A meta perdeu o rascunho ou a seleção do especialista.');
""".replace("__WORK_ID__", json.dumps(work_id)))
        assert admissions == [("start", "Rever os pedidos", True, catalog.resolve("review", work_id, project).metadata(), project)]
        assert gateway.store.web_history(owner, conversation)["messages"] == []
