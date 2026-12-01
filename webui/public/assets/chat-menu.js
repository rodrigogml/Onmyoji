import { notifyChat } from './chat-notifications.js';

export function bindConversationMenu(chat, actions) {
    const toggle = chat.querySelector('[data-chat-conversation-menu]');
    const menu = chat.querySelector('[data-chat-menu]');
    if (!toggle || !menu) return;

    function items() {
        return [...menu.querySelectorAll('[data-chat-menu-action]:not(:disabled):not([hidden])')];
    }

    function close(focus = false) {
        if (menu.hidden) return;
        menu.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        if (focus && !toggle.disabled) toggle.focus({ preventScroll: true });
    }

    function open(last = false) {
        if (toggle.disabled) return;
        menu.hidden = false;
        toggle.setAttribute('aria-expanded', 'true');
        items().at(last ? -1 : 0)?.focus({ preventScroll: true });
    }

    toggle.addEventListener('click', () => {
        if (menu.hidden) open();
        else close(true);
    });
    toggle.addEventListener('keydown', (event) => {
        if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
        event.preventDefault();
        open(event.key === 'ArrowUp');
    });
    menu.addEventListener('keydown', (event) => {
        const choices = items();
        const index = choices.indexOf(document.activeElement);
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            close(true);
        } else if (event.key === 'Tab') {
            close(true);
        } else if (choices.length && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
            event.preventDefault();
            const offset = event.key === 'ArrowDown' ? 1 : -1;
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? choices.length - 1
                : (index + offset + choices.length) % choices.length;
            choices[next].focus({ preventScroll: true });
        }
    });
    menu.addEventListener('click', (event) => {
        const target = event.target.closest('[data-chat-menu-action]');
        if (!target || target.disabled) return;
        close(true);
        actions[target.dataset.chatMenuAction]?.();
    });
    menu.parentElement.addEventListener('focusout', (event) => {
        if (!menu.parentElement.contains(event.relatedTarget)) close();
    });
    chat.addEventListener('pointerdown', (event) => {
        if (!menu.parentElement.contains(event.target)) close();
    });
    return close;
}

export function bindCatalogueMode(chat, onMode) {
    const showArchived = chat.querySelector('[data-chat-show-archived]');
    const showActive = chat.querySelector('[data-chat-show-active]');
    const title = chat.querySelector('[data-chat-catalogue-title]');
    const search = chat.querySelector('[data-chat-search]');
    showArchived.addEventListener('click', () => onMode(true));
    showActive.addEventListener('click', () => onMode(false));
    return (archived, focus = false) => {
        title.textContent = archived ? 'Arquivadas' : 'Conversas';
        search.placeholder = archived ? 'Buscar arquivadas' : 'Buscar conversas';
        search.setAttribute('aria-label', search.placeholder);
        showArchived.hidden = archived;
        showActive.hidden = !archived;
        if (focus) (archived ? showActive : showArchived).focus({ preventScroll: true });
    };
}

export function bindConversationLifecycle(chat, { apply, completed, failure }) {
    const dialog = chat.querySelector('[data-chat-lifecycle-dialog]');
    const form = dialog.querySelector('[data-chat-lifecycle-form]');
    const title = dialog.querySelector('[data-chat-lifecycle-title]');
    const effect = dialog.querySelector('[data-chat-lifecycle-effect]');
    const cancel = dialog.querySelector('[data-chat-lifecycle-cancel]');
    const submit = dialog.querySelector('[data-chat-lifecycle-confirm]');
    const labels = { archive: 'Arquivar', restore: 'Restaurar', delete: 'Excluir' };
    const effects = {
        archive: 'O histórico ficará em Conversas arquivadas. Restaure a conversa para enviar novas mensagens.',
        restore: 'A conversa voltará à lista de conversas ativas.',
        delete: 'A conversa e suas mensagens serão excluídas definitivamente.',
    };
    let target;

    function describe() {
        title.textContent = `${labels[target.action]} conversa?`;
        effect.textContent = `“${target.title}”. ${effects[target.action]}`;
        submit.textContent = labels[target.action];
    }

    cancel.addEventListener('click', () => dialog.close());
    dialog.addEventListener('cancel', (event) => {
        if (submit.disabled) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        if (!dialog.open) target = undefined;
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const operation = target;
        if (!operation || submit.disabled) return;
        submit.disabled = cancel.disabled = true;
        notifyChat(submit, null, { key: 'chat-lifecycle', dialog });
        try {
            const outcome = await apply(operation);
            dialog.close();
            completed(operation, outcome);
        } catch (error) {
            if (error.code === 'revision_conflict' && error.conversation?.id === operation.thread.id) {
                operation.revision = error.conversation.revision;
                operation.title = error.conversation.title;
                describe();
            }
            const kind = ['revision_conflict', 'conversation_busy'].includes(error.code) ? 'warning' : 'error';
            notifyChat(submit, { kind, text: failure(error) }, { key: 'chat-lifecycle', dialog });
        } finally {
            submit.disabled = cancel.disabled = false;
        }
    });
    return (action, thread, name, revision) => {
        target = { action, thread, title: name, revision };
        describe();
        dialog.showModal();
    };
}

