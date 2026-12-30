import { notifyChat } from './chat-notifications.js';

export function positionChatPopover(popup, anchor, maxWidth) {
    const rect = anchor.getBoundingClientRect();
    const viewport = window.visualViewport;
    const leftEdge = viewport?.offsetLeft ?? 0;
    const rightEdge = leftEdge + (viewport?.width ?? document.documentElement.clientWidth);
    const topEdge = viewport?.offsetTop ?? 0;
    const bottomEdge = topEdge + (viewport?.height ?? document.documentElement.clientHeight);
    const gutter = 8;
    const above = rect.top - topEdge;
    const below = bottomEdge - rect.bottom;
    const placeAbove = above >= below;
    const width = Math.max(0, Math.min(maxWidth, rightEdge - leftEdge - 2 * gutter));
    const left = Math.max(leftEdge + gutter, Math.min(rect.left, rightEdge - width - gutter));
    popup.style.width = width + 'px';
    popup.style.left = left + 'px';
    popup.style.maxHeight = Math.max(0, (placeAbove ? above : below) - gutter * 2) + 'px';
    popup.style.top = (placeAbove ? Math.max(topEdge + gutter, rect.top - gutter - popup.offsetHeight) : rect.bottom + gutter) + 'px';
}

function bindMenuKeyboard(menu, close) {
    const items = () => [...menu.querySelectorAll('[role^="menuitem"]:not(:disabled):not([hidden])')];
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
    return items;
}

