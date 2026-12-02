"""Exercita a navegação e a disposição responsiva dos perfis KeePass."""
from __future__ import annotations

import hashlib
from pathlib import Path

from tests.test_web_keepass_http import PASSWORD, keepass_panel, post_keepass, read_keepass
from tests.web_admin_http import csrf_from, new_browser, sign_in
from tests.web_chromium import run_browser_check


KEEPASS_NAVIGATION = r"""
    const by = selector => `document.querySelector(${JSON.stringify(selector)})`;
    const visible = selector => `Boolean(${by(selector)}?.getClientRects().length)`;
    const click = selector => evaluate(`${by(selector)}.click()`);
    const fill = (selector, fields) => evaluate(`(() => {
        const form = ${by(selector)};
        for (const [name, value] of Object.entries(${JSON.stringify(fields)})) {
            const control = form.elements.namedItem(name);
            control.value = value;
            control.dispatchEvent(new Event('input', {bubbles: true}));
        }
    })()`);
    const resize = (width, height) => command('Emulation.setDeviceMetricsOverride', {
        width, height, deviceScaleFactor: 1, mobile: width < 480,
    });
    const submitted = (kind, message) => `[...document.querySelectorAll('[data-portal-notification=${kind}]')]
        .some(notice => notice.textContent.includes(${JSON.stringify(message)}))`;

    const assertActionsFit = async (selector, container, sameLine) => {
        const layout = await evaluate(`(() => {
            const panel = ${by(container)};
            const buttons = [...panel.querySelectorAll(${JSON.stringify(selector)})]
                .filter(button => button.getClientRects().length)
                .map(button => button.getBoundingClientRect().toJSON());
            return {panel: panel.getBoundingClientRect().toJSON(), buttons,
                horizontalOverflow: document.documentElement.scrollWidth - innerWidth};
        })()`);
        if (layout.buttons.length < 2 || layout.horizontalOverflow > 1
            || layout.buttons.some(button => button.left < layout.panel.left - 1 || button.right > layout.panel.right + 1)) {
            throw new Error('Os controles ultrapassam os limites do painel. ' + JSON.stringify(layout));
        }
        for (let index = 1; index < layout.buttons.length; index++) {
            const before = layout.buttons[index - 1], current = layout.buttons[index];
            const aligned = Math.abs(before.top - current.top) <= 2;
            if ((sameLine && !aligned) || (aligned && current.left - before.right < 5)
                || (!aligned && current.top - before.bottom < 5)) {
                throw new Error('As ações estão desalinhadas ou encostadas. ' + JSON.stringify(layout));
            }
        }
    };

    const list = '#keepass-list';
    const editor = '#keepass-editor';
    const editorForm = '#keepass-update-form';
    const auth = 'section[aria-labelledby="keepass-profile-auth"]';
    const create = 'dialog#keepass-create-dialog[open]';
    const remove = 'dialog[id$="-remove"][open]';
    const first = '[data-keepass-row="principal"]';
    const second = '[data-keepass-row="equipe"]';
    const edit = '[data-keepass-edit]';
    const test = '[data-keepass-test]';
    const deleteProfile = '[data-keepass-remove]';
    const rowActions = [edit, test, deleteProfile].join(',');

    await resize(1280, 900);
    await command('Page.navigate', {url: base + '/?section=keepass'});
    await waitFor(`${visible(list)} && ${visible(second)} && ${by('[data-portal-section-loading]')}`,
        'A lista de cofres não abriu.');
    if (!await evaluate(`document.querySelector('h1').textContent.trim() === 'Cofres KeePass'
        && !${visible(editor)} && !${visible(editorForm)} && !${visible(auth)}`)) {
        throw new Error('A lista alterou o título ou expôs o formulário de edição.');
    }
    await assertActionsFit('#keepass-create,#keepass-associate', list, true);
    await assertActionsFit(rowActions, second, true);
    await evaluate('window.keepassPageLoaded = true');

    await click('#keepass-create');
    await waitFor(visible(create), 'O cadastro de um cofre local não abriu.');
    const createForm = create + ' form';
    await fill(createForm, {name: 'principal', password: 'fixture-keEpass', password_confirmation: 'fixture-keEpass'});
    await click(create + ' button[type=submit]');
    await waitFor(visible(first) + ' && !' + visible(create), 'Criar o cofre não atualizou a lista.');

    await click(first + ' ' + edit);
    await waitFor(`${visible(editor)} && ${visible(editorForm)} && !${visible(list)}
        && new URLSearchParams(location.search).get('profile') === 'principal'`,
        'Editar não abriu o perfil no painel próprio.');
    if (!await evaluate(`window.keepassPageLoaded
        && document.querySelector('h1').textContent.trim() === 'Cofres KeePass'
        && ${by(editor)}.textContent.includes('principal')`)) {
        throw new Error('A entrada no editor recarregou o portal ou perdeu o contexto do perfil.');
    }
    await assertActionsFit('footer button', auth, true);
    await fill(editorForm, {roots: 'APIs/Operações'});
    await click(editorForm + ' button[type=submit]');
    await waitFor(`${submitted('success', 'Perfil KeePass atualizado.')}`,
        'O editor não confirmou a atualização do perfil.');
    await waitFor(`${visible(editor)} && ${by(editorForm)}?.elements.roots.value === 'APIs/Operações'`,
        'O salvamento saiu do editor ou perdeu a alteração.');

    await evaluate('history.back()');
    await waitFor(visible(first) + ' && !' + visible(editor), 'O histórico não voltou à lista de cofres.');
    await evaluate('history.forward()');
    await waitFor(visible(editor), 'O histórico não reabriu o editor do perfil.');

    await resize(320, 680);
    await waitFor('innerWidth === 320', 'O navegador não aplicou a largura de celular.');
    const overflow = `document.documentElement.scrollWidth - innerWidth > 1
        || ${by(editor)}.scrollWidth - ${by(editor)}.clientWidth > 1`;
    if (await evaluate(overflow)) throw new Error('O editor excedeu a largura do celular.');
    await assertActionsFit('footer button', auth, false);
    await click('#keepass-back');
    await waitFor(visible(first) + ' && ' + visible(second) + ' && !' + visible(editor), 'O retorno do editor não abriu a lista.');
    await assertActionsFit('#keepass-create,#keepass-associate', list, false);
    await assertActionsFit(rowActions, second, false);

    await click(first + ' ' + test);
    await waitFor(submitted('success', 'Acesso ao cofre confirmado.'), 'O teste direto na lista não confirmou o acesso.');
    await click(first + ' ' + deleteProfile);
    await waitFor(visible(remove), 'A remoção não solicitou confirmação.');
    if (!await evaluate(`${by(remove)}.getBoundingClientRect().right <= innerWidth
        && ${by(remove)}.getBoundingClientRect().left >= 0
        && !${by(remove + ' form')}.checkValidity()`)) {
        throw new Error('O diálogo de remoção excedeu a largura do celular ou dispensou a confirmação.');
    }
    await fill(remove + ' form', {confirm: 'REMOVER'});
    await click(remove + ' button[type=submit]');
    await waitFor(`!${visible(first)} && ${visible(second)} && ${visible('#keepass-internal-title')}`,
        'A remoção não atualizou a lista ou não manteve o KDBX disponível.');
    if (!await evaluate('window.keepassPageLoaded')) throw new Error('As operações recarregaram o portal.');
"""


def test_keepass_catalog_and_editor_on_desktop_and_mobile(tmp_path: Path, keepass_panel) -> None:
    root, url, server = keepass_panel
    browser, cookies = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    revision, _ = read_keepass(browser, url)
    external = root / "tmp" / ("arquivo-da-equipe-" + "caminho-longo-" * 7 + "responsavel.kdbx")
    external.write_bytes(hashlib.sha256(PASSWORD.encode()).digest())
    post_keepass(browser, url, csrf, revision, "create", mode="existing", name="equipe", database=str(external),
                 executable="native", password=PASSWORD, roots="APIs/Equipe")

    run_browser_check(tmp_path, url, cookies, KEEPASS_NAVIGATION)
    assert (root / "configs/mcp/vaults/principal.kdbx").read_bytes() == hashlib.sha256(b"fixture-keEpass").digest()
