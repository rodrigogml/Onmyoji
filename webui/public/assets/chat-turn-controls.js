import { specialistName } from './chat-specialists.js';

/** A interrupção e a pausa pertencem à conversa observada, inclusive ao trocar de aba. */
export function bindTurnControls(chat, { active, request, conversationEndpoint, sync, refresh, feedback, goals }) {
    const stop = chat.querySelector('[data-chat-stop]');
    const paused = chat.querySelector('[data-chat-paused]');
    const resume = chat.querySelector('[data-chat-resume-queue]');
    const pauseStatus = chat.querySelector('[data-chat-pause-status]');
    const picker = chat.querySelector('[data-chat-queued-items]');
    const count = chat.querySelector('[data-chat-queued-count]');
    const preview = chat.querySelector('[data-chat-queued-preview]');
    const input = chat.querySelector('[data-chat-input]');
    let renderedItems;

    function snapshot(thread, page) {
        if (Object.hasOwn(page, 'turn_control')) {
            const endedGoal = thread.turnControl?.kind === 'goal' && page.turn_control?.kind !== 'goal';
            thread.turnControl = page.turn_control;
            if (endedGoal) goals.refresh(thread);
        }
        if (Object.hasOwn(page, 'queue_paused')) {
            thread.queuePaused = page.queue_paused;
            thread.queueRevision = page.queue_revision;
        }
        if (Array.isArray(page.queued_messages)) {
            thread.queuedItems = page.queued_messages;
            thread.queuedCount = page.queued_count ?? page.queued_messages.length;
        }
    }

    function selected(thread) {
        return thread?.queuedItems?.find(message => message.id === thread.selectedQueuedId) ?? thread?.queuedMessage;
    }

    // Atualize já a seleção local. A confirmação individual pode chegar antes da próxima página.
    function observe(thread, message, queued) {
        const items = thread.queuedItems;
        if (!items?.some(item => item.id === message.id)) return;
        if (queued) {
            thread.queuedItems = items.map(item => item.id === message.id ? message : item);
        } else {
            thread.queuedItems = items.filter(item => item.id !== message.id);
            thread.queuedCount--;
            if (thread.selectedQueuedId === message.id) thread.selectedQueuedId = undefined;
        }
        thread.queuedMessage = thread.queuedItems[0] ?? null;
    }

    function renderItems(thread) {
        const items = thread?.queuedItems ?? [];
        const total = thread?.queuedCount ?? items.length;
        count.hidden = total < 2;
        if (!count.hidden && count.textContent !== total + ' na fila') count.textContent = total + ' na fila';
        picker.hidden = items.length < 2;
        preview.hidden = !picker.hidden;
        if (picker.hidden) {
            if (renderedItems) picker.replaceChildren();
            renderedItems = undefined;
            return;
        }
        picker.disabled = Boolean(thread.queueAction || thread.recoveringDraft);
        if (renderedItems === items) return;
        renderedItems = items;
        const options = picker.options;
        for (const [index, message] of items.entries()) {
            const text = message.text.trim() || (message.attachments?.length === 1 ? '1 anexo' : message.attachments?.length + ' anexos');
            const recipient = message.specialist ? 'Para ' + specialistName(message.specialist, Boolean(thread.record.project_id)) + ' · ' : '';
            const label = (index + 1) + '. ' + recipient + text.slice(0, 120).replace(/\s+/g, ' ') + (text.length > 120 ? '…' : '');
            if (options[index]?.value !== message.id || options[index]?.label !== label) {
                options[index] = new Option(label, message.id);
            }
        }
        if (options.length > items.length) options.length = items.length;
        picker.value = selected(thread)?.id;
        picker.title = total > items.length ? 'Exibindo as primeiras ' + items.length + ' mensagens.' : 'Escolha uma mensagem para editar ou descartar.';
    }

    function render(thread) {
        const control = thread?.turnControl;
        const busy = thread?.turnRequest;
        const stopping = busy === 'stop' || control?.state === 'stopping';
        const uncertain = control?.state === 'uncertain';
        const waiting = control?.state === 'waiting_for_user';
        const writable = thread && !thread.record.sync_pending;
        const restoreFocus = stop.matches(':focus-visible') || resume.matches(':focus-visible');
        stop.hidden = !writable || !control || uncertain;
        stop.disabled = Boolean(busy) || (!waiting && control?.state !== 'running');
        stop.setAttribute('aria-busy', String(stopping));
        paused.hidden = !writable || !thread.queuePaused;
        const unavailable = thread?.queuedItems?.find(item => item.specialist_error) ?? (thread?.queuedMessage?.specialist_error && thread.queuedMessage);
        const notice = waiting ? 'Fila pausada até você responder à pergunta no chat.'
            : busy === 'resume-queue' ? 'Retomando fila…'
            : unavailable?.specialist_error === 'specialist_session_failure'
            ? 'Falha ao preparar a sessão. A mensagem continua na fila.' : unavailable
            ? (unavailable.specialist ? specialistName(unavailable.specialist, Boolean(thread.record.project_id)) : 'Especialista') + ' indisponível. Edite ou descarte a mensagem.' : 'Fila pausada';
        const resumeText = unavailable ? 'Tentar novamente' : 'Retomar fila';
        if (resume.textContent !== resumeText) resume.textContent = resumeText;
        if (pauseStatus.textContent !== notice) pauseStatus.textContent = notice;
        resume.hidden = waiting;
        resume.disabled = Boolean(waiting || busy || stopping || uncertain || thread?.sending || thread?.queueAction || thread?.recoveringDraft);
        if (restoreFocus && document.activeElement === document.body && writable) input.focus({ preventScroll: true });
        renderItems(thread);
        if (stopping) return 'Interrompendo…';
        if (waiting) return 'Aguardando resposta';
        if (uncertain) return control.interrupt_requested ? 'Verificando interrupção…' : 'Resultado incerto';
        if (control?.state === 'running') return 'Executando…';
        return '';
    }

    async function change(action) {
        const thread = active();
        const stopping = action === 'stop';
        const button = stopping ? stop : resume;
        if (!thread || thread.turnRequest || thread.deleted || button.disabled || button.hidden || thread.record.archived) return;
        const control = thread.turnControl;
        const body = stopping ? { token: control.token } : { revision: thread.queueRevision };
        const path = conversationEndpoint(thread.id) + '/' + action;
        thread.turnRequest = action;
        thread.historyRequest = null;
        thread.pendingHistoryEdge = null;
        sync();
        try {
            const result = await request(path, body, 'POST', { timeoutMs: 12000 });
            if (thread.deleted || active() !== thread) return;
            if (stopping && control.state === 'waiting_for_user') thread.reloadVisible = true;
            snapshot(thread, result);
        } catch (error) {
            const changed = error.code === 'turn_changed' || error.code === 'queue_changed';
            const text = changed ? 'A execução ou a fila mudou. Confira o estado atual.'
                : error.code === 'turn_busy' ? 'Aguarde a confirmação da parada antes de retomar a fila.'
                : 'Não foi possível confirmar a operação. Confira a conversa antes de tentar novamente.';
            feedback(thread, text, 'turn', 'error');
        } finally {
            thread.turnRequest = null;
            thread.historyRequest = null;
            if (active() === thread && !thread.deleted) {
                sync();
                void refresh(thread, { retrying: true });
            }
        }
    }

    picker.addEventListener('change', () => {
        const thread = active();
        if (!thread) return;
        thread.selectedQueuedId = picker.value;
        sync();
    });
    stop.addEventListener('click', () => void change('stop'));
    resume.addEventListener('click', () => void change('resume-queue'));
    return { snapshot, selected, observe, render };
}
