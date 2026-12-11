(() => {
    const editors = 'form[data-mcp-ssh-editor]';
    const previews = new WeakMap();
    const pending = new WeakMap();

    function setAuthMode(form) {
        const mode = form.elements.auth_mode.value;
        for (const panel of form.querySelectorAll('[data-mcp-ssh-auth]')) {
            const visible = panel.dataset.mcpSshAuth.split(' ').includes(mode);
            panel.hidden = !visible;
            panel.disabled = !visible;
        }
    }

    function discardPreview(form) {
        pending.get(form)?.abort();
        pending.delete(form);
        previews.delete(form);
        form.elements.host_ticket.value = '';
        form.querySelector('[data-mcp-ssh-preview]').hidden = true;
        form.querySelector('[data-mcp-ssh-accept]').checked = false;
        form.querySelector('[data-mcp-ssh-status]').textContent = '';
    }

    document.addEventListener('change', ({target}) => {
        if (target.matches('[data-mcp-ssh-editor] [name="auth_mode"]')) setAuthMode(target.form);
    });
    document.addEventListener('input', ({target}) => {
        if (target.matches('[data-mcp-ssh-editor] :is([name="host"], [name="port"], [name="name"])')) {
            discardPreview(target.form);
        }
    });
    document.addEventListener('reset', ({target}) => {
        if (!target.matches(editors)) return;
        discardPreview(target);
        queueMicrotask(() => setAuthMode(target));
    });

    document.addEventListener('submit', async event => {
        const form = event.target;
        if (!form.matches(editors)) return;
        const {host, port, name, csrf, revision, action, host_ticket: ticket} = form.elements;
        if (host.value.trim() === form.dataset.mcpSshHost && port.value.trim() === form.dataset.mcpSshPort) return;

        const accept = form.querySelector('[data-mcp-ssh-accept]');
        const status = form.querySelector('[data-mcp-ssh-status]');
        const preview = previews.get(form);
        if (preview?.expires > Date.now() && accept.checked) {
            ticket.value = preview.ticket;
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        if (pending.has(form)) return;
        if (preview?.expires > Date.now()) {
            status.textContent = 'Confirme a chave exibida para salvar o perfil.';
            accept.focus();
            return;
        }

        discardPreview(form);
        const request = new AbortController();
        pending.set(form, request);
        status.textContent = 'Consultando a chave do servidor SSH…';
        const body = new URLSearchParams({
            action: 'mcp-ssh:probe_host', editor_action: action.value.split(':')[1],
            host: host.value, port: port.value, name: name.value, csrf: csrf.value, revision: revision.value,
        });
        try {
            const response = await fetch(form.getAttribute('action'), {method: 'POST', headers: {'Accept': 'application/json'},
                body, signal: request.signal});
            const result = await response.json();
            if (!response.ok || !result.sshHostPreview?.ticket) {
                throw new Error(result.message?.text || 'Não foi possível consultar a chave SSH.');
            }
            if (request.signal.aborted || !form.isConnected) return;
            const data = result.sshHostPreview;
            previews.set(form, {ticket: data.ticket, expires: Date.now() + 290000});
            const panel = form.querySelector('[data-mcp-ssh-preview]');
            panel.querySelector('[data-mcp-ssh-fingerprint]').textContent = data.fingerprint;
            panel.querySelector('[data-mcp-ssh-algorithm]').textContent = data.algorithm;
            panel.hidden = false;
            status.textContent = '';
            accept.focus();
        } catch (error) {
            if (!request.signal.aborted) status.textContent = error.message;
        } finally {
            if (pending.get(form) === request) pending.delete(form);
        }
    }, true);
})();
