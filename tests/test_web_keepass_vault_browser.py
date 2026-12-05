"""Verifica a árvore e a exposição de campos de um KDBX descartável no Chromium."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_web_keepass_http import SETTINGS_PASSWORD, keepass_panel
from tests.test_web_keepass_vault_http import ENTRY_PASSWORD, PROFILE, TOTP_SEED, USERNAME, vault_panel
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
    const code = vault + ' [data-vault-totp]';
    const assertNoSecret = async () => {
        if (await evaluate('(' + node(vault) + '.outerHTML.includes(' + JSON.stringify(FIXTURE.password) + ') || '
            + node(vault) + '.outerHTML.includes(' + JSON.stringify(FIXTURE.seed) + '))')) {
            throw new Error('A senha da entrada ou a semente TOTP apareceu no DOM.');
        }
    };
    const assertCopied = (expected, message) => waitFor('window.fixtureClipboard === ' + JSON.stringify(expected), message);

    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=keepass-access'});
    await waitFor(visible(unlock) + ' && Boolean(' + node('[data-portal-section-loading]') + ')',
        'A ferramenta não pediu senha.');
    await evaluate('(() => { Object.defineProperty(navigator, "clipboard", {value: {' +
        'writeText: async value => { window.fixtureClipboard = value; },' +
        'write: async items => { window.fixtureClipboard = await (await items[0].getType("text/plain")).text(); }' +
        '}}); })()');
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
    await click(action('copy-group'));
    await assertCopied('Equipe/Serviços', 'O botão da pasta não enviou o caminho ao clipboard.');
    await click(action('copy-path', FIXTURE.first));
    await assertCopied('Equipe/Serviços/Principal', 'O caminho de exibição ambíguo não foi copiado.');
    await click(action('entry', FIXTURE.first));
    await waitFor(node(vault + ' [data-vault-username]') + '.textContent === ' + JSON.stringify(FIXTURE.username),
        'Selecionar a entrada não mostrou o usuário.');
    await click(action('copy-username'));
    await assertCopied(FIXTURE.username, 'O usuário não foi enviado ao clipboard.');
    await evaluate(node(action('copy-password')) + '.focus()');
    await click(action('copy-password'));
    await assertCopied(FIXTURE.password, 'A senha não foi enviada ao clipboard.');
    if (await evaluate('document.activeElement !== ' + node(action('copy-password')))) {
        throw new Error('Copiar a senha removeu o foco do botão.');
    }
    await assertNoSecret();

    await click(action('show-totp'));
    await waitFor(visible(code) + ' && /^[0-9]{8}$/.test(' + node(code) + '.textContent)',
        'A ação explícita não mostrou o código TOTP.');
    await evaluate('window.fixtureClipboard = ""');
    await click(action('copy-totp'));
    await waitFor('/^[0-9]{8}$/.test(window.fixtureClipboard)', 'O código TOTP não foi enviado ao clipboard.');
    await evaluate('window.fixtureNow = Date.now.bind(Date); Date.now = () => window.fixtureNow() + 60_000; true');
    await waitFor(node(code) + '.hidden && ' + node(code) + '.textContent === ""',
        'O código expirado permaneceu no DOM.');
    await assertNoSecret();

    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 740, deviceScaleFactor: 1, mobile: true});
    await waitFor('innerWidth === 320', 'O Chromium não aplicou a largura móvel.');
    if (await evaluate(node(vault) + '.scrollWidth > ' + node(vault) + '.clientWidth + 1'
        + ' || document.documentElement.scrollWidth > innerWidth + 1')) {
        throw new Error('A árvore ou os controles excederam a largura do celular.');
    }
    await click(action('tree', FIXTURE.paginated));
    await waitFor(visible(action('more')) + ' && ' + node(vault + ' [data-vault-detail]') + '.hidden',
        'Abrir outra pasta deixou os detalhes da entrada anterior.');
    await evaluate(node(action('more')) + '.focus()');
    await click(action('more'));
    await waitFor('!' + visible(action('more')) + ' && document.activeElement.textContent === "Entrada 100"',
        'A paginação não anexou e focou a última entrada.');
    await click(vault + ' form button[type="submit"]');
    await waitFor(visible(picker) + ' && !' + visible(vault), 'Trocar cofre não voltou ao seletor.');
    if (await evaluate(node(portal) + '.dataset.keepassGrant') !== grant) {
        throw new Error('Trocar cofre encerrou indevidamente a sessão da ferramenta.');
    }
    await evaluate('Date.now = () => window.fixtureNow() + 31 * 60_000; document.dispatchEvent(new Event("visibilitychange"));');
    await waitFor(visible(unlock), 'Depois do vencimento, a ferramenta não voltou a pedir a senha.');
"""


def test_keepass_vault_in_chromium(tmp_path: Path, vault_panel) -> None:
    _, url, _, _, vault = vault_panel
    browser, cookies = new_browser()
    sign_in(browser, url)
    fixture = dict(parent=vault.parent, allowed=vault.allowed, first=vault.first, paginated=vault.paginated,
                   profile=PROFILE, unlock=SETTINGS_PASSWORD, username=USERNAME, password=ENTRY_PASSWORD, seed=TOTP_SEED)
    run_browser_check(tmp_path, url, cookies, f"const FIXTURE = {json.dumps(fixture)};\n" + VAULT_SCENARIO)
