(() => {
    if (typeof fetch !== 'function') return;

    const formSelector = 'form[data-portal-form]';
    const dirty = new WeakSet();
    const dialogTriggers = new WeakMap();
    const pollFailures = new Map();
    let running = false;
    let pollTimer;

    function notify(message, dialog = null) {
        let region = dialog?.querySelector('[data-portal-dialog-messages]');
        if (dialog?.open && !region) {
            region = document.createElement('div');
            region.dataset.portalDialogMessages = '';
            region.setAttribute('aria-live', 'polite');
            dialog.prepend(region);
        }
        if (!dialog?.open) region = document.querySelector('[data-portal-messages]');
        if (!region) return;
        region.replaceChildren();
        if (!message?.text) return;
        const item = document.createElement('p');
        item.className = 'notice portal-message';
        if (message.kind === 'error' || message.kind === 'success') item.classList.add(`notice-${message.kind}`);
        item.setAttribute('role', message.kind === 'error' ? 'alert' : 'status');
        item.textContent = message.text;
        region.append(item);
    }

    function fieldKey(element) {
        if (!element.name || element.type === 'hidden' || !element.form) return '';
        const form = element.form;
        const key = form.id || [...form.querySelectorAll('input[type="hidden"]')]
            .filter((field) => !['csrf', 'revision', 'confirm'].includes(field.name))
            .map((field) => `${field.name}=${field.value}`).join('&');
        return key ? `${key}::${element.name}::${['radio', 'checkbox'].includes(element.type) ? element.value : ''}` : '';
    }

    function replacePart(current, next, submittedForm) {
        const controls = 'input:not([type="hidden"]),select,textarea,button';
        const fields = new Map([...next.querySelectorAll(controls)].map((field) => [fieldKey(field), field]));
        const active = document.activeElement;
        let focusTarget = null;
        for (const previous of current.querySelectorAll(controls)) {
            const key = fieldKey(previous);
            const replacement = previous.id ? [...next.querySelectorAll('[id]')].find((field) => field.id === previous.id) : fields.get(key);
            if (replacement && previous.form !== submittedForm && dirty.has(previous)) {
                if (['radio', 'checkbox'].includes(previous.type)) replacement.checked = previous.checked;
                else if (!(replacement instanceof HTMLSelectElement) || [...replacement.options].some((option) => option.value === previous.value)) {
                    replacement.value = previous.value;
                }
                dirty.add(replacement);
            }
            if (previous === active) focusTarget = replacement ?? null;
        }
        const disclosures = new Map([...current.querySelectorAll('details[id]')].map((item) => [item.id, item.open]));
        for (const item of next.querySelectorAll('details[id]')) {
            if (disclosures.has(item.id)) item.open = disclosures.get(item.id);
        }
        current.replaceWith(next);
        if (active && current.contains(active) && !next.closest('[hidden]')) {
            focusTarget ??= next.querySelector('button:not([disabled]), a[href], input:not([type="hidden"]):not([disabled])');
            focusTarget?.focus({ preventScroll: true });
        }
    }

    function applyFragments(reply, form) {
        if (!reply.markup || !Array.isArray(reply.fragments)) return;
        const next = new DOMParser().parseFromString(reply.markup, 'text/html');
        for (const name of reply.fragments) {
            if (typeof name !== 'string' || !/^[a-z][a-z0-9-]*$/.test(name)) continue;
            const current = document.getElementById(name);
            const replacement = next.getElementById(name);
            if (current?.dataset.portalFragment === name && replacement?.dataset.portalFragment === name) {
                replacePart(current, replacement, form);
            }
        }
        syncTabs();
    }

    function syncTabs() {
        for (const group of document.querySelectorAll('[data-portal-tabs]')) {
            const tabs = [...group.querySelectorAll('[data-portal-tab]')];
            if (tabs.length === 0) continue;
            const requested = new URL(location.href).searchParams.get('tab');
            const selected = tabs.find((tab) => tab.dataset.portalTab === requested) ?? tabs[0];
            for (const tab of tabs) {
                tab.setAttribute('aria-selected', String(tab === selected));
                tab.tabIndex = tab === selected ? 0 : -1;
            }
            for (const panel of group.querySelectorAll('[data-portal-panel]')) {
                panel.hidden = panel.dataset.portalPanel !== selected.dataset.portalTab;
            }
        }
    }

    function pollIdentifier(form) {
        return form.elements.namedItem('operation_id')?.value ?? '';
    }

    function schedulePoll() {
        clearTimeout(pollTimer);
        if (document.hidden || running) return;
        const form = [...document.querySelectorAll(`${formSelector}[data-portal-poll]`)]
            .find((candidate) => !candidate.closest('[hidden]') && (pollFailures.get(pollIdentifier(candidate)) ?? 0) < 3);
        if (form) pollTimer = setTimeout(() => submit(form, null, true), 1600);
    }

    async function submit(form, submitter, automatic = false) {
        if (!form.isConnected) return;
        if (running) {
            if (!automatic) notify({ kind: 'pending', text: 'Aguarde a consulta em andamento.' }, form.closest('dialog'));
            return;
        }
        const url = new URL(form.getAttribute('action') || location.href, location.href);
        if (url.origin !== location.origin) return;
        running = true;
        clearTimeout(pollTimer);
        const openId = submitter?.dataset.portalOpenDialog || form.dataset.portalOpenDialog;
        const dialog = (openId ? document.getElementById(openId) : form.closest('dialog'));
        if (dialog instanceof HTMLDialogElement && !dialog.open) {
            dialogTriggers.set(dialog, submitter);
            dialog.showModal();
        }
        const body = new URLSearchParams(new FormData(form, submitter || undefined));
        form.setAttribute('aria-busy', 'true');
        submitter?.setAttribute('aria-disabled', 'true');
        if (!automatic) notify({ kind: 'pending', text: 'Consultando o servidor…' }, dialog);
        const identifier = pollIdentifier(form);
        try {
            const response = await fetch(url, {
                method: 'POST', mode: 'same-origin', redirect: 'error',
                headers: { Accept: 'application/json' }, body,
            });
            const reply = await response.json();
            if (reply.ok || reply.conflict) applyFragments(reply, automatic || reply.conflict ? null : form);
            if (identifier) {
                if (reply.ok) pollFailures.delete(identifier);
                else pollFailures.set(identifier, (pollFailures.get(identifier) ?? 0) + 1);
            }
            if ((!automatic || reply.message?.kind !== 'pending') && (!dialog || dialog.open || !automatic)) notify(reply.message, dialog);
        } catch {
            if (identifier) pollFailures.set(identifier, (pollFailures.get(identifier) ?? 0) + 1);
            notify({ kind: 'error', text: 'Não foi possível confirmar o resultado. Consulte o estado antes de tentar novamente.' }, dialog);
        } finally {
            form.removeAttribute('aria-busy');
            submitter?.removeAttribute('aria-disabled');
            running = false;
            schedulePoll();
        }
    }

    document.addEventListener('input', (event) => {
        if (event.target.closest(formSelector)) dirty.add(event.target);
    });
    document.addEventListener('submit', (event) => {
        if (!event.target.matches(formSelector)) return;
        event.preventDefault();
        submit(event.target, event.submitter);
    });
    document.addEventListener('click', (event) => {
        const closer = event.target.closest('[data-portal-close-dialog]');
        if (closer) {
            closer.closest('dialog')?.close();
            return;
        }
        const tab = event.target.closest('a[data-portal-tab]');
        if (!tab || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (location.href !== tab.href) history.pushState(null, '', tab.href);
        syncTabs();
        schedulePoll();
    });
    document.addEventListener('keydown', (event) => {
        const current = event.target.closest('[data-portal-tab]');
        if (!current) return;
        if (event.key === ' ') {
            event.preventDefault();
            current.click();
            return;
        }
        const tabs = [...current.closest('[data-portal-tabs]').querySelectorAll('[data-portal-tab]')];
        const index = tabs.indexOf(current);
        const next = {
            ArrowRight: (index + 1) % tabs.length,
            ArrowLeft: (index + tabs.length - 1) % tabs.length,
            Home: 0,
            End: tabs.length - 1,
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        tabs[next].focus();
    });
    document.addEventListener('close', (event) => {
        const trigger = dialogTriggers.get(event.target);
        if (trigger?.isConnected) trigger.focus({ preventScroll: true });
    }, true);
    window.addEventListener('popstate', () => { syncTabs(); schedulePoll(); });
    document.addEventListener('visibilitychange', schedulePoll);
    syncTabs();
    schedulePoll();
})();
