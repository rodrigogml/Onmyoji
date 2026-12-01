import { showPortalNotification } from './portal-notifications.js';

(() => {
    const binaryConfirmationTriggers = new WeakMap();
    document.addEventListener('click', (event) => {
        const trigger = event.target instanceof Element ? event.target.closest('[data-cloudflare-binary-confirmation-open]') : null;
        if (!(trigger instanceof HTMLButtonElement) || !trigger.form?.reportValidity()) return;

        const dialog = document.getElementById(trigger.dataset.cloudflareBinaryConfirmationOpen);
        if (!(dialog instanceof HTMLDialogElement) || dialog.open) return;

        const candidate = dialog.querySelector('[data-cloudflare-binary-candidate]');
        if (candidate) {
            const selection = trigger.form.elements.namedItem('path');
            const option = selection instanceof HTMLSelectElement ? selection.selectedOptions[0] : null;
            candidate.textContent = option?.textContent ?? '';
            const impacts = dialog.querySelector('[data-cloudflare-binary-impacts]');
            if (impacts) impacts.hidden = option?.hasAttribute('data-cloudflare-binary-active') ?? false;
        }
        binaryConfirmationTriggers.set(dialog, trigger);
        dialog.showModal();
    });

    document.addEventListener('submit', (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || !form.dataset.cloudflareBinaryConfirmation) return;

        const dialog = document.getElementById(form.dataset.cloudflareBinaryConfirmation);
        const button = event.submitter;
        if (!(dialog instanceof HTMLDialogElement) || !dialog.open ||
            !button?.hasAttribute('data-cloudflare-binary-confirmation-submit') || button.closest('dialog') !== dialog) {
            event.preventDefault();
            event.stopImmediatePropagation();
            return;
        }
        dialog.close();
    }, true);

    document.addEventListener('close', (event) => {
        const trigger = binaryConfirmationTriggers.get(event.target);
        if (trigger?.isConnected) trigger.focus({ preventScroll: true });
        binaryConfirmationTriggers.delete(event.target);
    }, true);

    document.addEventListener('change', (event) => {
        const hostname = event.target;
        if (!(hostname instanceof HTMLSelectElement) || hostname.name !== 'hostname') return;

        const form = hostname.closest('[data-cloudflare-route-form]');
        if (!form) return;

        const account = hostname.selectedOptions[0]?.dataset.cloudflareAccount;
        const tunnel = form.elements.namedItem('tunnel');
        let eligible = 0;
        for (const option of tunnel.options) {
            if (!option.value) continue;

            const matches = option.dataset.cloudflareAccount === account;
            option.disabled = !matches;
            option.hidden = !matches;
            if (matches) eligible += 1;
        }
        if (tunnel.selectedOptions[0]?.disabled) tunnel.selectedIndex = 0;
        const warning = eligible === 0 ? { kind: 'warning', text: 'A conta desse hostname ainda não tem um túnel cadastrado.' } : null;
        showPortalNotification(warning, { key: 'cloudflare-route-no-tunnel', toFocus: hostname });
    });
})();
