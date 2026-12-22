import { showPortalNotification } from './portal-notifications.js';

function updateOAuthHost() {
    const select = document.getElementById('hosts-oauth-origin');
    if (!select) return;
    const form = select.form;
    const { preferred, effective, running } = form.dataset;
    const option = select.selectedOptions[0];
    const origin = select.value;
    const available = !!origin && !option.disabled;
    const canTest = available && running === '1';
    const verified = option?.dataset.verified === '1';
    const status = form.querySelector('#hosts-oauth-verification');
    status.dataset.ok = verified ? '1' : '0';
    status.textContent = verified ? 'Confirmada' : available ? 'Pendente' : '—';
    form.querySelector('[data-oauth-warning]').hidden = !(preferred || effective) || origin === (preferred || effective);
    form.querySelector('[value="hosts:oauth_test"]').disabled = !canTest;
    form.querySelector('[value="hosts:oauth_external_start"]').disabled = !canTest;
    form.querySelector('[value="hosts:oauth_save"]').disabled = origin === preferred || (!available && !!origin);
    form.querySelector('#hosts-oauth-external').hidden = !canTest;
    const challenge = form.querySelector('[data-oauth-challenge]');
    if (challenge) {
        challenge.hidden = challenge.dataset.oauthChallenge !== origin;
        form.querySelector('[value="hosts:oauth_external_confirm"]').hidden = challenge.hidden;
    }
    const urls = form.querySelector('#hosts-oauth-urls');
    const preview = origin || (!preferred && effective);
    urls.hidden = !preview;
    urls.querySelector('[data-oauth-preview]').hidden = preview === effective;
    for (const address of urls.querySelectorAll('[data-oauth-path]')) {
        address.replaceChildren();
        if (!preview) continue;
        address.append(preview);
        for (const part of address.dataset.oauthPath.split('/').slice(1)) {
            address.append(document.createElement('wbr'), '/' + part);
        }
    }
}

// O portal substitui a área de trabalho ao navegar ou após um envio.
const main = document.getElementById('main-content');
if (main) {
    new MutationObserver(updateOAuthHost).observe(main, { childList: true });
    updateOAuthHost();
    main.addEventListener('change', event => {
        if (event.target.id === 'hosts-oauth-origin') updateOAuthHost();
    });
}

main?.addEventListener('click', async event => {
    const button = event.target.closest('[data-oauth-copy]');
    if (!button) return;
    const target = document.getElementById(button.dataset.oauthCopy);
    const value = target?.value ?? target?.textContent;
    if (!value) return;
    const feedback = { key: 'oauth:copy', dialog: button.closest('dialog'), toFocus: button };
    try {
        await navigator.clipboard.writeText(value);
        showPortalNotification({ kind: 'success', text: 'Endereço copiado.' }, feedback);
    } catch {
        if (target.select) target.select();
        else window.getSelection()?.selectAllChildren(target);
        showPortalNotification({ kind: 'warning', text: 'Copie o endereço selecionado manualmente.' }, feedback);
    }
});
