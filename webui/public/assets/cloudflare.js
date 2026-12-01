import { showPortalNotification } from './portal-notifications.js';

(() => {
    const dialogTriggers = new WeakMap();
    const registrationSelector = 'form[data-cloudflare-account-form]';

    function updateRegistration(form) {
        const alias = form.elements.namedItem('alias').value.trim().toLowerCase();
        const useCustomPath = form.elements.namedItem('credential_path_mode').value === 'custom';
        const provideToken = form.elements.namedItem('credential_mode').value === 'provided';
        const standardPath = form.querySelector('[data-cloudflare-standard-account-path]');
        const customPath = form.elements.namedItem('credential_entry_path');
        const token = form.elements.namedItem('api_token');

        standardPath.querySelector('input').value = form.dataset.cloudflareEntryPathTemplate.replace('{alias}', () => alias || '{alias}');
        standardPath.hidden = useCustomPath;
        customPath.closest('label').hidden = !useCustomPath;
        customPath.disabled = !useCustomPath;
        customPath.required = useCustomPath;
        token.closest('label').hidden = !provideToken;
        token.disabled = !provideToken;
        token.required = provideToken;
        if (!provideToken) token.value = '';
    }

    function updateRegistrationFromEvent(event) {
        const form = event.target instanceof Element ? event.target.closest(registrationSelector) : null;
        if (form) updateRegistration(form);
    }

    document.addEventListener('input', updateRegistrationFromEvent);
    document.addEventListener('change', updateRegistrationFromEvent);

    document.addEventListener('click', (event) => {
        const trigger = event.target instanceof Element
            ? event.target.closest('[data-cloudflare-binary-confirmation-open], [data-cloudflare-open-dialog]')
            : null;
        if (!(trigger instanceof HTMLButtonElement)) return;

        const binaryConfirmation = trigger.dataset.cloudflareBinaryConfirmationOpen;
        if (binaryConfirmation && !trigger.form?.reportValidity()) return;
        const dialog = document.getElementById(binaryConfirmation || trigger.dataset.cloudflareOpenDialog);
        if (!(dialog instanceof HTMLDialogElement) || dialog.open) return;

        const candidate = dialog.querySelector('[data-cloudflare-binary-candidate]');
        if (candidate) {
            const selection = trigger.form.elements.namedItem('path');
            const option = selection instanceof HTMLSelectElement ? selection.selectedOptions[0] : null;
            candidate.textContent = option?.textContent ?? '';
            const impacts = dialog.querySelector('[data-cloudflare-binary-impacts]');
            if (impacts) impacts.hidden = option?.hasAttribute('data-cloudflare-binary-active') ?? false;
        }
        const registration = dialog.querySelector(registrationSelector);
        if (registration) updateRegistration(registration);
        dialogTriggers.set(dialog, trigger);
        trigger.focus({ preventScroll: true });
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
        const trigger = dialogTriggers.get(event.target);
        if (trigger?.isConnected) trigger.focus({ preventScroll: true });
        dialogTriggers.delete(event.target);
        if (event.target instanceof HTMLDialogElement) {
            const registration = event.target.querySelector(registrationSelector);
            if (registration) {
                registration.reset();
                updateRegistration(registration);
            }
        }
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
