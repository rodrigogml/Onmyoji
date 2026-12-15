(() => {
    const editors = 'form[data-mcp-todoist-editor]';
    const referenceFields = ['name', 'credential_profile', 'credential_field', 'credential_entry_path', 'customize_credential_entry_path'];
    const requests = new WeakMap();

    function setBusy(button, busy) {
        button.disabled = busy;
        button.setAttribute('aria-busy', String(busy));
    }

    function clearInspection(form) {
        requests.get(form)?.abort();
        requests.delete(form);
        setBusy(form.querySelector('[data-mcp-todoist-inspect]'), false);
        form.elements.token_ticket.value = '';
        form.elements.replace_token.checked = false;
        form.elements.replace_token.disabled = true;
        form.querySelector('[data-mcp-todoist-replace]').hidden = true;
        form.querySelector('[data-mcp-todoist-status]').textContent = '';
    }

    function updateTokenField(form) {
        const writable = form.elements.credential_field.value === 'password';
        form.querySelector('[data-mcp-todoist-token]').hidden = !writable;
        form.elements.token.disabled = !writable;
        if (!writable) form.elements.token.value = '';
    }

    document.addEventListener('input', ({target}) => {
        if (!target.form?.matches(editors) || !referenceFields.includes(target.name)) return;
        clearInspection(target.form);
        if (target.name === 'credential_field') updateTokenField(target.form);
    });

    document.addEventListener('reset', ({target}) => {
        if (!target.matches(editors)) return;
        clearInspection(target);
        queueMicrotask(() => updateTokenField(target));
    });

    document.addEventListener('click', async ({target}) => {
        const button = target.closest('[data-mcp-todoist-inspect]');
        if (!button) return;
        const form = button.form;
        const {name, credential_profile: vault, credential_entry_path: entry, credential_field: field,
            customize_credential_entry_path: customize, revision, action, csrf} = form.elements;
        if (!name.reportValidity() || !vault.reportValidity() || (customize.checked && !entry.reportValidity())) return;

        clearInspection(form);
        const controller = new AbortController();
        requests.set(form, controller);
        setBusy(button, true);
        const status = form.querySelector('[data-mcp-todoist-status]');
        status.textContent = 'Consultando entrada KeePass…';
        const body = new URLSearchParams({action: 'mcp-todoist:inspect', editor_action: action.value.split(':')[1],
            csrf: csrf.value, revision: revision.value, name: name.value.trim(), credential_profile: vault.value,
            credential_entry_path: entry.value.trim(), credential_field: field.value,
            customize_credential_entry_path: customize.checked ? '1' : '0'});
        try {
            const response = await fetch(form.getAttribute('action'), {
                method: 'POST', headers: {'Accept': 'application/json'}, body, signal: controller.signal,
            });
            const reply = await response.json().catch(() => null);
            if (controller.signal.aborted || !form.isConnected) return;
            if (!response.ok || !reply?.todoistEntry) {
                status.textContent = reply?.message?.text || 'Não foi possível consultar a entrada KeePass.';
                return;
            }
            const reported = reply.todoistEntry;
            const messages = {saved: 'A entrada contém um token.', empty: 'O campo está vazio.', missing: 'A entrada ainda não existe.'};
            status.textContent = messages[reported.state];
            if (reported.shared.length) status.textContent += ' Entrada compartilhada com ' + reported.shared.join(', ') + '.';
            form.elements.token_ticket.value = reported.ticket;
            const replace = reported.state === 'saved' && field.value === 'password';
            form.querySelector('[data-mcp-todoist-replace]').hidden = !replace;
            form.elements.replace_token.disabled = !replace;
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
