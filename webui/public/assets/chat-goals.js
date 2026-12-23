import { positionChatPopover } from './chat-menu.js';

const statuses = Object.freeze({
    active: 'Ativa', paused: 'Pausada', blocked: 'Bloqueada', complete: 'Concluída',
    usageLimited: 'Limite de uso atingido', budgetLimited: 'Orçamento atingido',
});
const labels = Object.freeze({
    set: 'Definir meta', edit: 'Salvar alteração', pause: 'Pausar meta',
    resume: 'Retomar meta', clear: 'Remover meta',
});
const number = new Intl.NumberFormat('pt-BR');
const resumable = new Set(['paused', 'blocked', 'usageLimited']);
const validCount = (value) => Number.isSafeInteger(value) && value >= 0;
const owns = (object, key) => Object.hasOwn(object, key);

export function bindChatGoals(chat, { input, request, endpoint, consumeCommand, startConversation, specialistAccepted }) {
    const button = chat.querySelector('[data-chat-goal-open]');
    const popup = chat.querySelector('[data-chat-goal-panel]');
    const closeButton = chat.querySelector('[data-chat-goal-close]');
    const status = chat.querySelector('[data-chat-goal-feedback]');
    const specialist = chat.querySelector('[data-chat-goal-specialist]');
    const recreate = chat.querySelector('[data-chat-goal-recreate]');
    const retry = chat.querySelector('[data-chat-goal-retry]');
    const summary = chat.querySelector('[data-chat-goal-summary]');
    const summaryStatus = chat.querySelector('[data-chat-goal-status]');
    const usage = chat.querySelector('[data-chat-goal-usage]');
    const actions = chat.querySelectorAll('[data-chat-goal-action]');
    const form = chat.querySelector('[data-chat-goal-form]');
    const objectiveInput = chat.querySelector('[data-chat-goal-input]');
    const save = chat.querySelector('[data-chat-goal-save]');
    const confirmation = chat.querySelector('[data-chat-goal-confirm]');
    const confirmationLabel = chat.querySelector('[data-chat-goal-confirm-label]');
    const confirmationObjective = chat.querySelector('[data-chat-goal-confirm-objective]');
    const confirmBack = chat.querySelector('[data-chat-goal-confirm-back]');
    const confirm = chat.querySelector('[data-chat-goal-confirm-submit]');
    const states = new WeakMap();
    const hasPopover = typeof popup.showPopover === 'function';
    let thread;
    let panel;
    let poll;
    let prefetch;
    let prefetchNeeded = false;

    function cancelPrefetch() {
        prefetch?.cancel();
        prefetch = undefined;
    }

    function prefetchGoal(owner, visible) {
        if (!visible || !chat.isConnected || document.hidden || !owner || owner.deleted) {
            cancelPrefetch();
            return;
        }
        if (!prefetchNeeded || prefetch || !owner.loaded || owner.mutating || owner.record.sync_pending) return;
        const state = goalState(owner);
        const start = () => {
            prefetch = undefined;
            if (thread !== owner || !chat.isConnected || !chat.getClientRects().length || document.hidden
                || owner.deleted || owner.mutating || owner.record.sync_pending) return;
            prefetchNeeded = false;
            void read(owner, state, { priority: 'low' });
        };
        if (typeof window.requestIdleCallback === 'function') {
            const id = window.requestIdleCallback(start, { timeout: 1500 });
            prefetch = { cancel: () => window.cancelIdleCallback(id) };
        } else {
            const id = setTimeout(start, 200);
            prefetch = { cancel: () => clearTimeout(id) };
        }
    }

    function canEdit(owner) {
        return Boolean(owner && !owner.deleted && !owner.record.archived && !owner.record.sync_pending && !owner.mutating
            && (owner.id || !owner.sending));
    }

    function goalState(owner) {
        let state = states.get(owner);
        if (!state) {
            state = { snapshot: undefined, message: '', error: '' };
            states.set(owner, state);
        }
        return state;
    }

    function position() {
        if (panel) positionChatPopover(popup, button, 432);
    }

    function close(restore = false) {
        if (!panel) return;
        const previous = panel;
        panel = undefined;
        clearTimeout(poll);
        previous.listeners.abort();
        if (hasPopover && popup.matches(':popover-open')) popup.hidePopover();
        popup.hidden = true;
        button.setAttribute('aria-expanded', 'false');
        if (restore && previous.trigger.isConnected && !previous.trigger.disabled) previous.trigger.focus({ preventScroll: true });
    }

    function render(state) {
        if (thread && states.get(thread) === state) syncButton();
        if (!panel || panel.state !== state) return;
        const { snapshot, mutation } = state;
        const goal = snapshot?.goal;
        const available = snapshot?.available === true;
        const pending = snapshot?.pending === true;
        const busy = Boolean(mutation || pending);
        const editable = canEdit(panel.thread) && !busy && (!snapshot || available);
        status.textContent = state.error || (mutation ? 'Enviando alteração…'
            : pending ? 'Aguardando o Codex aplicar a alteração…' : state.message
            || (snapshot && !available ? 'O Codex configurado não disponibilizou metas para esta conversa.' : ''));
        retry.hidden = !state.retry;
        const participant = panel.proposal?.action === 'set' ? panel.proposal.target
            : goal ? goal.specialist ?? snapshot.specialist : panel.thread.specialistDraft?.target;
        specialist.hidden = !participant;
        specialist.textContent = participant ? 'Responsável · ' + participant.name + ' · ' + participant.work_id : '';
        recreate.hidden = !goal || !state.recreate || panel.mode === 'confirm';
        recreate.disabled = !editable;
        summary.hidden = panel.mode === 'confirm' || !goal;
        summaryStatus.textContent = owns(statuses, goal?.status) ? statuses[goal.status] : 'Estado desconhecido';
        const progress = [];
        if (validCount(goal?.tokens_used)) {
            const used = number.format(goal.tokens_used);
            progress.push(validCount(goal.token_budget) ? used + ' de ' + number.format(goal.token_budget) + ' tokens' : used + ' tokens');
        }
        if (validCount(goal?.time_used_seconds)) {
            const seconds = goal.time_used_seconds;
            progress.push(seconds >= 60 ? number.format(Math.floor(seconds / 60)) + ' min' : number.format(seconds) + ' s');
        }
        usage.textContent = progress.join(' · ');
        for (const control of actions) {
            const action = control.dataset.chatGoalAction;
            control.hidden = action === 'pause' ? goal?.status !== 'active'
                : action === 'resume' ? !resumable.has(goal?.status) : false;
            control.disabled = !editable || !available;
        }
        form.hidden = panel.mode !== 'form';
        objectiveInput.readOnly = !editable;
        save.textContent = goal ? labels.edit : labels.set;
        save.disabled = !editable || !available;
        confirmation.hidden = panel.mode !== 'confirm' || !available;
        confirm.disabled = !editable;
        confirm.textContent = panel.thread.id ? 'Confirmar' : 'Criar conversa e iniciar meta';
        confirmBack.disabled = Boolean(mutation);
        if (panel.proposal) {
            const { action, objective: proposed } = panel.proposal;
            confirmationLabel.textContent = action === 'set' && goal
                ? 'Substituir a meta atual e reiniciar os contadores de tempo e tokens?' : labels[action] + '?';
            confirmationObjective.textContent = proposed ?? (action === 'clear' ? goal?.objective ?? '' : '');
            confirmationObjective.hidden = !confirmationObjective.textContent;
        }
        position();
    }

    function chooseForm(state, value = '') {
        panel.mode = 'form';
        panel.dirty = false;
        objectiveInput.value = value;
        objectiveInput.setCustomValidity('');
        render(state);
        objectiveInput.focus({ preventScroll: true });
    }

    function propose(state, action, text = undefined, target = panel?.thread.specialistDraft?.target) {
        if (!panel || panel.state !== state) return;
        if (state.snapshot?.available !== true || state.snapshot.pending || state.mutation || !canEdit(panel.thread)) return;
        if (!panel.thread.id && action !== 'set') {
            state.error = 'Ainda não há uma meta para esta conversa.';
            render(state);
            return;
        }
        if (typeof text === 'string' && Array.from(text).length > 4000) {
            state.error = 'O objetivo pode ter até 4.000 caracteres.';
            render(state);
            return;
        }
        const goal = state.snapshot.goal;
        if ((action === 'pause' && goal?.status !== 'active')
            || (action === 'resume' && !resumable.has(goal?.status)) || (action === 'clear' && !goal)) {
            state.error = 'O estado da meta não permite esta ação.';
            render(state);
            return;
        }
        state.error = '';
        state.message = '';
        if (typeof text === 'string') {
            objectiveInput.value = text;
            panel.dirty = true;
            if (!panel.thread.id) state.draftObjective = text;
        }
        panel.proposal = { action, objective: text, expectedRevision: goal?.revision, from: panel.mode, target };
        if (action === 'pause' || action === 'resume') {
            void mutate();
            return;
        }
        panel.mode = 'confirm';
        render(state);
        confirmBack.focus({ preventScroll: true });
    }

    function applyIntent(state) {
        if (panel?.state !== state || !panel.intent || state.snapshot?.available !== true || state.snapshot.pending || state.error) return;
        const intent = panel.intent;
        panel.intent = undefined;
        const goal = state.snapshot.goal;
        if (intent.action === 'edit') {
            if (!panel.dirty) chooseForm(state, goal?.objective ?? state.draftObjective ?? '');
        } else if (intent.action) propose(state, intent.action, intent.objective);
        else if (!intent.action && !panel.dirty) chooseForm(state, goal?.objective ?? '');
    }

    function readLater(owner, state) {
        if (panel?.state !== state) return;
        clearTimeout(poll);
        if (!state.snapshot?.pending && state.snapshot?.goal?.status !== 'active') return;
        poll = setTimeout(() => { void read(owner, state, { preserveError: true }); }, state.snapshot.pending ? 1100 : 4000);
    }

    function applySnapshot(owner, state, response) {
        if (typeof response?.available !== 'boolean' || (!owns(response, 'goal') && response.pending !== true)) {
            throw new Error('invalid_goal_response');
        }
        state.snapshot = owns(response, 'goal') ? response : { ...response, goal: state.snapshot?.goal ?? null };
        state.retry = false;
        state.error = typeof response.error?.message === 'string' ? response.error.message
            : response.error ? 'O Codex não conseguiu aplicar a alteração.' : '';
        if (response.error?.code === 'goal_specialist_changed') state.recreate = true;
        if (!response.pending && state.pendingSpecialist) {
            if (response.available && !state.error) specialistAccepted(owner, state.pendingSpecialist);
            state.pendingSpecialist = null;
        }
        if (owner.id && !response.pending && response.available && !state.error) delete state.draftObjective;
        if (!response.pending && state.pendingCommand) {
            if (!state.error && response.available) consumeCommand(owner, state.pendingCommand);
            state.pendingCommand = undefined;
        }
        if (panel?.state === state && panel.mode === 'form' && !panel.dirty && !panel.intent) {
            objectiveInput.value = state.snapshot.goal?.objective ?? state.draftObjective ?? '';
            objectiveInput.setCustomValidity('');
        }
        applyIntent(state);
        readLater(owner, state);
    }

    async function read(owner, state, { preserveError = false, priority = 'auto' } = {}) {
        if (state.request || state.mutation) return;
        const version = state.version;
        const readRequest = owner.id
            ? request(endpoint(owner) + '?goal=1', undefined, 'GET', { timeoutMs: 12000, priority })
            : request('/api/conversations/options?extensions=1', undefined, 'GET', { timeoutMs: 12000, priority })
                .then(options => ({ available: options.goals?.available === true, goal: null }));
        state.request = readRequest;
        if (!preserveError) state.error = '';
        state.retry = false;
        render(state);
        const error = state.error;
        try {
            const result = await readRequest;
            if (state.version !== version) return;
            applySnapshot(owner, state, result);
            if (preserveError && !state.error) state.error = error;
        } catch {
            if (state.version === version) {
                state.error = 'Não foi possível consultar a meta da conversa.';
                state.retry = true;
            }
        } finally {
            state.request = undefined;
            render(state);
        }
    }

    function open(owner, trigger, intent = {}, command = '') {
        if (!owner || owner.deleted) return false;
        cancelPrefetch();
        prefetchNeeded = false;
        close();
        const state = goalState(owner);
        panel = { thread: owner, trigger, intent: intent.action ? intent : undefined, command, state,
                  listeners: new AbortController(), mode: 'form', dirty: false };
        objectiveInput.value = state.snapshot?.goal?.objective ?? state.draftObjective ?? '';
        objectiveInput.setCustomValidity('');
        state.message = '';
        state.error = '';
        popup.hidden = false;
        if (hasPopover) popup.showPopover();
        button.setAttribute('aria-expanded', 'true');
        const listeners = { signal: panel.listeners.signal };
        document.addEventListener('pointerdown', (event) => {
            if (!popup.contains(event.target) && !button.contains(event.target)) close();
        }, listeners);
        window.addEventListener('resize', position, listeners);
        window.visualViewport?.addEventListener('resize', position, listeners);
        window.visualViewport?.addEventListener('scroll', position, listeners);
        closeButton.focus({ preventScroll: true });
        applyIntent(state);
        render(state);
        objectiveInput.focus({ preventScroll: true });
        void read(owner, state, { preserveError: !owner.id });
        return true;
    }

    async function mutate() {
        const current = panel;
        let owner = current.thread;
        const { state, proposal } = current;
        if (state.mutation || state.snapshot?.pending || !proposal || !canEdit(owner)) return;
        const { action, objective: text, expectedRevision } = proposal;
        const payload = { action, confirm: true };
        if (action === 'set' && proposal.target) {
            payload.specialist_id = proposal.target.specialist_id;
            payload.work_id = proposal.target.work_id;
        }
        if (typeof text === 'string') payload.objective = text;
        if (typeof expectedRevision === 'string' && /^[0-9a-f]{64}$/.test(expectedRevision)) {
            payload.expected_revision = expectedRevision;
        }
        state.mutation = true;
        state.version = (state.version ?? 0) + 1;
        state.error = '';
        render(state);
        try {
            const submit = (conversation) => request(endpoint(conversation) + '?goal=1', payload, 'POST', { timeoutMs: 12000 });
            const result = owner.id ? await submit(owner) : await startConversation(owner, created => {
                owner = created;
                current.thread = created;
                states.set(created, state);
            }, submit);
            state.pendingCommand = current.command;
            state.recreate = false;
            if (action === 'set') state.pendingSpecialist = proposal.target;
            if (panel === current) {
                panel.proposal = undefined;
                panel.intent = undefined;
                panel.mode = 'form';
                if (action === 'set' || action === 'edit' || action === 'clear') panel.dirty = false;
            }
            applySnapshot(owner, state, result);
            if (!result.pending && !state.error && result.available) state.message = action === 'clear' ? 'Meta removida.' : 'Meta atualizada.';
        } catch (error) {
            if (error.code === 'goal_specialist_changed') state.recreate = true;
            state.error = error.code === 'recording_in_progress' ? 'Conclua ou descarte a gravação antes de iniciar a meta.'
                : error.code === 'goal_specialist_changed' ? 'As instruções mudaram. Recrie a meta para usar a versão atual.'
                : error.code === 'specialist_unavailable' ? 'O trabalho selecionado está indisponível. Revise o catálogo.'
                : error.code === 'goal_conflict' || error.code === 'goal_confirmation_required'
                ? 'A meta mudou. Confira o estado atual e confirme a ação novamente.'
                : error.code === 'goal_unavailable' ? 'O Codex não disponibilizou metas neste momento.'
                    : error.code === 'goal_busy' ? 'A conversa está executando outro trabalho. Consulte a meta antes de tentar novamente.'
                        : 'Não foi possível confirmar a alteração. Consulte o estado atual antes de tentar novamente.';
            if (panel === current) {
                current.proposal = undefined;
                current.mode = 'form';
            }
        } finally {
            state.mutation = false;
            render(state);
            if (panel === current) objectiveInput.focus({ preventScroll: true });
        }
        if (state.error && panel === current && !state.snapshot?.pending) {
            await state.request?.catch(() => {});
            if (panel === current) void read(owner, state, { preserveError: true });
        }
    }

    button.addEventListener('click', () => {
        if (panel) close(true);
        else open(thread, button);
    });
    closeButton.addEventListener('click', () => close(true));
    recreate.addEventListener('click', () => {
        const snapshot = panel?.state.snapshot;
        if (snapshot?.goal) propose(panel.state, 'set', snapshot.goal.objective, snapshot.goal.specialist ?? snapshot.specialist ?? null);
    });
    retry.addEventListener('click', () => {
        if (panel) void read(panel.thread, panel.state);
    });
    popup.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            close(true);
        }
    });
    popup.addEventListener('focusout', (event) => {
        if (event.relatedTarget && event.relatedTarget !== button && !popup.contains(event.relatedTarget)) close();
    });
    for (const control of actions) {
        control.addEventListener('click', () => {
            if (!panel) return;
            const { state } = panel;
            propose(state, control.dataset.chatGoalAction);
        });
    }
    objectiveInput.addEventListener('input', () => {
        if (panel) {
            panel.dirty = true;
            if (!panel.thread.id) panel.state.draftObjective = objectiveInput.value;
        }
        objectiveInput.setCustomValidity('');
    });
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!panel) return;
        const value = objectiveInput.value.trim();
        if (!value) {
            objectiveInput.setCustomValidity('Digite o objetivo da meta.');
            objectiveInput.reportValidity();
            return;
        }
        propose(panel.state, panel.state.snapshot?.goal ? 'edit' : 'set', value);
    });
    confirmBack.addEventListener('click', () => {
        const { state, proposal } = panel;
        panel.mode = proposal.from;
        panel.proposal = undefined;
        render(state);
        (panel.mode === 'form' ? objectiveInput : closeButton).focus({ preventScroll: true });
    });
    confirm.addEventListener('click', () => { if (panel) void mutate(); });

    function syncButton() {
        const active = thread && states.get(thread)?.snapshot?.goal?.status === 'active';
        button.dataset.chatGoalActive = String(Boolean(active));
        button.title = active ? 'Meta ativa da conversa' : 'Meta da conversa';
        button.setAttribute('aria-label', button.title);
    }

    return {
        close,
        refresh(owner) {
            if (owner === thread && states.has(owner)) void read(owner, states.get(owner));
        },
        sync(owner, visible) {
            if (owner !== thread) {
                cancelPrefetch();
                prefetchNeeded = Boolean(owner);
            }
            if (panel && (owner !== panel.thread || !visible || owner?.deleted)) close();
            thread = owner;
            syncButton();
            button.disabled = !owner || Boolean(owner.record.archived || owner.mutating || !owner.id && owner.sending);
            if (panel) render(panel.state);
            prefetchGoal(owner, visible);
        },
        command(owner, value) {
            const command = /^\/goal(?:[ \t]+(.+))?$/isu.exec(value.trim());
            if (!command || !owner || owner.record.archived) return false;
            const suffix = command[1]?.trim();
            const action = suffix?.toLocaleLowerCase('pt-BR');
            const intent = ['edit', 'pause', 'resume', 'clear'].includes(action) ? { action }
                : suffix ? { action: 'set', objective: suffix } : {};
            if (popup.hidden || panel?.command !== value) open(owner, input, intent, value);
            return true;
        },
    };
}
