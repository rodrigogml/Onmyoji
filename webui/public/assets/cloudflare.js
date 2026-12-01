import { showPortalNotification } from './portal-notifications.js';

(() => {
    const dialogTriggers = new WeakMap();
    const accountConfirmations = new WeakMap();
    const customAccountPaths = new WeakMap();
    const registrationSelector = 'form[data-cloudflare-account-form]';

    function updateRegistration(form) {
        const alias = form.elements.namedItem('alias').value.trim().toLowerCase();
        const useCustomPath = form.querySelector('[data-cloudflare-account-customize]').checked;
        const path = form.elements.namedItem('credential_entry_path');
        if (!useCustomPath) {
            if (!path.readOnly) customAccountPaths.set(form, path.value);
            path.value = form.dataset.cloudflareEntryPathTemplate.replace('{alias}', () => alias || '{alias}');
        } else if (path.readOnly) {
            path.value = customAccountPaths.get(form) ?? path.value;
        }
        path.readOnly = !useCustomPath;
        form.elements.namedItem('credential_path_mode').value = useCustomPath ? 'custom' : 'standard';
    }

    function setAccountConfirmation(form, confirmation = null) {
        const dialog = form.closest('[data-cloudflare-account-dialog]');
        const pane = dialog.querySelector('[data-cloudflare-account-override]');
        const actions = dialog.querySelector('[data-cloudflare-account-actions]');
        const overrideActions = dialog.querySelector('[data-cloudflare-account-override-actions]');
        const save = actions.querySelector('button[value="cloudflare:save_account"]');
        if (confirmation) accountConfirmations.set(form, confirmation.ticket);
        else accountConfirmations.delete(form);

        form.hidden = Boolean(confirmation);
        actions.hidden = Boolean(confirmation);
        pane.hidden = !confirmation;
        overrideActions.hidden = !confirmation;
        if (dialog.open) {
            const focus = confirmation ? overrideActions.querySelector('[data-cloudflare-account-override-cancel]') : save;
            focus.focus({ preventScroll: true });
            showPortalNotification(confirmation ? { kind: 'warning', text: confirmation.reason } : null, {
                dialog, key: 'cloudflare-credential-confirmation', toFocus: focus,
            });
        }
        return save;
    }

    function updateRegistrationFromEvent(event) {
        const form = event.target instanceof Element ? event.target.closest(registrationSelector) : null;
        if (form) updateRegistration(form);
    }

    document.addEventListener('input', updateRegistrationFromEvent);
    document.addEventListener('change', updateRegistrationFromEvent);

    document.addEventListener('cloudflare:account-pretest-failed', (event) => {
        const form = event.target;
        const confirmation = event.detail;
        if (form instanceof HTMLFormElement && form.matches(registrationSelector) && form.closest('dialog')?.open &&
            typeof confirmation?.reason === 'string' && typeof confirmation.ticket === 'string' && confirmation.ticket) {
            setAccountConfirmation(form, confirmation);
        }
    }, true);

    document.addEventListener('click', (event) => {
        const button = event.target instanceof Element
            ? event.target.closest('[data-cloudflare-account-override-cancel], [data-cloudflare-account-override-submit]')
            : null;
        if (!button) return;

        const form = button.closest('[data-cloudflare-account-dialog]').querySelector(registrationSelector);
        if (form.getAttribute('aria-busy') === 'true') return;

        const ticket = accountConfirmations.get(form);
        const save = setAccountConfirmation(form);
        if (!ticket || !button.hasAttribute('data-cloudflare-account-override-submit')) return;

        const field = form.elements.namedItem('confirmation_ticket');
        field.value = ticket;
        field.disabled = false;
        try {
            form.requestSubmit(save);
        } finally {
            field.disabled = true;
            field.value = '';
        }
    });

    document.addEventListener('cancel', (event) => {
        const form = event.target instanceof HTMLDialogElement ? event.target.querySelector(registrationSelector) : null;
        if (form && accountConfirmations.has(form)) {
            event.preventDefault();
            setAccountConfirmation(form);
        }
    }, true);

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
                registration.elements.namedItem('credential_entry_path').readOnly = true;
                customAccountPaths.delete(registration);
                updateRegistration(registration);
                setAccountConfirmation(registration);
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
