import { positionChatPopover } from './chat-menu.js';

const number = new Intl.NumberFormat('pt-BR');
const percent = new Intl.NumberFormat('pt-BR', { style: 'percent', maximumFractionDigits: 1 });
const validCount = (value) => Number.isSafeInteger(value) && value >= 0;
const stepStatus = { pending: 'Pendente', inProgress: 'Em andamento', completed: 'Concluído' };
const fileKind = { added: 'Adicionado', modified: 'Modificado', deleted: 'Excluído', renamed: 'Renomeado' };

export function sameTelemetry(left, right) {
    return left === right || JSON.stringify(left ?? null) === JSON.stringify(right ?? null);
}

function changeCounts(added, removed) {
    if (!validCount(added) || !validCount(removed) || (!added && !removed)) return '';
    return `+${number.format(added)} −${number.format(removed)}`;
}

function setLabel(element, value) {
    element.textContent = value;
    element.hidden = !value;
}

function changedFiles(message) {
    const files = message?.turn_details?.files;
    return Array.isArray(files) ? files.filter((file) =>
        typeof file?.id === 'string' && typeof file.path === 'string' && file.path.length > 0) : [];
}

export function bindChatTelemetry(chat, { clone, endpoint, request, openChanges, closePanel, refreshContext }) {
    const contextButton = chat.querySelector('[data-chat-context-open]');
    const contextPopover = chat.querySelector('[data-chat-context-usage]');
    const contextFill = chat.querySelector('[data-chat-context-fill]');
    const contextPercent = chat.querySelector('[data-chat-context-percent]');
    const contextEmpty = chat.querySelector('[data-chat-context-empty]');
    const contextValues = chat.querySelector('[data-chat-context-values]');
    const contextUsed = chat.querySelector('[data-chat-context-used]');
    const contextWindow = chat.querySelector('[data-chat-context-window]');
    const contextMeter = chat.querySelector('[data-chat-context-meter]');
    const details = chat.querySelector('[data-chat-region="files"]');
    const tabs = chat.querySelector('[data-chat-details-switch]');
    const views = details.querySelectorAll('[data-chat-details-view]');
    const list = chat.querySelector('[data-chat-changes-list]');
    const filesEmpty = chat.querySelector('[data-chat-changes-empty]');
    const diffDialog = chat.querySelector('[data-chat-diff-dialog]');
    const diffTitle = chat.querySelector('[data-chat-diff-title]');
    const diffClose = chat.querySelector('[data-chat-diff-close]');
    const diffStatus = chat.querySelector('[data-chat-diff-status]');
    const diffRetry = chat.querySelector('[data-chat-diff-retry]');
    const diffOutput = chat.querySelector('[data-chat-diff-output]');
    const diffText = chat.querySelector('[data-chat-diff-text]');
    let activeDiff;
    let visibleChanges;
    let contextThread;

    function positionContext() {
        if (contextPopover.matches(':popover-open')) positionChatPopover(contextPopover, contextButton, 280);
    }

    contextPopover.addEventListener('toggle', (event) => {
        if (event.newState !== 'open') return;
        positionContext();
        refreshContext(contextThread);
    });
    window.addEventListener('resize', positionContext);
    window.visualViewport?.addEventListener('resize', positionContext);
    window.visualViewport?.addEventListener('scroll', positionContext);
    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing
            || !contextPopover.matches(':popover-open')) return;
        event.preventDefault();
        contextPopover.hidePopover();
        contextButton.focus({ preventScroll: true });
    }, true);

    function renderPlan(entry, item, completed) {
        const plan = item.turn_details?.plan;
        if (sameTelemetry(entry.renderedPlan, plan)) return;
        entry.renderedPlan = plan;
        const steps = Array.isArray(plan?.steps) ? plan.steps.filter((step) =>
            typeof step?.step === 'string' && Object.hasOwn(stepStatus, step.status)) : [];
        if (!steps.length) {
            entry.plan?.remove();
            delete entry.plan;
            return;
        }
        if (!entry.plan) {
            entry.plan = clone('[data-chat-turn-plan-template]');
            entry.plan.open = !completed;
            entry.turn.insertBefore(entry.plan, entry.comments?.node ?? null);
        }
        const finished = steps.filter((step) => step.status === 'completed').length;
        entry.plan.querySelector('[data-chat-turn-plan-progress]').textContent = `${finished} de ${steps.length}`;
        setLabel(entry.plan.querySelector('[data-chat-turn-plan-explanation]'),
            typeof plan.explanation === 'string' ? plan.explanation : '');
        entry.plan.querySelector('[data-chat-turn-plan-steps]').replaceChildren(...steps.map(({ step, status }) => {
            const row = document.createElement('li');
            const label = document.createElement('span');
            label.className = 'chat-turn-step-status';
            label.dataset.state = status;
            label.textContent = stepStatus[status];
            const title = document.createElement('span');
            title.textContent = step;
            row.append(title, label);
            return row;
        }));
    }

    function renderSummary(entry, thread, message) {
        const files = changedFiles(message);
        if (!files.length) {
            entry.changes?.remove();
            delete entry.changes;
            return;
        }
        if (!entry.changes) {
            const button = clone('[data-chat-turn-changes-template]');
            button.addEventListener('click', () => openChanges(thread, button.dataset.chatTurnChangesFor, button));
            entry.changes = button;
        }
        entry.changes.dataset.chatTurnChangesFor = message.id;
        entry.changes.querySelector('[data-chat-turn-changes-label]').textContent =
            files.length === 1 ? '1 arquivo alterado' : `${number.format(files.length)} arquivos alterados`;
        let added = 0;
        let removed = 0;
        for (const file of files) {
            added += file.added ?? NaN;
            removed += file.removed ?? NaN;
        }
        setLabel(entry.changes.querySelector('[data-chat-turn-changes-counts]'), changeCounts(added, removed));
    }

    function renderContext(active) {
        if (contextThread !== active || contextButton.closest('[inert]')) contextPopover.hidePopover();
        contextThread = active;
        const context = active?.contextUsage;
        const hasUsage = validCount(context?.used_tokens);
        const hasWindow = validCount(context?.context_window) && context.context_window > 0;
        const percentage = hasUsage && hasWindow && typeof context.percent_used === 'number'
            && context.percent_used >= 0 && context.percent_used <= 100 ? context.percent_used : null;
        const percentLabel = percentage === null ? '' : percent.format(percentage / 100);
        contextButton.disabled = !active;
        const label = percentLabel ? `Contexto da conversa, ${percentLabel} em uso` : 'Contexto da conversa';
        contextButton.setAttribute('aria-label', label);
        contextButton.title = label;
        contextFill.toggleAttribute('hidden', !(percentage > 0));
        contextFill.setAttribute('stroke-dasharray', `${percentage ?? 0} 100`);
        setLabel(contextPercent, percentLabel);
        contextEmpty.hidden = hasUsage;
        contextValues.hidden = !hasUsage;
        contextUsed.textContent = hasUsage ? `${number.format(context.used_tokens)} tokens` : '';
        contextWindow.textContent = hasWindow ? `${number.format(context.context_window)} tokens` : '';
        contextWindow.parentElement.hidden = !hasWindow;
        contextMeter.hidden = percentage === null;
        contextMeter.value = percentage ?? 0;
        if (percentage !== null) contextMeter.setAttribute('aria-valuetext', `${percentLabel} em uso`);
        positionContext();
    }

    async function loadDiff(target) {
        const { thread, messageId, file } = target;
        target.controller?.abort();
        const controller = new AbortController();
        target.controller = controller;
        const timeout = setTimeout(() => controller.abort(), 10000);
        diffStatus.textContent = 'Consultando diferenças…';
        diffRetry.hidden = true;
        diffOutput.hidden = true;
        diffText.textContent = '';
        try {
            const { file: result } = await request(
                `${endpoint(thread)}/${encodeURIComponent(messageId)}?change=${encodeURIComponent(file.id)}`,
                undefined, 'GET', { signal: controller.signal }
            );
            if (activeDiff !== target || target.controller !== controller || !diffDialog.open) return;
            if (result?.id !== file.id || typeof result.diff !== 'string') throw new Error('invalid_diff');
            const displayLimit = 12000;
            const lines = document.createDocumentFragment();
            let inHunk = false;
            for (const [index, line] of result.diff.slice(0, displayLimit).split('\n').entries()) {
                if (index > 0) lines.append('\n');
                if (line.startsWith('diff --git ')) inHunk = false;
                if (line.startsWith('@@ ')) inHunk = true;
                if (inHunk && (line.startsWith('+') || line.startsWith('-'))) {
                    const changedLine = document.createElement('span');
                    changedLine.className = line.startsWith('+') ? 'chat-diff-added' : 'chat-diff-removed';
                    changedLine.textContent = line;
                    lines.append(changedLine);
                } else {
                    lines.append(line);
                }
            }
            diffText.replaceChildren(lines);
            diffOutput.hidden = !diffText.textContent;
            diffStatus.textContent = result.truncated || result.diff.length > displayLimit ? 'Exibição parcial das diferenças.'
                : diffOutput.hidden ? 'Nenhuma diferença de texto disponível.' : '';
        } catch (error) {
            if (activeDiff !== target || target.controller !== controller || !diffDialog.open) return;
            diffStatus.textContent = error.status === 404
                ? 'As diferenças deste arquivo não estão mais disponíveis.'
                : 'Não foi possível carregar as diferenças do arquivo.';
            diffRetry.hidden = error.status === 404;
        } finally {
            clearTimeout(timeout);
        }
    }

    function openDiff(thread, messageId, file, button) {
        activeDiff = { thread, messageId, file, button };
        diffTitle.textContent = file.path;
        diffTitle.title = file.path;
        diffDialog.showModal();
        void loadDiff(activeDiff);
    }

    function dismissDiff(restoreFocus = true) {
        if (!activeDiff) return;
        const { controller, button, file } = activeDiff;
        activeDiff = undefined;
        controller?.abort();
        if (diffDialog.open) diffDialog.close();
        diffText.textContent = '';
        if (!restoreFocus) return;
        requestAnimationFrame(() => {
            if (diffDialog.open || !chat.isConnected) return;
            const replacement = [...list.querySelectorAll('[data-chat-changed-file]')]
                .find((item) => item.dataset.chatChangedFile === file.id);
            const trigger = button.isConnected ? button : replacement ?? closePanel;
            trigger.focus({ preventScroll: true });
        });
    }

    diffClose.addEventListener('click', () => dismissDiff());
    diffDialog.addEventListener('cancel', (event) => {
        event.preventDefault();
        dismissDiff();
    });
    diffDialog.addEventListener('close', () => { if (!diffDialog.open) dismissDiff(); });
    diffRetry.addEventListener('click', () => {
        if (!activeDiff) return;
        diffClose.focus({ preventScroll: true });
        void loadDiff(activeDiff);
    });

    function renderFile(thread, messageId, file) {
        const row = document.createElement('li');
        const interactive = file.has_diff === true;
        const card = document.createElement(interactive ? 'button' : 'div');
        card.className = 'chat-changed-file';
        const path = document.createElement('bdi');
        path.className = 'chat-changed-path';
        path.textContent = file.path;
        const meta = document.createElement('span');
        meta.className = 'chat-changed-meta';
        const kind = Object.hasOwn(fileKind, file.kind) ? fileKind[file.kind] : 'Alterado';
        const notes = [kind, changeCounts(file.added, file.removed)];
        if (typeof file.previous_path === 'string' && file.previous_path) notes.push(`De ${file.previous_path}`);
        if (!interactive) notes.push('Diferenças indisponíveis');
        else if (file.truncated) notes.push('Diferenças parciais');
        meta.textContent = notes.filter(Boolean).join(' · ');
        card.append(path, meta);
        if (interactive) {
            card.type = 'button';
            card.dataset.chatChangedFile = file.id;
            card.setAttribute('aria-haspopup', 'dialog');
            card.addEventListener('click', () => openDiff(thread, messageId, file, card));
        }
        row.append(card);
        return row;
    }

    function renderDetails({ view, visible, active, messageId, showTabs }) {
        details.dataset.chatDetailsActive = view;
        for (const panel of views) panel.hidden = panel.dataset.chatDetailsView !== view;
        tabs.hidden = !showTabs || !visible;
        for (const button of tabs.querySelectorAll('[data-chat-details-tab]')) {
            button.setAttribute('aria-pressed', String(button.dataset.chatDetailsTab === view));
        }
        renderContext(active);

        const thread = visible && view === 'changes' ? active : undefined;
        let message = thread?.messages.get(messageId);
        if (thread && !messageId) {
            for (const item of thread.messages.values()) {
                if (item.role === 'user' && (!message || item.sequence > message.sequence) && changedFiles(item).length) message = item;
            }
        }
        if (!thread && !visibleChanges) return;
        if (activeDiff && (activeDiff.thread !== thread || activeDiff.messageId !== message?.id)) dismissDiff(false);
        const files = changedFiles(message);
        if (visibleChanges?.thread === thread && visibleChanges?.messageId === message?.id
            && sameTelemetry(visibleChanges.files, files)) return;
        visibleChanges = thread ? { thread, messageId: message?.id, files } : undefined;
        const focused = document.activeElement?.dataset?.chatChangedFile;
        list.replaceChildren(...files.map((file) => renderFile(thread, message.id, file)));
        filesEmpty.hidden = files.length > 0;
        filesEmpty.textContent = messageId ? 'Nenhuma alteração de arquivo registrada neste turno.'
            : 'Nenhuma alteração de arquivo registrada no histórico carregado.';
        if (focused && thread) {
            const replacement = [...list.querySelectorAll('[data-chat-changed-file]')].find((item) => item.dataset.chatChangedFile === focused);
            (replacement ?? closePanel).focus({ preventScroll: true });
        }
    }

    return { dismissDiff, renderDetails, renderPlan, renderSummary };
}