export function bindModelPreferences(chat, { load, save, connectionMessage }) {
    const dialog = chat.querySelector('[data-chat-model-dialog]');
    const form = dialog.querySelector('[data-chat-model-form]');
    const modelSelect = dialog.querySelector('[data-chat-model-select]');
    const effortSelect = dialog.querySelector('[data-chat-effort-select]');
    const loadingStatus = dialog.querySelector('[data-chat-model-loading]');
    const retry = dialog.querySelector('[data-chat-model-retry]');
    const cancel = dialog.querySelector('[data-chat-model-cancel]');
    const submit = dialog.querySelector('[data-chat-model-save]');
    const effortLabels = { none: 'Nenhum', minimal: 'Mínimo', low: 'Baixo', medium: 'Médio', high: 'Alto', xhigh: 'Muito alto', max: 'Máximo' };
    let target;

    function effortLabel(id) {
        return Object.hasOwn(effortLabels, id) ? effortLabels[id] : id;
    }

    function notice(text = '', kind = 'error') {
        notifyChat(modelSelect, { kind, text }, { key: 'chat-model', dialog });
    }

    function setChoices(select, choices, value) {
        const options = choices.map(([id, label]) => new Option(label, id));
        if (value && !choices.some(([id]) => id === value)) {
            const missing = new Option(`${value} (indisponível)`, value);
            missing.disabled = true;
            options.push(missing);
        }
        select.replaceChildren(...options);
        select.value = value;
    }

    function inherited(value) {
        return value ? `Herdar padrão (${value})` : 'Herdar padrão';
    }

    function render({ resetEffort = false } = {}) {
        if (!target) return;
        const { catalog, model, loading, saving } = target;
        const models = catalog?.available ? catalog.models : [];
        const defaults = catalog?.defaults;
        const selectedModel = models.find(({ id }) => id === (model || defaults?.model));
        const efforts = selectedModel?.reasoning_efforts ?? [];
        if (resetEffort && !efforts.includes(target.effort)) target.effort = '';
        setChoices(modelSelect, [['', inherited(defaults?.model)], ...models.map(({ id }) => [id, id])], model);
        const instanceEffort = defaults?.reasoning_effort;
        const defaultEffort = selectedModel && !efforts.includes(instanceEffort) ? selectedModel.default_reasoning_effort : instanceEffort;
        setChoices(effortSelect, [['', inherited(effortLabel(defaultEffort))], ...efforts.map((id) => [id, effortLabel(id)])], target.effort);
        const editable = catalog?.editable === true;
        const canReset = Boolean(target.thread.record.model || target.thread.record.reasoning_effort);
        const inheritedValues = !model && !target.effort;
        const valid = inheritedValues ? editable || canReset
            : editable && (!model || selectedModel) && (!target.effort || efforts.includes(target.effort));
        modelSelect.disabled = effortSelect.disabled = loading || saving || (!editable && !canReset);
        submit.disabled = loading || saving || !valid;
        cancel.disabled = saving;
        retry.hidden = loading || saving || !target.retry;
        loadingStatus.hidden = !loading;
    }

    async function loadCatalog() {
        const request = target;
        if (!request || request.loading || request.saving) return;
        request.loading = true;
        request.catalog = null;
        notice();
        render();
        try {
            const deadline = Date.now() + 15000;
            let payload = await load({ refresh: true });
            while (target === request && payload.loading && Date.now() < deadline) {
                await new Promise(resolve => setTimeout(resolve, 650));
                if (target !== request) return;
                payload = await load();
            }
            if (target !== request) return;
            if (!Array.isArray(payload.models)) throw new Error('invalid_catalog');
            request.catalog = payload;
            request.retry = !payload.available && payload.editable;
            if (!payload.editable) notice('Preferências de execução indisponíveis.', 'warning');
            else if (!payload.available) notice('Catálogo indisponível. Você pode voltar ao padrão.', 'warning');
            else notice();
        } catch (error) {
            if (target !== request) return;
            request.catalog = null;
            request.retry = true;
            notice(connectionMessage(error));
        } finally {
            request.loading = false;
            if (target === request) render();
        }
    }

    modelSelect.addEventListener('change', () => {
        target.model = modelSelect.value;
        render({ resetEffort: true });
    });
    effortSelect.addEventListener('change', () => {
        target.effort = effortSelect.value;
        render();
    });
    cancel.addEventListener('click', () => dialog.close());
    retry.addEventListener('click', loadCatalog);
    dialog.addEventListener('close', () => {
        if (!dialog.open) target = undefined;
    });
    dialog.addEventListener('cancel', (event) => {
        if (target?.saving) event.preventDefault();
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const request = target;
        if (!request || submit.disabled) return;
        request.saving = true;
        notice();
        render();
        try {
            await save(request.thread, { model: request.model || null, reasoning_effort: request.effort || null }, request.revision);
            if (target === request) {
                dialog.close();
                notifyChat(chat.querySelector('[data-chat-conversation-menu]'), { kind: 'success', text: 'Preferências de execução salvas.' }, { key: 'chat-model' });
            }
        } catch (error) {
            if (target !== request) return;
            if (error.code === 'revision_conflict' && error.conversation?.id === request.thread.id) {
                const { revision, model, reasoning_effort: effort } = request.thread.record;
                request.revision = revision;
                notice(`Preferências atuais: ${model || 'modelo padrão'}, ${effortLabel(effort) || 'esforço padrão'}. Confira antes de salvar outra vez.`, 'warning');
            } else if (error.code === 'execution_options_unavailable') {
                request.retry = true;
                notice('Catálogo indisponível. Tente novamente ou volte ao padrão.', 'warning');
            } else if (error.status === 400 || error.status === 409) {
                request.retry = true;
                notice('A combinação não foi aceita. Consulte o catálogo e revise os valores.', 'warning');
            } else notice(connectionMessage(error));
        } finally {
            request.saving = false;
            if (target === request) render();
        }
    });

    return (thread) => {
        const { revision, model, reasoning_effort: effort } = thread.record;
        target = { thread, revision, model: model ?? '', effort: effort ?? '', loading: false, saving: false };
        render();
        dialog.showModal();
        void loadCatalog();
    };
}