export function bindConversationMenu(chat, actions) {
    const toggle = chat.querySelector('[data-chat-conversation-menu]');
    const menu = chat.querySelector('[data-chat-menu]');
    const title = chat.querySelector('[data-chat-title]');
    if (!toggle || !menu) return;

    const items = bindMenuKeyboard(menu, close);
    let viewportListeners;

    function fit() {
        if (menu.hidden) return;
        const viewport = window.visualViewport;
        const bottom = viewport ? viewport.offsetTop + viewport.height : document.documentElement.clientHeight;
        menu.style.setProperty('--chat-conversation-menu-max-height', `${Math.max(0, bottom - menu.getBoundingClientRect().top - 8)}px`);
    }

    function close(focus = false) {
        if (menu.hidden) return;
        viewportListeners?.abort();
        menu.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        if (focus && !toggle.disabled) toggle.focus({ preventScroll: true });
    }

    function open(last = false) {
        if (toggle.disabled) return;
        menu.hidden = false;
        fit();
        viewportListeners?.abort();
        viewportListeners = new AbortController();
        const options = { signal: viewportListeners.signal };
        window.addEventListener('resize', fit, options);
        window.visualViewport?.addEventListener('resize', fit, options);
        window.visualViewport?.addEventListener('scroll', fit, options);
        document.addEventListener('portal:section', () => close(), options);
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
    menu.addEventListener('click', (event) => {
        const target = event.target.closest('[data-chat-menu-action]');
        if (!target || target.disabled) return;
        close(true);
        actions[target.dataset.chatMenuAction]?.();
    });
    title?.addEventListener('dblclick', () => {
        if (toggle.disabled) return;
        close();
        actions.rename?.();
    });
    menu.parentElement.addEventListener('focusout', (event) => {
        if (!menu.parentElement.contains(event.relatedTarget)) close();
    });
    chat.addEventListener('pointerdown', (event) => {
        if (!menu.parentElement.contains(event.target)) close();
    });
    return close;
}

export function bindThreadContextMenu(chat, { findThread, isArchived, isBusy = () => false, actions }) {
    const catalogue = chat.querySelector('[data-chat-region="threads"]');
    const menu = chat.querySelector('[data-chat-thread-menu]');
    const archive = menu.querySelector('[data-chat-thread-menu-action="archive"]');
    const restore = menu.querySelector('[data-chat-thread-menu-action="restore"]');
    const edits = menu.querySelectorAll('[data-chat-thread-menu-action]:not([data-chat-thread-menu-action="files"])');
    const supportsPopover = typeof menu.showPopover === 'function';
    const toggleSelector = '[data-chat-thread-menu-toggle]';
    const items = bindMenuKeyboard(menu, close);
    let trigger;
    let listeners;

    function close(focus = false) {
        if (!trigger) return;
        const previous = trigger;
        trigger = null;
        listeners?.abort();
        if (supportsPopover && menu.matches(':popover-open')) menu.hidePopover();
        menu.hidden = true;
        previous.setAttribute('aria-expanded', 'false');
        if (focus && previous.getClientRects().length) previous.focus({ preventScroll: true });
    }

    function targetThread(button) {
        const id = button?.closest('[data-chat-item]')?.querySelector('[data-chat-thread]')?.dataset.chatThread;
        return id ? findThread(id) : undefined;
    }

    function position() {
        if (!trigger) return;
        const anchor = trigger.getBoundingClientRect();
        const viewport = document.documentElement;
        const margin = 8;
        const below = anchor.bottom + 6;
        const left = Math.max(margin, Math.min(anchor.right - menu.offsetWidth, viewport.clientWidth - menu.offsetWidth - margin));
        const top = below + menu.offsetHeight <= viewport.clientHeight - margin ? below : anchor.top - menu.offsetHeight - 6;
        const origin = supportsPopover ? { left: 0, top: 0 } : chat.getBoundingClientRect();
        menu.style.setProperty('--chat-thread-menu-left', `${left - origin.left}px`);
        menu.style.setProperty('--chat-thread-menu-top', `${Math.max(margin, top) - origin.top}px`);
    }

    function sync() {
        if (!trigger) return;
        const thread = targetThread(trigger);
        if (!thread || !trigger.getClientRects().length || trigger.closest('[inert]')) {
            close();
            return;
        }
        archive.hidden = isArchived(thread);
        restore.hidden = !archive.hidden;
        const busy = isBusy(thread);
        for (const item of edits) item.disabled = busy;
        menu.setAttribute('aria-label', trigger.getAttribute('aria-label'));
        position();
    }

    function open(button, last = false) {
        if (!button || button.disabled || !targetThread(button)) return;
        close();
        trigger = button;
        menu.hidden = false;
        if (supportsPopover) menu.showPopover();
        sync();
        if (!trigger) return;
        button.setAttribute('aria-expanded', 'true');
        items().at(last ? -1 : 0)?.focus({ preventScroll: true });

        listeners = new AbortController();
        const options = { signal: listeners.signal };
        document.addEventListener('pointerdown', (event) => {
            if (!menu.contains(event.target) && !trigger?.contains(event.target)) close();
        }, options);
        catalogue.addEventListener('scroll', position, { ...options, capture: true });
        window.addEventListener('resize', sync, options);
        document.addEventListener('portal:section', () => close(), options);
    }

    catalogue.addEventListener('click', (event) => {
        const button = event.target.closest(toggleSelector);
        if (!button) return;
        if (button === trigger) close(true);
        else open(button);
    });
    catalogue.addEventListener('dblclick', (event) => {
        const button = event.target.closest('[data-chat-thread]');
        if (!button || button.disabled) return;
        const thread = findThread(button.dataset.chatThread);
        if (!thread || isBusy(thread)) return;
        close();
        actions.rename(thread);
    });
    catalogue.addEventListener('contextmenu', (event) => {
        const button = event.target.closest('[data-chat-item]')?.querySelector(toggleSelector);
        if (!button || button.disabled) return;
        event.preventDefault();
        open(button);
    });
    catalogue.addEventListener('keydown', (event) => {
        const keyboardMenu = event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey);
        const arrowMenu = ['ArrowDown', 'ArrowUp'].includes(event.key) && event.target.matches(toggleSelector);
        if (!keyboardMenu && !arrowMenu) return;
        const button = event.target.closest('[data-chat-item]')?.querySelector(toggleSelector);
        if (!button || button.disabled) return;
        event.preventDefault();
        open(button, event.key === 'ArrowUp');
    });
    menu.addEventListener('focusout', (event) => {
        if (!menu.contains(event.relatedTarget) && event.relatedTarget !== trigger) close();
    });
    menu.addEventListener('click', (event) => {
        const item = event.target.closest('[data-chat-thread-menu-action]');
        const thread = targetThread(trigger);
        if (!item || item.disabled || !thread) return;
        const button = trigger;
        close(true);
        actions[item.dataset.chatThreadMenuAction]?.(thread, button);
    });
    return { close, sync };
}

