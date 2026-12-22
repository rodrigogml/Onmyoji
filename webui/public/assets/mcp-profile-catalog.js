(() => {
    const editors = 'form[data-mcp-profile-editor]';
    const fieldSelector = '[data-mcp-profile-field]';
    const referenceSelector = '[data-mcp-profile-reference]';
    const requests = new WeakMap();

    function setBusy(button, busy) {
        button.disabled = busy;
        button.setAttribute('aria-busy', String(busy));
    }

    function clearInspection(group) {
        requests.get(group)?.abort();
        requests.delete(group);
        setBusy(group.querySelector('[data-mcp-profile-inspect]'), false);
        group.querySelector('[data-mcp-profile-status]').textContent = '';
        if (group.matches(referenceSelector)) return;
        group.elements.credential_ticket.value = '';
        group.elements.replace_credentials.checked = false;
        group.elements.replace_credentials.disabled = true;
        group.querySelector('[data-mcp-profile-replace]').hidden = true;
    }

    function updateSummary(group) {
        const summary = group.querySelector('summary small');
        const installation = group.querySelector('select[name="installation_id"]')?.selectedOptions[0];
        if (installation) {
            summary.textContent = installation.textContent;
        } else {
            const vault = group.querySelector('select[name$="credential_profile"]').value;
            const entry = group.querySelector('[data-keepass-entry-prefix]').value;
            summary.textContent = [vault, entry].filter(Boolean).join(' · ');
        }
    }

    function clearReferences(form) {
        const groups = form.querySelectorAll(referenceSelector);
        if (!groups.length) clearInspection(form);
        for (const group of groups) {
            clearInspection(group);
            updateSummary(group);
        }
    }

    function writableField(select) {
        return select.dataset.mcpProfileWritable?.split(' ').includes(select.value) ?? false;
    }

    function validateOAuthFields(form) {
        const client = form.elements.client_id_field;
        const other = form.elements.client_secret_field ?? form.elements.refresh_token_field;
        if (!client || !other) return;
        other.setCustomValidity(client.value === other.value
            ? 'Escolha um campo KeePass diferente do campo do Client ID.' : '');
    }

    function updateSecretFields(form) {
        for (const select of form.querySelectorAll('[data-mcp-profile-writable]')) {
            const name = select.dataset.mcpProfileField;
            const input = form.elements.namedItem(name);
            const writable = writableField(select);
            input.closest('[data-mcp-profile-secret]').hidden = !writable;
            input.disabled = !writable;
            if (!writable) input.value = '';
        }
    }

    document.addEventListener('input', ({target}) => {
        if (!target.form?.matches(editors)) return;
        if (target.name === 'name') return clearReferences(target.form);
        if (!target.matches('select[name$="credential_profile"], [data-keepass-entry-customize], [data-keepass-entry-prefix], ' + fieldSelector)) return;
        const group = target.closest(referenceSelector);
        clearInspection(group ?? target.form);
        if (group) updateSummary(group);
        if (target.matches(fieldSelector)) validateOAuthFields(target.form);
        if (target.matches('[data-mcp-profile-writable]')) updateSecretFields(target.form);
    });

    document.addEventListener('change', ({target}) => {
        if (!target.form?.matches(editors)) return;
        if (target.matches('[data-keepass-entry-customize], select[name="installation_id"]')) {
            const group = target.closest('.mcp-profile-section');
            if (group) updateSummary(group);
        }
    });

    document.addEventListener('invalid', ({target}) => {
        const group = target.closest('.mcp-profile-section');
        if (group) group.open = true;
    }, true);

    document.addEventListener('reset', ({target}) => {
        if (!target.matches(editors)) return;
        queueMicrotask(() => {
            clearReferences(target);
            updateSecretFields(target);
            validateOAuthFields(target);
            const installation = target.elements.installation_id;
            if (installation) updateSummary(installation.closest('.mcp-profile-section'));
        });
    });

    document.addEventListener('click', async ({target}) => {
        const button = target.closest('[data-mcp-profile-inspect]');
        if (!button) return;
        const form = button.form;
        const group = button.closest(referenceSelector) ?? form;
        const {name, revision, action, csrf} = form.elements;
        const vault = group.querySelector('select[name$="credential_profile"]');
        const entry = group.querySelector('[data-keepass-entry-prefix]');
        const customize = group.querySelector('[data-keepass-entry-customize]');
        const selects = [...group.querySelectorAll(fieldSelector)];
        if (!name.reportValidity() || !vault.reportValidity() || (customize.checked && !entry.reportValidity())
            || !selects.every(select => select.reportValidity())) return;

        clearInspection(group);
        const controller = new AbortController();
        requests.set(group, controller);
        setBusy(button, true);
        const status = group.querySelector('[data-mcp-profile-status]');
        status.textContent = 'Consultando entrada KeePass…';
        const [section, operation] = action.value.split(':');
        const body = new URLSearchParams({action: section + ':inspect', editor_action: operation,
            csrf: csrf.value, revision: revision.value, name: name.value.trim(), [vault.name]: vault.value,
            [entry.name]: entry.value.trim(), [customize.name]: customize.checked ? '1' : '0'});
        if (button.dataset.mcpProfileInspect) body.set('credential_kind', button.dataset.mcpProfileInspect);
        for (const select of selects) body.set(select.name, select.value);
        try {
            const response = await fetch(form.getAttribute('action'), {
                method: 'POST', headers: {'Accept': 'application/json'}, body, signal: controller.signal,
            });
            const reply = await response.json().catch(() => null);
            if (controller.signal.aborted || !form.isConnected) return;
            if (!response.ok || !reply?.profileEntry) {
                status.textContent = reply?.message?.text || 'Não foi possível consultar a entrada KeePass.';
                return;
            }
            const reported = reply.profileEntry;
            const messages = {saved: 'A credencial está disponível.', partial: 'Há campos KeePass que precisam ser preenchidos.',
                empty: 'Os campos da credencial estão vazios.', missing: 'A entrada ainda não existe.'};
            status.textContent = messages[reported.state];
            if (reported.shared.length) status.textContent += ' Entrada compartilhada com ' + reported.shared.join(', ') + '.';
            if (group !== form) return;
            form.elements.credential_ticket.value = reported.ticket;
            const replace = selects.some(select => writableField(select) && reported.present.includes(select.value));
            form.querySelector('[data-mcp-profile-replace]').hidden = !replace;
            form.elements.replace_credentials.disabled = !replace;
        } catch {
            if (!controller.signal.aborted) status.textContent = 'Não foi possível consultar a entrada KeePass.';
        } finally {
            if (requests.get(group) === controller) {
                requests.delete(group);
                setBusy(button, false);
            }
        }
    });
})();
