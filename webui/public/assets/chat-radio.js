import { playWhenIdle, stopAutomatic } from './portal-media.js';

// A aba autora tem uma oportunidade por turno. Só a preferência sobrevive à recarga.
export function bindChatRadio(chat, getThread, readMessage) {
    const messages = chat.querySelector('[data-chat-region="messages"]');
    const view = chat.closest('[data-portal-chat]');
    const requests = new Map();
    const listeners = new AbortController();
    const { signal } = listeners;
    let focused;
    let revision = 0;

    function foreground() {
        const thread = getThread();
        if (!thread || thread.replyMode !== 'radio' || thread.record.archived || thread.deleted
            || thread.voiceAvailable === false || document.hidden || !document.hasFocus()
            || document.documentElement.hasAttribute('data-native-call')
            || messages.inert || !chat.getClientRects().length || view?.ariaBusy === 'true'
            || document.querySelector('dialog:modal, #settings-drawer[role="dialog"]')) return;
        return thread;
    }

    // Uma aba oculta não faz polling. Ao voltar, conferir o estado diretamente no
    // Gateway, inclusive quando o texto chegou em foco e só faltava a síntese.
    async function recheck(id, request) {
        const check = request.check = {};
        let running = false;
        try {
            const { message } = await readMessage(request.thread, request.reply ?? id);
            running = request.reply ? message.voice_state === 'pending' : ['pending', 'running'].includes(message.state);
        } catch { /* Sem confirmação de andamento, evitar uma reprodução tardia. */ }
        if (request.check !== check || requests.get(id) !== request) return;
        request.check = null;
        if (!running) requests.delete(id);
    }

    function sync() {
        const current = foreground();
        if (current === focused) return;
        focused = current;
        revision++;
        stopAutomatic();
        for (const [id, request] of requests) {
            if (request.thread === current) void recheck(id, request);
        }
    }

    function clear() {
        requests.clear();
        stopAutomatic();
    }

    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {attributeFilter: ['data-settings-modal']});
    if (view) observer.observe(view, {attributeFilter: ['aria-busy', 'hidden']});
    for (const event of ['focus', 'blur']) window.addEventListener(event, sync, {signal});
    for (const event of ['visibilitychange', 'portal:section', 'toggle']) {
        document.addEventListener(event, sync, {signal, capture: true});
    }
    window.addEventListener('pagehide', clear, {signal});
    view?.addEventListener('portal:chat-discard', () => {
        listeners.abort();
        observer.disconnect();
        clear();
    }, {once: true});

    return {
        sync,
        get revision() { return revision; },
        sent(thread, message, started) {
            if (message.reply_mode !== 'radio' || thread.replyMode !== 'radio' || requests.has(message.id)
                || !['pending', 'running'].includes(message.state)) return;
            const request = {thread};
            requests.set(message.id, request);
            if (started !== revision && foreground() === thread) void recheck(message.id, request);
        },
        cancel(id) { requests.delete(id); },
        disable(thread) {
            for (const [id, request] of requests) {
                if (request.thread === thread) requests.delete(id);
            }
            sync();
        },
        rendered(thread, replies) {
            if (!requests.size) return;
            for (const [id, reply] of replies) {
                const request = requests.get(id);
                if (request?.thread !== thread) continue;
                const message = thread.messages.get(reply);
                if (message.voice_state === 'pending' && request.reply === reply) continue;
                if (foreground() === thread && !request.check && message.reply_mode === 'radio') {
                    if (message.voice_state === 'pending') {
                        request.reply = reply;
                        continue;
                    }
                    if (message.voice_state === 'ready') {
                        const current = revision;
                        playWhenIdle(thread.messageNodes.get(reply)?.replyAudio,
                            () => revision === current && foreground() === thread);
                    }
                }
                requests.delete(id);
            }
        },
    };
}
