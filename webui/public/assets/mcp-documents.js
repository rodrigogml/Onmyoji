(() => {
    'use strict';

    document.addEventListener('click', ({target}) => {
        const button = target.closest('[data-document-diagnose]');
        if (!button) return;
        const tabs = button.closest('[data-portal-tabs]');
        const form = tabs.querySelector('[data-document-diagnostics]');
        tabs.querySelector('[data-portal-tab="diagnostico"]').click();
        if (!form) return;
        const selector = form.elements.namedItem('name');
        selector.value = button.dataset.documentDiagnose;
        selector.dispatchEvent(new Event('change', {bubbles: true}));
        const submit = form.querySelector('button[type="submit"]');
        submit.focus();
        form.requestSubmit(submit);
    });

    function updateTrust(form) {
        const requiresTrust = ['allow_macros', 'allow_unverified_active_content', 'allow_addins']
            .some(key => form.elements.namedItem(key).checked);
        form.elements.namedItem('trusted_content').required = requiresTrust;
    }

    document.addEventListener('reset', ({target}) => {
        if (target.querySelector('[data-document-policies]')) queueMicrotask(() => updateTrust(target));
    });

    document.addEventListener('change', ({target}) => {
        if (target.matches('[data-document-diagnostics] select[name="name"]')) {
            const report = target.closest('section').querySelector('[data-document-report]');
            if (report) report.hidden = true;
        }
        if (target.matches('.mcp-document-tabs select[name="tier"]')) {
            target.form.elements.namedItem('confirm').checked = false;
        }
        if (target.closest('[data-document-policies]')) updateTrust(target.form);
    });

    let timer;
    let checking = false;
    async function checkInstallation() {
        if (document.hidden || checking) return;
        const status = document.querySelector('[data-document-installation="queued"], [data-document-installation="running"]');
        if (!status || status.closest('[hidden]')) return;
        const form = status.closest('form');
        const section = form.elements.namedItem('action').value.split(':')[0];
        const body = new URLSearchParams({action: section + ':installation', csrf: form.elements.namedItem('csrf').value});
        checking = true;
        try {
            const response = await fetch(form.getAttribute('action'), {
                method: 'POST', body, headers: {Accept: 'application/json'}, mode: 'same-origin', redirect: 'error',
            });
            const result = await response.json();
            if (!status.isConnected) return;
            if (!response.ok || !result.ok) throw new Error();
            const job = result.installation;
            status.dataset.documentInstallation = job?.status ?? '';
            status.textContent = job?.message ?? '';
            const button = form.querySelector('[data-portal-show-dialog]');
            if (button) button.disabled = ['queued', 'running'].includes(job?.status);
        } catch {
            status.textContent = 'Não foi possível consultar o preparo. Tentando novamente…';
        } finally {
            checking = false;
        }
    }

    function watchInstallation() {
        clearInterval(timer);
        if (document.querySelector('.mcp-document-tabs')) timer = setInterval(checkInstallation, 3000);
    }
    document.addEventListener('portal:section', watchInstallation);
    watchInstallation();
})();
