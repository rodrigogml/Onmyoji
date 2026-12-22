"""Exercita a configuração e a manutenção de memórias pelo navegador."""
from __future__ import annotations

import json
from pathlib import Path

from onmyoji_daemon.mcp.configuration import McpConfiguration
from tests.test_web_mcp_memory_http import memory_panel
from tests.web_admin_http import new_browser, sign_in
from tests.web_chromium import run_browser_check


def test_memory_settings_and_catalog_browser(tmp_path: Path, monkeypatch) -> None:
    with memory_panel(tmp_path, monkeypatch) as (url, process, memory):
        for number in range(20):
            memory.invoke("learn_instruction", {
                "applies_when": f"Ao conferir a remessa {number:02d} no almoxarifado.",
                "instruction": "Compare o lote com a nota de entrega antes de liberar a remessa.",
                "keywords": ["remessa", "estoque", "entrega"], "confirm": True,
            })
        orchid = memory.invoke("learn_instruction", {
            "applies_when": "Quando conferir o inventário de Orquídea.",
            "instruction": "Compare o inventário com as plantas disponíveis na estufa central.",
            "keywords": ["estufa, central", "inventário", "botânica"], "confirm": True,
        })["instruction"]
        browser, cookies = new_browser()
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, f"const id = {json.dumps(orchid['id'])};\n" + r"""
            const select = css => `document.querySelector(${JSON.stringify(css)})`;
            const click = css => evaluate(`${select(css)}.click()`);
            const focus = css => evaluate(`${select(css)}.focus()`);
            const change = (css, value) => evaluate(`(() => {
                const field = ${select(css)};
                field.value = ${JSON.stringify(value)};
                field.dispatchEvent(new Event('input', {bubbles: true}));
                field.dispatchEvent(new Event('change', {bubbles: true}));
            })()`);
            const writeFromAnotherEditor = instruction => evaluate(`(async () => {
                const csrf = ${select('[data-memory-csrf]')}.dataset.memoryCsrf;
                const operation = async form => {
                    const reply = await fetch('/?section=mcp-memory&api=memory', {
                        method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
                        body: JSON.stringify({csrf, id: ${JSON.stringify(id)}, ...form}),
                    });
                    const result = await reply.json();
                    if (!result.ok) throw Error('Operação concorrente falhou: ' + result.code);
                    return result.data;
                };
                const current = await operation({action: 'get'});
                await operation({action: 'revise', revision: current.revision, ...current.instruction,
                    instruction: ${JSON.stringify(instruction)}});
            })()`);
            const press = async (key, windowsVirtualKeyCode) => {
                const event = {key, code: key, windowsVirtualKeyCode};
                await command('Input.dispatchKeyEvent', {type: 'keyDown', ...event, text: key === 'Enter' ? '\r' : ''});
                await command('Input.dispatchKeyEvent', {type: 'keyUp', ...event});
            };
            const visible = css => `${select(css)}?.checkVisibility()`;
            const row = `#memory-table [data-memory-open="${id}"]`;
            const rowCount = "document.querySelectorAll('#memory-table [data-memory-open]').length";
            const search = '#memory-query';
            const settings = '#memory-tab-configuracoes';
            const catalog = '#memory-tab-memorias';
            const entry = '#memory-dialog[open]';
            const discard = '#portal-discard-changes[open]';

            await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 850, deviceScaleFactor: 1, mobile: false});
            await command('Page.navigate', {url: base + '/?menu=settings&section=anexos'});
            const menu = 'a[href="?section=mcp-memory"]';
            await waitFor(`document.readyState === 'complete' && ${select(menu)}?.closest('.navigation-group')
                ?.querySelector('p')?.textContent.trim() === 'MCP: Ferramentas'`, 'Memória deve aparecer no grupo MCP: Ferramentas.');
            await click(menu);
            await waitFor(`${visible(settings)} && ${select('#memory-max-results')}?.value === '50'`, 'A aba padrão deve carregar o limite vigente.');
            if (await evaluate(`${select('#memory-enabled')}.checked`)) throw Error('O MCP deve iniciar inativo.');
            await waitFor(`${select('#memory-vector-status')}.textContent.includes('setup') &&
                ${select('#memory-hybrid')}.disabled && !${select('#memory-hybrid')}.checked`,
                'A busca híbrida requer a instalação explícita do modelo local.');
            await click('#memory-enabled');
            await change('#memory-max-results', '7');
            await click('#memory-save-settings');
            const settingsSaved = `${select('#memory-settings-status')}?.innerText.includes('Configuração salva.')`;
            const savedState = select('#memory-enabled-state');
            await waitFor(`${settingsSaved} && ${savedState}.innerText === 'Ativo'`, 'A configuração deve salvar o MCP ativo.');
            await click('#memory-enabled');
            await click('#memory-save-settings');
            await waitFor(`${settingsSaved} && ${savedState}.innerText === 'Inativo'`, 'A configuração deve salvar o MCP inativo.');

            await click(catalog);
            await waitFor(`location.search.includes('tab=memorias') && ${rowCount} === 20`,
                'A aba Memórias deve carregar vinte itens com o MCP inativo.');
            await click('#memory-next');
            await waitFor(`${visible(row)} && ${rowCount} === 1`,
                'A segunda página deve mostrar o último item.');
            await change(search, 'orquidea');
            await focus(search);
            await press('Enter', 13);
            await waitFor(`${visible(row)} && ${select('#memory-results-status')}.textContent.includes('de 1 memória')
                && ${select('#memory-previous')}.disabled`, 'Enter deve buscar com acento ignorado e voltar à primeira página.');
            if (await evaluate("location.search.includes('orquidea')")) throw Error('O termo da busca foi parar na URL.');

            await evaluate('history.back()');
            await waitFor(`${select(settings)}.getAttribute('aria-selected') === 'true' && !${visible(search)}`,
                'Voltar deve restaurar a aba Configurações.');
            await evaluate('history.forward()');
            await waitFor(`${select(catalog)}.getAttribute('aria-selected') === 'true' && ${visible(row)} && ${select(search)}.value === 'orquidea'`,
                'Avançar deve voltar ao catálogo preservando a busca.');

            for (const width of [320, 390]) {
                await command('Emulation.setDeviceMetricsOverride', {width, height: 820, deviceScaleFactor: 1, mobile: false});
                for (const tab of [settings, catalog]) {
                    await click(tab);
                    const cleanJoin = await evaluate(`(() => {
                        const tab = ${select(tab)};
                        const wrapper = document.getElementById(tab.getAttribute('aria-controls'));
                        const panel = wrapper.querySelector('.content-panel');
                        const tabs = tab.parentElement.getBoundingClientRect();
                        const card = panel.getBoundingClientRect();
                        return getComputedStyle(wrapper).borderBlockStartWidth === '0px'
                            && parseFloat(getComputedStyle(panel).borderTopLeftRadius) > 0
                            && tab.getBoundingClientRect().right <= card.right
                            && Math.abs(tabs.bottom - card.top) <= 1
                            && document.documentElement.scrollWidth <= innerWidth;
                    })()`);
                    if (!cleanJoin) throw Error(`A junção da aba ${tab} excede o painel em ${width}px.`);
                }
            }
            await focus(row);
            if (!await evaluate(`document.activeElement === ${select(row)}`)) throw Error('Ver instrução deve aceitar foco.');
            await press('Enter', 13);
            await waitFor(`${visible(entry)} && ${select(entry)}?.innerText.includes('estufa central')`, 'A ação deve abrir a instrução completa.');
            if (!await evaluate(`(() => {
                const rect = ${select(entry)}.getBoundingClientRect();
                return rect.left >= 0 && rect.right <= innerWidth && document.documentElement.scrollWidth <= innerWidth;
            })()`)) throw Error('A interface excede a largura móvel.');
            await click('#memory-edit');
            await change('#memory-instruction', 'Rascunho de instrução que não deve ser salvo.');
            await press('Escape', 27);
            await waitFor(visible(discard), 'Escape deve confirmar o descarte do rascunho.');
            await click(`${discard} [value="keep"]`);
            await waitFor(`!${select(discard)} && ${select('#memory-instruction')}.value.includes('Rascunho')`, 'Continuar editando deve preservar o rascunho.');
            await press('Escape', 27);
            await waitFor(`${visible(discard)} && ${visible(entry)}`, 'O segundo Escape deve manter o editor e confirmar o descarte.');
            await click(`${discard} [value="discard"]`);
            await waitFor(`!${select(entry)} && document.activeElement === ${select(row)}`, 'Descartar deve fechar a edição e devolver o foco à linha.');

            await click(row);
            await waitFor(`${visible('#memory-edit')} && ${select(entry)}.innerText.includes('estufa central')`, 'Reabrir deve carregar o conteúdo salvo.');
            await click('#memory-edit');
            await change('#memory-instruction', 'Registre o inventário atualizado antes de liberar a estufa central.');
            await writeFromAnotherEditor('Uma atualização concorrente mudou o inventário da estufa.');
            await click('#memory-save');
            await waitFor(`${visible('#memory-load-current')} && ${select('#memory-instruction')}.value.includes('inventário atualizado')`,
                'O conflito deve preservar os campos digitados e oferecer a versão atual.');
            await click('#memory-load-current');
            await waitFor(`${visible('#memory-review-current')} && ${select('#memory-current-version')}.innerText.includes('atualização concorrente')`,
                'A revisão deve apresentar o conteúdo salvo por outra edição.');
            await click('#memory-review-current');
            await click('#memory-save');
            await waitFor(`!${select(entry)} && ${select(search)}.value === 'orquidea' &&
                ${select('#memory-table')}.innerText.includes('inventário atualizado') && document.activeElement === ${select(row)}`,
                'Salvar deve atualizar a linha, preservar a busca e devolver o foco.');

            await click(row);
            await waitFor(visible('#memory-edit'), 'A memória deve continuar disponível na busca.');
            await click('#memory-edit');
            if (!await evaluate(`${select('#memory-keywords')}.value.split('\\n').includes('estufa, central')`)) {
                throw Error('Editar apenas a instrução alterou uma palavra-chave que contém vírgula.');
            }
            await change('#memory-applies-when', 'Quando conferir o inventário de lírios.');
            await click('#memory-save');
            await waitFor(`!${select(entry)} && !${select(row)} && ${select(search)}.value === 'orquidea' &&
                ${select('#memory-results-status')}.innerText.includes('não aparece')`,
                'A edição que sai da busca deve preservar o filtro e explicar a ausência.');
            await click('#memory-clear-search');
            await waitFor(`${select(search)}.value === '' && ${rowCount} === 20`,
                'Limpar deve restaurar a primeira página do catálogo.');

            await click('#memory-next');
            await waitFor(visible(row), 'O registro renomeado deve estar na segunda página do catálogo.');
            await click(row);
            await waitFor(visible('#memory-delete'), 'O detalhe deve oferecer excluir.');
            await click('#memory-delete');
            await waitFor(visible('#memory-confirm-delete'), 'A exclusão exige confirmação explícita.');
            await click('#memory-cancel-delete');
            await waitFor(visible('#memory-delete'), 'Cancelar a exclusão deve preservar o detalhe.');
            await click('#memory-delete');
            await click('#memory-confirm-delete');
            await waitFor(`!${select(entry)} && !${select(row)} && ${rowCount} === 20`,
                'Excluir o último item da página deve retornar à página anterior.');

            await click(settings);
            await waitFor(`${select('#memory-max-results')}?.value === '7' && !${select('#memory-enabled')}.checked`,
                'A configuração gravada deve ser restaurada depois de navegar.');
        """)

    saved = McpConfiguration(tmp_path).memory()
    assert len(saved.pop("learning_epoch")) == 32
    assert saved == {"schema_version": 1, "enabled": False, "max_results": 7}
    assert memory.invoke("list_instructions", {})["total"] == 20


