"""Exercita a navegação e a disposição responsiva dos perfis KeePass."""
from __future__ import annotations

import hashlib
from pathlib import Path

from tests.test_web_keepass_http import PASSWORD, keepass_panel, post_keepass, read_keepass, unlock_keepass_settings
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
    const editorSettings = 'section[aria-labelledby="keepass-profile-title"]';
    const auth = 'section[aria-labelledby="keepass-profile-auth"]';
    const create = 'dialog#keepass-create-dialog[open]';
    const editDialog = 'dialog[id$="-edit"][open]';
    const remove = 'dialog[id$="-remove"][open]';
    const first = '#keepass-row-principal';
    const second = '#keepass-row-equipe';
    const edit = '[data-keepass-edit]';
    const test = '[data-keepass-test]';
    const deleteProfile = '[data-keepass-remove]';
    const rowActions = [edit, test, deleteProfile].join(',');
    const includeActions = '#keepass-create,#keepass-associate';
    const panelHeaderActions = 'button, a[href], input, select, textarea';

    const assertCatalogPattern = async () => {
        const violation = await evaluate(`(() => {
            const panel = ${by(list)};
            const table = panel.querySelector('table');
            const row = ${by(second)};
            const header = panel.querySelector('header');
            const footer = panel.querySelector('footer');
            const includes = [...panel.querySelectorAll('${includeActions}')];
            const actions = [...row.querySelectorAll('${rowActions}')];
            const name = row.querySelector('th[scope="row"]');
            const columns = [...panel.querySelectorAll('thead th[scope="col"]')].map(column => column.textContent.trim());
            if (!table?.contains(row) || !name || row.cells.length !== 2 || name.innerText.trim() !== 'equipe'
                || columns.join(',') !== 'Perfil,Ações' || row.querySelector('[title$=".kdbx" i]')
                || row.innerText.toLowerCase().includes('.kdbx')) {
                return 'A tabela deve apresentar apenas o nome do perfil e suas ações.';
            }
            if (!header || header.querySelector('${panelHeaderActions}') || !footer
                || includes.length !== 2 || !includes.every(action => footer.contains(action))) {
                return 'O cabeçalho deve ficar livre e as ações de inclusão devem ficar no rodapé.';
            }
            const rightAligned = (container, controls) => {
                const style = getComputedStyle(container);
                const edge = container.getBoundingClientRect().right
                    - parseFloat(style.paddingRight) - parseFloat(style.borderRightWidth);
                return Math.abs(edge - Math.max(...controls.map(action => action.getBoundingClientRect().right))) <= 2;
            };
            const actionColumn = row.cells[1].getBoundingClientRect();
            const actionBounds = actions.map(action => action.getBoundingClientRect());
            const columnCenter = (actionColumn.left + actionColumn.right) / 2;
            const actionsCenter = (Math.min(...actionBounds.map(bounds => bounds.left))
                + Math.max(...actionBounds.map(bounds => bounds.right))) / 2;
            if (!rightAligned(footer, includes) || Math.abs(columnCenter - actionsCenter) > 2) {
                return 'O rodapé deve ficar à direita e os ícones centrados na coluna Ações.';
            }
            if (actions.length !== 3 || !actions.every(action => {
                const {width, height} = action.getBoundingClientRect();
                return action.querySelector('svg') && action.getAttribute('aria-label')
                    && Math.abs(width - height) <= 2 && width >= 40;
            }) || !actions[0].matches('${test}') || !actions[1].matches('${edit}') || !actions[2].matches('${deleteProfile}')) {
                return 'Testar, editar e excluir devem usar controles compactos com ícone e rótulo acessível.';
            }
            const danger = document.createElement('span');
            danger.style.color = 'var(--danger-text)';
            danger.hidden = true;
            panel.append(danger);
            const red = getComputedStyle(danger).color;
            danger.remove();
            if (getComputedStyle(row.querySelector('${deleteProfile}')).color !== red) {
                return 'O botão de exclusão deve usar a cor de ação destrutiva.';
            }
            return '';
        })()`);
        if (violation) throw new Error(violation);
    };

    await resize(1280, 900);
    await command('Page.navigate', {url: base + '/?section=keepass'});
    await waitFor(`${visible(list)} && ${visible(second)} && ${by('[data-portal-section-loading]')}`,
        'A lista de cofres não abriu.');
    if (!await evaluate(`document.querySelector('h1').textContent.trim() === 'Cofres KeePass'
        && !${visible(editor)} && !${visible(editorForm)} && !${visible(auth)}`)) {
        throw new Error('A lista alterou o título ou expôs o formulário de edição.');
    }
    if (await evaluate(`${by('#keepass-diagnose-form, [value="keepass-access:diagnose"]')} !== null`)) {
        throw new Error('A configuração real não deve oferecer a seleção de perfil para diagnóstico.');
    }
    const accessPasswords = '#keepass-unlock-dialog[open]';
    await click('#keepass-edit-access');
    await waitFor(visible(accessPasswords), 'O diálogo de alteração de senhas não abriu.');
    if (!await evaluate(`(() => {
        const form = ${by(accessPasswords + ' form')};
        const field = form.querySelector('[data-portal-secret="current_password"]');
        return field?.type === 'text' && !field.hasAttribute('name')
            && field.getClientRects().length > 0 && getComputedStyle(field).webkitTextSecurity === 'disc'
            && !new FormData(form).has(field.dataset.portalSecret);
    })()`)) {
        throw new Error('A senha real atual deve aparecer mascarada e ficar fora do formulário nativo.');
    }
    await click(accessPasswords + ' [data-portal-close-dialog]');
    await waitFor('!' + visible(accessPasswords), 'O diálogo de alteração de senhas não fechou.');
    await assertCatalogPattern();
    await assertActionsFit(includeActions, list, true);
    await assertActionsFit(rowActions, second, true);
    await evaluate('window.keepassPageLoaded = true');

    await click('#keepass-create');
    await waitFor(visible(create), 'O cadastro de um cofre local não abriu.');
    const createForm = create + ' form';
    await fill(createForm, {name: 'principal', password: 'fixture-keEpass', password_confirmation: 'fixture-keEpass'});
    await click(create + ' button[type=submit]');
    await waitFor(visible(first) + ' && !' + visible(create), 'Criar o cofre não atualizou a lista.');

    await click(first + ' ' + edit);
    await waitFor(`${visible(editDialog)} && ${visible(list)} && !${visible(editor)}
        && !new URLSearchParams(location.search).has('profile')`,
        'Editar deve abrir o diálogo sem sair da listagem.');
    const modalForm = editDialog + ' form:not([hidden])';
    await click(editDialog + ' ' + test);
    await waitFor(`${visible(editDialog)} && ${submitted('success', 'Acesso ao cofre confirmado.')}`,
        'Testar no diálogo não confirmou o acesso.');
    await fill(modalForm, {roots: 'APIs/Operações'});
    await click(editDialog + ' button[type=submit]:last-child');
    await waitFor(`${visible(first)} && !${visible(editDialog)} && ${submitted('success', 'Perfil KeePass atualizado.')}`,
        'Salvar no diálogo deve atualizar o cadastro e voltar à lista.');

    await click(first + ' ' + edit);
    await waitFor(`${visible(editDialog)} && ${by(modalForm)}.elements.roots.value === 'APIs/Operações'`,
        'A alteração feita no diálogo não apareceu após reabri-lo.');
    await click(editDialog + ' [data-keepass-auth-link]');
    await waitFor(`${visible(editor)} && ${visible(editorForm)} && !${visible(list)}
        && new URLSearchParams(location.search).get('profile') === 'principal'`,
        'Autenticação e senha não abriu o endereço direto do perfil.');
    if (!await evaluate(`window.keepassPageLoaded
        && document.querySelector('h1').textContent.trim() === 'Cofres KeePass'
        && ${by(editor)}.textContent.includes('principal')`)) {
        throw new Error('A entrada no editor recarregou o portal ou perdeu o contexto do perfil.');
    }
    if (await evaluate(`${by(editor)}.querySelector('header :is(${panelHeaderActions})') !== null`)) {
        throw new Error('Os cabeçalhos do editor devem apresentar somente o título e o ícone do painel.');
    }
    await assertActionsFit('footer [data-keepass-test], footer #keepass-save', editorSettings, true);
    await assertActionsFit('footer button', auth, true);
    await click(editorSettings + ' ' + test);
    await waitFor(submitted('success', 'Acesso ao cofre confirmado.'), 'O teste no rodapé do editor não confirmou o acesso.');
    await fill(editorForm, {roots: 'APIs/Operações; Consultas'});
    await click('#keepass-save');
    await waitFor(`${submitted('success', 'Perfil KeePass atualizado.')}`,
        'O editor não confirmou a atualização do perfil.');
    await waitFor(`${visible(editor)} && ${by(editorForm)}?.elements.roots.value === 'APIs/Operações; Consultas'`,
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
    await assertCatalogPattern();
    await assertActionsFit(includeActions, list, false);
    await assertActionsFit(rowActions, second, true);

    await click(second + ' ' + edit);
    await waitFor(visible(editDialog), 'O diálogo de edição não abriu no celular.');
    if (await evaluate(`${by(editDialog)}.scrollWidth > ${by(editDialog)}.clientWidth + 1`)) {
        throw new Error('O diálogo de edição excedeu a largura do celular.');
    }
    await assertActionsFit('footer button', editDialog, false);
    await click(editDialog + ' [data-portal-close-dialog]');
    await waitFor('!' + visible(editDialog), 'Cancelar não fechou o diálogo de edição.');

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
    unlock_keepass_settings(browser, url, csrf)
    revision, _ = read_keepass(browser, url)
    external = root / "tmp" / ("arquivo-da-equipe-" + "caminho-longo-" * 7 + "responsavel.kdbx")
    external.write_bytes(hashlib.sha256(PASSWORD.encode()).digest())
    post_keepass(browser, url, csrf, revision, "create", mode="existing", name="equipe", database=str(external),
                 executable="native", password=PASSWORD, roots="APIs/Equipe")

    run_browser_check(tmp_path, url, cookies, KEEPASS_NAVIGATION)
    assert (root / "configs/mcp/vaults/principal.kdbx").read_bytes() == hashlib.sha256(b"fixture-keEpass").digest()
