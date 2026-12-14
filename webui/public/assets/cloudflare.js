import { showPortalNotification } from './portal-notifications.js';

(() => {
    const dialogTriggers = new WeakMap();
    const accountConfirmations = new WeakMap();
    const customCredentialPaths = new WeakMap();
    const keepassRequests = new WeakMap();
    const keepassChoices = new WeakMap();
    const registrationSelector = 'form[data-cloudflare-account-form]';
    const zoneFormSelector = 'form[data-cloudflare-zone-form]';
    const tunnelFormSelector = 'form[data-cloudflare-tunnel-form]';
    const credentialPathFormSelector = `${registrationSelector}, ${zoneFormSelector}`;
    const customizePathSelector = '[data-cloudflare-account-customize], [data-cloudflare-customize-entry-path]';
    const zoneSpecificTokenSelector = '[data-cloudflare-zone-specific-token]';
    const validateKeepassAction = 'cloudflare:validate_account_keepass';
    const credentials = ['account_id', 'api_token'];
    const resetKeepassErrors = new Set([
        'keepass_validation_required', 'keepass_validation_invalid', 'keepass_entry_changed',
        'keepass_replacement_required', 'keepass_credentials_incomplete', 'keepass_invalid_choice',
        'stale_config', 'stale_catalog', 'stale_revision', 'credential_saved_account_pending',
    ]);

    function normalizeAlias(value) {
        return value.normalize('NFKD').replace(/\p{M}+/gu, '').toLowerCase()
            .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    }

    function updateCredentialPath(form) {
        const useCustomPath = form.querySelector(customizePathSelector).checked;
        const path = form.elements.namedItem('credential_entry_path');
        if (!useCustomPath) {
            if (!path.disabled) customCredentialPaths.set(form, path.value);
            const zone = form.matches(zoneFormSelector);
            const placeholder = zone ? '{domain}' : '{alias}';
            const entry = zone
                ? form.elements.namedItem('domain').value.trim().toLowerCase().replace(/\.$/, '')
                : normalizeAlias(form.elements.namedItem('alias').value);
            path.value = form.dataset.cloudflareEntryPathTemplate.replace(placeholder, () => entry || placeholder);
        } else if (path.disabled) {
            path.value = customCredentialPaths.get(form) ?? path.value;
        }
        path.disabled = !useCustomPath;
        form.elements.namedItem('credential_path_mode').value = useCustomPath ? 'custom' : 'standard';
    }

    function updateZoneCredentialSource(form) {
        const specific = form.querySelector(zoneSpecificTokenSelector).checked;
        const fields = form.querySelector('[data-cloudflare-zone-credential-fields]');
        form.elements.namedItem('credential_source').value = specific ? 'zone' : 'account';
        fields.disabled = !specific;
        fields.hidden = !specific;
        updateCredentialPath(form);
    }

    function resetFormKeepingRevision(form) {
        const revision = form.elements.namedItem('revision');
        const currentRevision = revision.value;
        form.reset();
        revision.value = currentRevision;
    }

    function resetZoneForm(form) {
        resetFormKeepingRevision(form);
        form.elements.namedItem('credential_entry_path').disabled = true;
        customCredentialPaths.delete(form);
        updateZoneCredentialSource(form);
    }

    function updateTunnelForm(form) {
        const label = form.elements.namedItem('hostname_label').value.trim().toLowerCase();
        const zone = form.elements.namedItem('zone').selectedOptions[0]?.dataset.cloudflareZoneDomain;
        form.querySelector('[data-cloudflare-tunnel-hostname-preview]').value = label && zone ? `${label}.${zone}` : '';

        const forwards = form.elements.namedItem('destination_type').value === 'forward';
        const url = form.elements.namedItem('destination_url');
        form.querySelector('[data-cloudflare-tunnel-destination-url]').hidden = !forwards;
        url.disabled = !forwards;
        url.required = forwards;
        form.querySelector('[data-cloudflare-origin-service]').hidden = !forwards;
        form.elements.namedItem('origin_windows_service').disabled = !forwards;
        const miniApp = form.elements.namedItem('destination_type').value === 'mini-app';
        const app = form.elements.namedItem('mini_app');
        form.querySelector('[data-cloudflare-mini-app]').hidden = !miniApp;
        app.disabled = !miniApp;
        app.required = miniApp;
    }

    function resetTunnelForm(form) {
        resetFormKeepingRevision(form);
        updateTunnelForm(form);
    }

    function keepassReference(form) {
        return JSON.stringify(['alias', 'credential_profile', 'credential_path_mode', 'credential_entry_path', 'revision']
            .map(name => form.elements.namedItem(name).value));
    }

    function setCredentialMode(form, mode = '', ticket = '') {
        const dialog = form.closest('[data-cloudflare-account-dialog]');
        const editable = mode === 'provided' || mode === 'replace';
        for (const name of credentials) {
            const field = form.elements.namedItem(name);
            field.disabled = !editable;
            field.value = mode === 'existing' ? '••••••••' : '';
        }
        for (const [name, value] of [['credential_mode', mode], ['keepass_ticket', ticket]]) {
            const field = form.elements.namedItem(name);
            field.value = value;
            field.disabled = !mode;
        }
        for (const button of dialog.querySelectorAll('[data-cloudflare-account-credential-action]')) {
            button.disabled = !mode;
        }
    }

    function setKeepassChoice(form, validation = null) {
        const dialog = form.closest('[data-cloudflare-account-dialog]');
        const pane = dialog.querySelector('[data-cloudflare-account-vault-choice]');
        const actions = dialog.querySelector('[data-cloudflare-account-actions]');
        const choiceActions = dialog.querySelector('[data-cloudflare-account-vault-choice-actions]');
        const existing = choiceActions.querySelector('[data-cloudflare-account-vault-mode="existing"]');
        if (validation) keepassChoices.set(form, validation);
        else keepassChoices.delete(form);

        form.hidden = Boolean(validation);
        actions.hidden = Boolean(validation);
        pane.hidden = !validation;
        choiceActions.hidden = !validation;
        existing.hidden = !validation?.canReuse;
        existing.disabled = !validation?.canReuse;
        pane.querySelector('[data-cloudflare-account-vault-choice-message]').hidden = validation?.canReuse !== false;
        if (validation && dialog.open) {
            choiceActions.querySelector('[data-cloudflare-account-vault-cancel]').focus({ preventScroll: true });
        }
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

    function updateCredentialPathFromEvent(event) {
        const field = event.target;
        const form = field instanceof Element ? field.closest(credentialPathFormSelector) : null;
        if (!form) return;
        if (field.matches(zoneSpecificTokenSelector)) {
            updateZoneCredentialSource(form);
            return;
        }
        if (!field.matches(`[name="alias"], [name="domain"], [name="credential_profile"], [name="credential_entry_path"], ${customizePathSelector}`)) return;
        updateCredentialPath(form);
        if (form.matches(registrationSelector)) {
            keepassRequests.delete(form);
            setCredentialMode(form);
        }
    }

    document.addEventListener('input', updateCredentialPathFromEvent);
    document.addEventListener('change', updateCredentialPathFromEvent);

    document.addEventListener('change', (event) => {
        const field = event.target;
        if (!(field instanceof HTMLInputElement)) return;
        const group = field.closest('[data-cloudflare-mcp-account]');
        if (!group) return;
        if (field.name === 'zones[]' && field.checked) {
            group.querySelector('[name="accounts[]"]').checked = true;
        } else if (field.name === 'accounts[]' && !field.checked) {
            group.querySelectorAll('[name="zones[]"]').forEach((zone) => { zone.checked = false; });
        }
    });

    function updateTunnelFormFromEvent(event) {
        const control = event.target;
        if (!(control instanceof Element) || !control.matches('[name="hostname_label"], [name="zone"], [name="destination_type"]')) return;
        const form = control.closest(tunnelFormSelector);
        if (form) updateTunnelForm(form);
    }

    document.addEventListener('input', updateTunnelFormFromEvent);
    document.addEventListener('change', updateTunnelFormFromEvent);

    document.addEventListener('submit', (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement)) return;
        if (form.matches(`${zoneFormSelector}, ${tunnelFormSelector}`)) {
            if (form.matches(tunnelFormSelector)) updateTunnelForm(form);
            else updateZoneCredentialSource(form);
            if (!form.reportValidity()) {
                event.preventDefault();
                event.stopImmediatePropagation();
            }
            return;
        }
        if (!form.matches(registrationSelector)) return;
        if (event.submitter?.value === validateKeepassAction && form.getAttribute('aria-busy') !== 'true') {
            const alias = form.elements.namedItem('alias');
            alias.value = normalizeAlias(alias.value);
            updateCredentialPath(form);
            for (const name of ['alias', 'credential_profile', 'credential_entry_path']) {
                if (!form.elements.namedItem(name).reportValidity()) {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                    return;
                }
            }
            setCredentialMode(form);
            keepassRequests.set(form, keepassReference(form));
            return;
        }
        if (form.elements.namedItem('keepass_ticket').disabled || form.getAttribute('aria-busy') === 'true') {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener('keydown', (event) => {
        const field = event.target;
        if (event.key !== 'Enter' || event.isComposing || !(field instanceof HTMLInputElement)
            || !credentials.includes(field.name) || !field.form?.matches(registrationSelector)) return;
        event.preventDefault();
        const testAccess = field.closest('dialog').querySelector('[value="cloudflare:test_account_credentials"]');
        if (!testAccess.disabled) field.form.requestSubmit(testAccess);
    });

    document.addEventListener('cloudflare:account-keepass-validated', (event) => {
        const form = event.target;
        const validation = event.detail;
        if (keepassRequests.get(form) !== keepassReference(form) || !validation?.ticket) {
            event.preventDefault();
            return;
        }
        keepassRequests.delete(form);
        form.elements.namedItem('alias').value = validation.alias;
        form.elements.namedItem('credential_entry_path').value = validation.entryPath;
        if (validation.hasValues) {
            setKeepassChoice(form, validation);
        } else {
            setCredentialMode(form, 'provided', validation.ticket);
            form.elements.namedItem('account_id').focus({ preventScroll: true });
        }
    }, true);

    document.addEventListener('cloudflare:account-keepass-rejected', (event) => {
        if (resetKeepassErrors.has(event.detail)) setCredentialMode(event.target);
    }, true);

    document.addEventListener('cloudflare:account-pretest-failed', (event) => {
        const form = event.target;
        const confirmation = event.detail;
        if (form instanceof HTMLFormElement && form.matches(registrationSelector) && form.closest('dialog')?.open &&
            !form.elements.namedItem('keepass_ticket').disabled &&
            typeof confirmation?.reason === 'string' && typeof confirmation.ticket === 'string' && confirmation.ticket) {
            setAccountConfirmation(form, confirmation);
        }
    }, true);

    document.addEventListener('click', (event) => {
        const button = event.target instanceof Element
            ? event.target.closest('[data-cloudflare-account-override-cancel], [data-cloudflare-account-override-submit], [data-cloudflare-account-vault-mode], [data-cloudflare-account-vault-cancel]')
            : null;
        if (!button) return;

        const form = button.closest('[data-cloudflare-account-dialog]').querySelector(registrationSelector);
        if (form.getAttribute('aria-busy') === 'true') return;

        if (button.hasAttribute('data-cloudflare-account-vault-cancel') || button.hasAttribute('data-cloudflare-account-vault-mode')) {
            const validation = keepassChoices.get(form);
            const mode = button.dataset.cloudflareAccountVaultMode;
            setKeepassChoice(form);
            if (validation && (mode === 'replace' || (mode === 'existing' && validation.canReuse))) {
                setCredentialMode(form, mode, validation.ticket);
            }
            const focus = mode === 'replace' ? form.elements.namedItem('account_id') : mode === 'existing'
                ? form.closest('dialog').querySelector('[value="cloudflare:test_account_credentials"]')
                : form.querySelector('#cloudflare-validate-account-keepass');
            focus?.focus({ preventScroll: true });
            return;
        }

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
        if (!form) return;
        if (keepassChoices.has(form)) {
            event.preventDefault();
            setKeepassChoice(form);
            form.querySelector('#cloudflare-validate-account-keepass')?.focus({ preventScroll: true });
        } else if (accountConfirmations.has(form)) {
            event.preventDefault();
            setAccountConfirmation(form);
        }
    }, true);

    document.addEventListener('click', (event) => {
        const trigger = event.target instanceof Element
            ? event.target.closest('[data-cloudflare-binary-confirmation-open], [data-cloudflare-open-dialog]')
            : null;
        if (!(trigger instanceof HTMLButtonElement)) return;

        const includeBlocker = trigger.dataset.cloudflareIncludeBlocker;
        if (includeBlocker) {
            showPortalNotification({ kind: 'warning', text: includeBlocker }, {
                key: 'cloudflare:register_tunnel', toFocus: trigger,
            });
            return;
        }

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
        if (registration) updateCredentialPath(registration);
        dialog.querySelector('form[data-cloudflare-account-dialog-action]')?.reset();
        const zone = dialog.querySelector(zoneFormSelector);
        if (zone) resetZoneForm(zone);
        const tunnel = dialog.querySelector(tunnelFormSelector);
        if (tunnel) resetTunnelForm(tunnel);
        dialogTriggers.set(dialog, trigger);
        trigger.focus({ preventScroll: true });
        dialog.showModal();
        const includeWarning = trigger.dataset.cloudflareIncludeWarning;
        if (includeWarning) {
            showPortalNotification({ kind: 'warning', text: includeWarning }, {
                dialog, key: 'cloudflare:register_tunnel', toFocus: tunnel?.elements.namedItem('hostname_label'),
            });
        }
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
        if (event.target instanceof HTMLDialogElement && event.target.open) return;
        const trigger = dialogTriggers.get(event.target);
        if (trigger?.isConnected) trigger.focus({ preventScroll: true });
        dialogTriggers.delete(event.target);
        if (event.target instanceof HTMLDialogElement) {
            const zone = event.target.querySelector(zoneFormSelector);
            if (zone && !zone.elements.namedItem('alias')) resetZoneForm(zone);
            const tunnel = event.target.querySelector(tunnelFormSelector);
            if (tunnel) resetTunnelForm(tunnel);
            const registration = event.target.querySelector(registrationSelector);
            if (registration) {
                registration.reset();
                registration.elements.namedItem('credential_entry_path').disabled = true;
                customCredentialPaths.delete(registration);
                keepassRequests.delete(registration);
                updateCredentialPath(registration);
                setCredentialMode(registration);
                setKeepassChoice(registration);
                setAccountConfirmation(registration);
            }
        }
    }, true);
})();