def test_memory_create_disable_and_restore_in_catalog(tmp_path, monkeypatch):
    with memory_panel(tmp_path, monkeypatch) as (url, server, memory):
        browser, cookies = new_browser()
        sign_in(browser, url, server=server)
        run_browser_check(tmp_path, url, cookies, r"""
            const el = css => 'document.querySelector(' + JSON.stringify(css) + ')';
            const click = css => evaluate(el(css) + '.click()');
            const type = (css, text) => evaluate(`(() => {
                const field = ${el(css)};
                field.value = ${JSON.stringify(text)};
                field.dispatchEvent(new Event('input',{bubbles:true}));
            })()`);
            await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,deviceScaleFactor:1,mobile:false});
            await command('Page.navigate', {url:base + '/?section=mcp-memory&tab=memorias'});
            await waitFor(el('#memory-create') + '?.disabled === false', 'A criação não ficou disponível.');
            await click('#memory-create');
            await type('#memory-applies-when','Quando conferir mercadorias.');
            await type('#memory-instruction','Compare o total com o comprovante.');
            await type('#memory-keywords','comprovante\nmercadoria\ntotal');
            await click('#memory-save');
            const open = '#memory-table [data-memory-open]';
            const meta = el('#memory-table [data-memory-meta]');
            const ready = el('#memory-catalog') + ".getAttribute('aria-busy') === 'false'";
            await waitFor(meta + "?.innerText.includes('Ativa') && " + ready, 'A memória não foi criada.');
            await click(open);
            await waitFor(el('#memory-revoke') + '?.checkVisibility()', 'Faltou desativar.');
            await click('#memory-revoke');
            await click('#memory-version-confirm');
            await waitFor(meta + "?.innerText.includes('Desativada') && " + ready, 'A regra ainda está ativa.');
            await click(open);
            await waitFor(el('#memory-history') + '?.checkVisibility()', 'Histórico ausente.');
            await click('#memory-history');
            await waitFor("document.querySelectorAll('#memory-history-list summary').length === 2", 'Faltou uma versão.');
            await click('#memory-history-list details:nth-child(2) summary');
            await click('[data-restore="1"]');
            if (!await evaluate("document.documentElement.scrollWidth <= innerWidth && " +
                el('#memory-dialog') + ".getBoundingClientRect().right <= innerWidth")) throw Error('Histórico fora da tela.');
            await click('#memory-version-confirm');
            await waitFor(meta + "?.innerText.includes('Ativa') && " + meta + ".innerText.includes('v3') && " + ready,
                'A restauração não preservou a sequência do histórico.');
        """)
        item, = memory.invoke("list_instructions", {})["instructions"]
        assert [row["operation"] for row in memory.store.history(item["id"])] == ["restore", "revoke", "create"]
