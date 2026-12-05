"""Verifica a árvore e a exposição de campos de um KDBX descartável no Chromium."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_web_keepass_access_http import gateway_events
from tests.test_web_keepass_http import SETTINGS_PASSWORD, keepass_panel
from tests.test_web_keepass_vault_http import CUSTOM_VALUE, ENTRY_PASSWORD, LEGACY_TOTP_SEED, PROFILE, TOTP_SEED, USERNAME, vault_panel
from tests.web_admin_http import new_browser, sign_in
from tests.web_chromium import run_browser_check


VAULT_SCENARIO = r"""
    const portal = '#portal-view';
    const vault = '#keepass-vault';
    const unlock = '#keepass-unlock-form';
    const picker = '#keepass-open-form';
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const visible = selector => 'Boolean(' + node(selector) + '?.getClientRects().length)';
    const click = selector => evaluate(node(selector) + '.click()');
    const action = (name, id) => vault + ' [data-vault-action="' + name + '"]' +
        (id ? '[data-vault-id="' + id + '"]' : '');
    const body = form => 'button[type="submit"][form="' + form.slice(1) + '"]';
    const entries = vault + ' [data-vault-entries]';
    const contents = vault + ' [data-vault-contents]';
    const tree = vault + ' [data-vault-tree]';
    const breadcrumb = vault + ' [data-vault-breadcrumb]';
    const search = vault + ' form[data-vault-search] input[name="query"]';
    const details = vault + ' dialog[data-vault-detail]';
    const detailStatus = details + ' [data-vault-detail-status]';
    const title = details + ' [data-vault-entry-title]';
    const password = details + ' [data-vault-password]';
    const code = details + ' [data-vault-totp]';
    const assertNoSecret = async () => {
        const secrets = [FIXTURE.password, FIXTURE.custom, FIXTURE.seed, FIXTURE.legacySeed];
        if (await evaluate(JSON.stringify(secrets) + '.some(value => ' + node(vault) + '.outerHTML.includes(value))')) {
            throw new Error('Um valor protegido apareceu no DOM sem revelação.');
        }
    };
    const assertCopied = (expected, message) => waitFor('window.fixtureClipboard === ' + JSON.stringify(expected), message);
    const assertCatalogLocal = async () => {
        const requests = await evaluate('window.fixtureVaultRequests');
        if (requests.some(({action}) => ['keepass-vault:catalog', 'keepass-vault:browse', 'keepass-vault:search'].includes(action))) {
            throw new Error('A navegação ou busca voltou a consultar o servidor.');
        }
        return requests;
    };
    const assertIconButton = async selector => {
        if (!await evaluate(`(() => {
            const button = ${node(selector)};
            return Boolean(button?.querySelector('svg') && button.getAttribute('aria-label')?.trim()
                && [...button.childNodes].every(child => child.nodeType !== Node.TEXT_NODE || !child.textContent.trim()));
        })()`)) throw new Error('O atalho precisa de ícone e nome acessível: ' + selector);
    };

    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=keepass-access'});
    await waitFor(visible(unlock) + ' && Boolean(' + node('[data-portal-section-loading]') + ')',
        'A ferramenta não pediu senha.');
    await evaluate(`(() => {
        Object.defineProperty(navigator, 'clipboard', {value: {
            writeText: async value => { window.fixtureClipboard = value; },
            write: async items => { window.fixtureClipboard = await (await items[0].getType('text/plain')).text(); },
        }});
        window.fixtureTotpReplies = 0;
        window.fixtureVaultRequests = [];
        const realFetch = window.fetch.bind(window);
        window.fetch = async (url, options) => {
            const action = options?.body?.get?.('action');
            if (action?.startsWith('keepass-vault:')) {
                window.fixtureVaultRequests.push({action, field: options.body.get('field')});
            }
            if (action === 'keepass-vault:details') await new Promise(resolve => setTimeout(resolve, 550));
            const response = await realFetch(url, options);
            if (!response.ok || action !== 'keepass-vault:reveal' || options.body.get('field') !== 'totp') return response;
            const reply = await response.json();
            // A validade real já é testada por HTTP. O navegador usa uma janela estável para testar o temporizador.
            const expired = ++window.fixtureTotpReplies === 1;
            if (expired) reply.data.value = 'código vencido de teste';
            reply.serverTime = reply.data.expiresAt - (expired ? 0 : 30);
            reply.serverTimeMs = reply.serverTime * 1000;
            return new Response(JSON.stringify(reply), {status: response.status, headers: response.headers});
        };
    })()`);
    await evaluate(node(unlock + ' [data-portal-secret="password"]') + '.value = ' + JSON.stringify(FIXTURE.unlock));
    await click(body(unlock));
    await waitFor(visible(picker), 'O desbloqueio não mostrou o seletor.');
    await evaluate(node(picker + ' select[name=name]') + '.value = ' + JSON.stringify(FIXTURE.profile));
    await click(body(picker));
    await waitFor(visible(action('tree', FIXTURE.parent)), 'Abrir cofre não mostrou a árvore.');
    const grant = await evaluate(node(portal) + '.dataset.keepassGrant');
    await assertNoSecret();

    await click(action('tree', FIXTURE.parent));
    await waitFor(visible(action('tree', FIXTURE.allowed)), 'A subpasta autorizada não apareceu.');
    if (await evaluate(node(vault) + '.textContent.includes("Serviços Privados")')) {
        throw new Error('A árvore expôs uma pasta fora do perfil.');
    }
    await click(action('tree', FIXTURE.allowed));
    await waitFor(visible(action('entry', FIXTURE.first)), 'A entrada não apareceu na pasta.');
    if (await evaluate(node(vault) + '.hasAttribute("data-keepass-vault-initial")')) {
        throw new Error('O catálogo inicial não foi consumido pela ferramenta.');
    }
    await assertCatalogLocal();
    for (const selector of [action('copy-group'), action('copy-path', FIXTURE.first), action('row-copy-username', FIXTURE.first),
        action('row-copy-password', FIXTURE.first), action('row-copy-totp', FIXTURE.first), action('entry', FIXTURE.first)]) {
        await assertIconButton(selector);
    }
    if (!await evaluate(node(action('copy-group')) + '.closest("[data-vault-breadcrumb]") !== null')) {
        throw new Error('Copiar o caminho da pasta deve ficar junto ao caminho exibido.');
    }
    if (!await evaluate(node(action('copy-path', FIXTURE.first)) + '.parentElement.textContent.includes("Equipe/Serviços/Principal")')) {
        throw new Error('Copiar o caminho da entrada deve ficar junto ao caminho exibido.');
    }
    await click(action('copy-group'));
    await assertCopied('Equipe/Serviços', 'O botão da pasta não enviou o caminho ao clipboard.');
    await click(action('copy-path', FIXTURE.first));
    await assertCopied('Equipe/Serviços/Principal', 'O caminho de exibição ambíguo não foi copiado.');
    await click(action('row-copy-username', FIXTURE.first));
    await assertCopied(FIXTURE.username, 'O atalho da linha não copiou o usuário.');
    const copyPassword = action('row-copy-password', FIXTURE.first);
    await evaluate(node(copyPassword) + '.focus()');
    await click(copyPassword);
    await assertCopied(FIXTURE.password, 'O atalho da linha não copiou a senha.');
    if (await evaluate('document.activeElement !== ' + node(copyPassword))) {
        throw new Error('Copiar pela linha removeu o foco do botão.');
    }
    await evaluate('window.fixtureClipboard = ""');
    await click(action('row-copy-totp', FIXTURE.first));
    await waitFor('/^[0-9]{8}$/.test(window.fixtureClipboard)', 'O atalho da linha não copiou o TOTP.');
    if (await evaluate('window.fixtureTotpReplies') !== 2) {
        throw new Error('A cópia não substituiu a primeira resposta TOTP vencida por uma segunda resposta.');
    }
    if (await evaluate(node(details) + '.open')) throw new Error('Os atalhos da linha abriram os detalhes.');
    await assertNoSecret();

    const rowEye = action('entry', FIXTURE.first);
    const readLayout = () => evaluate(`(() => {
        const panel = ${node(vault)}.getBoundingClientRect();
        const list = ${node(entries)}.getBoundingClientRect();
        const modal = ${node(details)};
        return {panelHeight: panel.height, listWidth: list.width, listTop: list.top,
            modalPosition: getComputedStyle(modal).position, modalHeight: modal.getBoundingClientRect().height,
            innerWidth, scrollY};
    })()`);
    const beforeDetails = await readLayout();
    await evaluate(node(rowEye) + '.focus()');
    await click(rowEye);
    await waitFor(visible(detailStatus) + ' && ' + node(detailStatus) + '?.textContent.includes("Carregando")'
        + ' && ' + node(details + ' [data-vault-detail-body]') + '?.getAttribute("aria-busy") === "true"',
        'O carregamento dos detalhes não apareceu dentro do modal.');
    await waitFor(visible(details) + ' && ' + node(details + ' [data-vault-username]') + '?.textContent === '
        + JSON.stringify(FIXTURE.username), 'Os detalhes da entrada não apareceram no modal.');
    if (!await evaluate(node(details + ' table') + ' !== null && document.activeElement === ' + node(title))) {
        throw new Error('Os detalhes devem usar tabela e focar seu título.');
    }
    const afterDetails = await readLayout();
    if (['panelHeight', 'listTop', 'listWidth'].some(key => Math.abs(afterDetails[key] - beforeDetails[key]) > 1)) {
        throw new Error('Abrir detalhes moveu o conteúdo da página: ' + JSON.stringify({beforeDetails, afterDetails}));
    }
    if (!await evaluate(`/^•+$/.test(${node(password)}?.textContent) && /^•+$/.test(${node(code)}?.textContent)`)) {
        throw new Error('Os detalhes não exibiram senha e TOTP mascarados.');
    }
    await assertNoSecret();
    await click(action('toggle-password'));
    await waitFor(node(password) + '?.textContent === ' + JSON.stringify(FIXTURE.password), 'A senha não foi revelada pelo olho.');
    await click(action('toggle-password'));
    await waitFor(node(password) + '?.textContent !== ' + JSON.stringify(FIXTURE.password), 'A senha não foi escondida novamente.');
    await assertNoSecret();
    const custom = details + ' [data-vault-field="custom"]';
    await click(action('toggle-custom'));
    await waitFor(node(custom) + '?.textContent.includes(' + JSON.stringify(FIXTURE.custom) + ')',
        'O campo personalizado protegido não foi revelado.');
    await click(action('toggle-custom'));
    await assertNoSecret();

    await click(action('toggle-totp'));
    await waitFor(visible(code) + ' && /^[0-9]{8}$/.test(' + node(code) + '.textContent)',
        'A ação explícita não mostrou o código TOTP.');
    await evaluate('window.fixtureClipboard = ""');
    await click(action('copy-totp'));
    await waitFor('/^[0-9]{8}$/.test(window.fixtureClipboard)', 'O código TOTP não foi enviado ao clipboard.');
    await evaluate('window.fixtureNow = Date.now.bind(Date); Date.now = () => window.fixtureNow() + 60_000; true');
    await waitFor('!/^[0-9]{8}$/.test(' + node(code) + '?.textContent)',
        'O código expirado permaneceu no DOM.');
    await assertNoSecret();
    await click(action('toggle-password'));
    await waitFor(node(password) + '?.textContent === ' + JSON.stringify(FIXTURE.password), 'A senha não foi exibida novamente.');
    await click(action('close-entry'));
    await waitFor('!' + visible(details) + ' && document.activeElement === ' + node(rowEye),
        'Fechar detalhes não devolveu o foco ao atalho da entrada.');
    await assertNoSecret();

    await click(action('tree', FIXTURE.paginated));
    await waitFor(visible(action('more')) + ' && !' + visible(details),
        'Abrir outra pasta deixou os detalhes da entrada anterior.');
    await evaluate(node(action('more')) + '.focus()');
    await click(action('more'));
    await waitFor('!' + visible(action('more')) + ' && ' + node(entries) + '?.textContent.includes("Entrada 100")'
        + ' && document.activeElement.getAttribute("aria-label")?.includes("Entrada 100")',
        'A paginação local não anexou e focou a última entrada.');
    const folderSnapshot = () => evaluate(`[${node(tree)}.innerHTML, ${node(breadcrumb)}.innerHTML, ${node(entries)}.innerHTML]`);
    const beforeSearch = await folderSnapshot();
    await evaluate(`(() => {
        const input = ${node(search)};
        input.value = 'PRINCIPAL   SERVICOS equipe';
        input.form.requestSubmit();
    })()`);
    await waitFor(node(contents) + '.classList.contains("is-searching")'
        + ' && ' + visible(search) + ' && !' + visible(tree) + ' && !' + visible(breadcrumb)
        + ' && ' + visible(action('entry', FIXTURE.first)) + ' && ' + visible(action('entry', FIXTURE.duplicate)),
        'A busca local deve encontrar entradas de outra pasta pelo título e caminho e ocultar a árvore e o caminho atual.');
    await click(action('clear-search'));
    await waitFor('!' + node(contents) + '.classList.contains("is-searching") && ' + visible(tree) + ' && ' + visible(breadcrumb),
        'Limpar a busca não restaurou a navegação.');
    if (JSON.stringify(await folderSnapshot()) !== JSON.stringify(beforeSearch)) {
        throw new Error('Limpar a busca não restaurou a mesma pasta, árvore expandida e página.');
    }
    const vaultRequests = await assertCatalogLocal();
    const revealed = new Set(vaultRequests.filter(({action}) => action === 'keepass-vault:reveal').map(({field}) => field));
    if (!vaultRequests.some(({action}) => action === 'keepass-vault:details')
        || !['username', 'password', 'totp', 'custom'].every(field => revealed.has(field))) {
        throw new Error('Detalhes ou revelações deixaram de consultar o servidor.');
    }

    await click(action('tree', FIXTURE.allowed));
    await waitFor(visible(rowEye), 'Voltar à pasta anterior não restaurou suas entradas.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 740, deviceScaleFactor: 1, mobile: true});
    await waitFor('innerWidth === 320', 'O Chromium não aplicou a largura móvel.');
    if (await evaluate(node(vault) + '.scrollWidth > ' + node(vault) + '.clientWidth + 1'
        + ' || document.documentElement.scrollWidth > innerWidth + 1')) {
        throw new Error('A árvore ou os controles excederam a largura do celular.');
    }
    await click(rowEye);
    await waitFor(visible(details) + ' && /^•+$/.test(' + node(password) + '?.textContent)',
        'O modal móvel não exibiu a senha mascarada.');
    if (!await evaluate(`(() => {
        const box = ${node(details)}.getBoundingClientRect();
        const mask = document.createRange();
        mask.selectNodeContents(${node(password)});
        return box.left >= -1 && box.right <= innerWidth + 1 && mask.getClientRects().length === 1;
    })()`)) throw new Error('O modal excedeu a largura móvel ou quebrou a máscara da senha.');
    await click(action('close-entry'));
    await assertNoSecret();
    await assertCatalogLocal();
    await click(vault + ' form[data-portal-form] button[type="submit"]');
    await waitFor(visible(picker) + ' && !' + visible(vault), 'Trocar cofre não voltou ao seletor.');
    if (await evaluate(node(portal) + '.dataset.keepassGrant') !== grant) {
        throw new Error('Trocar cofre encerrou indevidamente a sessão da ferramenta.');
    }
    await evaluate('Date.now = () => window.fixtureNow() + 31 * 60_000; document.dispatchEvent(new Event("visibilitychange"));');
    await waitFor(visible(unlock), 'Depois do vencimento, a ferramenta não voltou a pedir a senha.');
"""


def test_keepass_vault_in_chromium(tmp_path: Path, vault_panel) -> None:
    root, url, _, _, vault = vault_panel
    browser, cookies = new_browser()
    sign_in(browser, url)
    fixture = dict(parent=vault.parent, allowed=vault.allowed, first=vault.first, duplicate=vault.duplicate, paginated=vault.paginated,
                   profile=PROFILE, unlock=SETTINGS_PASSWORD, username=USERNAME, password=ENTRY_PASSWORD,
                   custom=CUSTOM_VALUE, seed=TOTP_SEED, legacySeed=LEGACY_TOTP_SEED)
    run_browser_check(tmp_path, url, cookies, f"const FIXTURE = {json.dumps(fixture)};\n" + VAULT_SCENARIO)
    events = gateway_events(root)
    assert events.count("catalog") == 1
    assert not {"browse", "search"}.intersection(events)