export function bindCatalogueMode(chat, onMode) {
    const showArchived = chat.querySelector('[data-chat-show-archived]');
    const showActive = chat.querySelector('[data-chat-show-active]');
    const title = chat.querySelector('[data-chat-catalogue-title]');
    const search = chat.querySelector('[data-chat-search]');
    const searchBar = search.parentElement;
    const searchOpen = chat.querySelector('[data-chat-search-open]');
    const searchClear = chat.querySelector('[data-chat-search-clear]');
    function showSearch(visible) {
        searchBar.hidden = !visible;
        searchOpen.setAttribute('aria-expanded', String(visible));
    }
    searchOpen.addEventListener('click', () => {
        showSearch(true);
        search.focus({ preventScroll: true });
    });
    searchBar.addEventListener('focusout', (event) => {
        if (!searchBar.contains(event.relatedTarget) && !search.value.trim()) showSearch(false);
    });
    searchClear.addEventListener('click', () => {
        search.value = '';
        search.focus({ preventScroll: true });
        search.dispatchEvent(new Event('input', { bubbles: true }));
    });
    showArchived.addEventListener('click', () => onMode(true));
    showActive.addEventListener('click', () => onMode(false));
    return (archived, focus = false) => {
        title.textContent = archived ? 'Arquivadas' : 'Conversas';
        search.placeholder = archived ? 'Buscar arquivadas' : 'Buscar conversas';
        search.setAttribute('aria-label', search.placeholder);
        searchOpen.setAttribute('aria-label', search.placeholder);
        searchOpen.title = search.placeholder;
        if (!search.value) showSearch(false);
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

export function bindModelPreferences(chat, { load, save, connectionMessage, projectDefaults }) {
    const dialog = chat.querySelector('[data-chat-model-dialog]');
    const form = dialog.querySelector('[data-chat-model-form]');
    const modelSelect = dialog.querySelector('[data-chat-model-select]');
    const effortSelect = dialog.querySelector('[data-chat-effort-select]');
    const speedSelect = dialog.querySelector('[data-chat-speed-select]');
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

    function inherited(value, source) {
        if (source) return value ? `Herdar do ${source} (${value})` : `Herdar do ${source}`;
        return value ? `Herdar padrão (${value})` : 'Herdar padrão';
    }

    function executionChanged() {
        const record = target.original;
        return target.model !== (record.model ?? '') || target.effort !== (record.reasoning_effort ?? '')
            || target.speed !== (record.service_tier ?? '');
    }

    function render({ resetEffort = false } = {}) {
        if (!target) return;
        const { catalog, model, loading, saving } = target;
        const models = catalog?.available ? catalog.models : [];
        const project = projectDefaults?.(target.thread);
        const defaults = project ? { ...catalog?.defaults, ...project.values } : target.thread.record.execution_defaults ?? catalog?.defaults;
        const source = (key) => project && (Object.hasOwn(project.values, key) ? 'projeto' : 'sistema');
        const selectedModel = models.find(({ id }) => id === (model || defaults?.model));
        const efforts = selectedModel?.reasoning_efforts ?? [];
        const speeds = selectedModel?.service_tiers ?? [];
        if (resetEffort && !efforts.includes(target.effort)) target.effort = '';
        if (resetEffort && target.speed !== 'default' && !speeds.some(({ id }) => id === target.speed)) target.speed = '';
        setChoices(modelSelect, [['', inherited(defaults?.model, source('model'))], ...models.map(({ id }) => [id, id])], model);
        const instanceEffort = defaults?.reasoning_effort;
        const defaultEffort = selectedModel && !efforts.includes(instanceEffort) ? selectedModel.default_reasoning_effort : instanceEffort;
        setChoices(effortSelect, [['', inherited(effortLabel(defaultEffort), source('reasoning_effort'))], ...efforts.map((id) => [id, effortLabel(id)])], target.effort);
        const defaultSpeed = speeds.find(({ id }) => id === defaults?.service_tier);
        setChoices(speedSelect, [['', inherited(defaultSpeed?.label || 'Padrão', source('service_tier'))], ['default', 'Padrão'],
            ...speeds.map(({ id, label }) => [id, label || id])], target.speed);
        const editable = catalog?.editable === true;
        const canReset = Boolean(target.thread.record.model || target.thread.record.reasoning_effort || target.thread.record.service_tier);
        const inheritedValues = !model && !target.effort && !target.speed;
        const validSpeed = !target.speed || target.speed === 'default' || speeds.some(({ id }) => id === target.speed);
        const valid = inheritedValues ? editable || canReset
            : editable && (!model || selectedModel) && (!target.effort || efforts.includes(target.effort)) && validSpeed;
        modelSelect.disabled = effortSelect.disabled = loading || saving || (!editable && !canReset);
        speedSelect.disabled = modelSelect.disabled || (!speeds.length && !target.speed);
        const canSaveExecution = !loading && valid;
        submit.disabled = saving || !canSaveExecution;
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
            request.retry = payload.editable && (!payload.available || payload.stale || payload.refreshing);
            if (!payload.editable) notice('Preferências de execução indisponíveis.', 'warning');
            else if (!payload.available) notice('Catálogo indisponível. Você pode voltar ao padrão.', 'warning');
            else if (request.model && !payload.models.some(({ id }) => id === request.model)) {
                notice(`O modelo salvo (${request.model}) saiu do catálogo. Escolha outro modelo ou herde o padrão.`, 'warning');
            } else if (payload.stale || payload.refreshing) notice('Exibindo o último catálogo disponível.', 'warning');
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
    speedSelect.addEventListener('change', () => {
        target.speed = speedSelect.value;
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
        const fields = {};
        if (executionChanged()) Object.assign(fields, {
            model: request.model || null, reasoning_effort: request.effort || null, service_tier: request.speed || null,
        });
        if (!Object.keys(fields).length) {
            dialog.close();
            return;
        }
        request.saving = true;
        notice();
        render();
        try {
            await save(request.thread, fields, request.revision);
            if (target === request) {
                dialog.close();
                const anchor = request.thread.id ? '[data-chat-conversation-menu]' : '[data-chat-model-open]';
                notifyChat(chat.querySelector(anchor), { kind: 'success', text: 'Preferências da conversa salvas.' }, { key: 'chat-model' });
            }
        } catch (error) {
            if (target !== request) return;
            if (error.code === 'revision_conflict' && error.conversation?.id === request.thread.id) {
                const { revision, model, reasoning_effort: effort } = request.thread.record;
                request.revision = revision;
                notice(`A conversa foi alterada. Configuração atual: ${model || 'modelo padrão'}, ${effortLabel(effort) || 'esforço padrão'}. Confira antes de salvar outra vez.`, 'warning');
            } else if (error.code === 'execution_options_loading') {
                request.retry = true;
                notice('Carregando modelos. Tente salvar novamente em instantes.', 'warning');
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
        const { revision, model, reasoning_effort: effort, service_tier: speed } = thread.record;
        target = { thread, revision, original: thread.record, model: model ?? '', effort: effort ?? '', speed: speed ?? '',
            loading: false, saving: false };
        render();
        dialog.showModal();
        void loadCatalog();
    };
}

export function bindConversationPreferences(chat, { save, connectionMessage }) {
    const dialog = chat.querySelector('[data-chat-customize-dialog]');
    const form = dialog.querySelector('[data-chat-customize-form]');
    const comments = dialog.querySelector('[data-chat-comments-select]');
    const summary = dialog.querySelector('[data-chat-summary-select]');
    const execution = dialog.querySelector('[data-chat-execution-select]');
    const instructions = dialog.querySelector('[data-chat-conversation-instructions]');
    const cancel = dialog.querySelector('[data-chat-customize-cancel]');
    const submit = dialog.querySelector('[data-chat-customize-save]');
    const controls = [comments, summary, execution, instructions, cancel, submit];
    let target;

    function notice(text = '', kind = 'error') {
        notifyChat(comments, { kind, text }, { key: 'chat-customize', dialog });
    }

    cancel.addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
        if (!dialog.open) target = undefined;
    });
    dialog.addEventListener('cancel', (event) => {
        if (target?.saving) event.preventDefault();
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const request = target;
        if (!request || request.saving) return;
        const fields = {};
        if ((comments.value === 'true') !== (request.original.show_activity === true)) fields.show_activity = comments.value === 'true';
        if (summary.value !== (request.original.reasoning_summary ?? 'none')) fields.reasoning_summary = summary.value;
        if ((execution.value === 'true') !== (request.original.show_execution === true)) fields.show_execution = execution.value === 'true';
        if (instructions.value.trim() !== (request.original.instructions ?? '')) fields.instructions = instructions.value.trim() || null;
        if (!Object.keys(fields).length) {
            dialog.close();
            return;
        }
        request.saving = true;
        controls.forEach(control => { control.disabled = true; });
        notice();
        try {
            await save(request.thread, fields, request.revision);
            if (target === request) {
                dialog.close();
                notifyChat(chat.querySelector('[data-chat-conversation-menu]'), { kind: 'success', text: 'Preferências da conversa salvas.' }, { key: 'chat-customize' });
            }
        } catch (error) {
            if (target !== request) return;
            if (error.code === 'revision_conflict' && error.conversation?.id === request.thread.id) {
                request.revision = error.conversation.revision;
                request.original = error.conversation;
                notice('A conversa foi alterada. Confira as preferências antes de salvar outra vez.', 'warning');
            } else notice(connectionMessage(error));
        } finally {
            request.saving = false;
            controls.forEach(control => { control.disabled = false; });
        }
    });
    return (thread) => {
        target = { thread, revision: thread.record.revision, original: thread.record, saving: false };
        comments.value = String(thread.record.show_activity === true);
        summary.value = thread.record.reasoning_summary ?? 'none';
        execution.value = String(thread.record.show_execution === true);
        instructions.value = thread.record.instructions || '';
        notice();
        dialog.showModal();
    };
}
