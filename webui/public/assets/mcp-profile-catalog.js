(() => {
    const editors = 'form[data-mcp-profile-editor]';
    const fieldSelector = '[data-mcp-profile-field]';
    const referenceFields = ['name', 'credential_profile', 'credential_entry_path', 'customize_credential_entry_path'];
    const requests = new WeakMap();

    function setBusy(button, busy) {
        button.disabled = busy;
        button.setAttribute('aria-busy', String(busy));
    }

    function clearInspection(form) {
        requests.get(form)?.abort();
        requests.delete(form);
        setBusy(form.querySelector('[data-mcp-profile-inspect]'), false);
        form.elements.credential_ticket.value = '';
        form.elements.replace_credentials.checked = false;
        form.elements.replace_credentials.disabled = true;
        form.querySelector('[data-mcp-profile-replace]').hidden = true;
        form.querySelector('[data-mcp-profile-status]').textContent = '';
    }

    function writableField(select) {
        return select.dataset.mcpProfileWritable.split(' ').includes(select.value);
    }

    function updateSecretFields(form) {
        for (const select of form.querySelectorAll(fieldSelector)) {
            const name = select.dataset.mcpProfileField;
            const input = form.elements.namedItem(name);
            const writable = writableField(select);
            input.closest('[data-mcp-profile-secret]').hidden = !writable;
            input.disabled = !writable;
            if (!writable) input.value = '';
        }
    }

    document.addEventListener('input', ({target}) => {
        if (!target.form?.matches(editors) || !(referenceFields.includes(target.name) || target.matches(fieldSelector))) return;
        clearInspection(target.form);
        if (target.matches(fieldSelector)) updateSecretFields(target.form);
    });

    document.addEventListener('reset', ({target}) => {
        if (!target.matches(editors)) return;
        clearInspection(target);
        queueMicrotask(() => updateSecretFields(target));
    });

    document.addEventListener('click', async ({target}) => {
        const button = target.closest('[data-mcp-profile-inspect]');
        if (!button) return;
        const form = button.form;
        const {name, credential_profile: vault, credential_entry_path: entry,
            customize_credential_entry_path: customize, revision, action, csrf} = form.elements;
        if (!name.reportValidity() || !vault.reportValidity() || (customize.checked && !entry.reportValidity())) return;

        clearInspection(form);
        const controller = new AbortController();
        requests.set(form, controller);
        setBusy(button, true);
        const status = form.querySelector('[data-mcp-profile-status]');
        status.textContent = 'Consultando entrada KeePass…';
        const [section, operation] = action.value.split(':');
        const selects = [...form.querySelectorAll(fieldSelector)];
        const body = new URLSearchParams({action: section + ':inspect', editor_action: operation,
            csrf: csrf.value, revision: revision.value, name: name.value.trim(), credential_profile: vault.value,
            credential_entry_path: entry.value.trim(),
            customize_credential_entry_path: customize.checked ? '1' : '0'});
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
            form.elements.credential_ticket.value = reported.ticket;
            const replace = selects.some(select => writableField(select) && reported.present.includes(select.value));
            form.querySelector('[data-mcp-profile-replace]').hidden = !replace;
            form.elements.replace_credentials.disabled = !replace;
        } catch {
            if (!controller.signal.aborted) status.textContent = 'Não foi possível consultar a entrada KeePass.';
        } finally {
            if (requests.get(form) === controller) {
                requests.delete(form);
                setBusy(button, false);
            }
        }
    });
})();
