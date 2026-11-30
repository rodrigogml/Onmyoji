(() => {
    const chat = document.querySelector('[data-chat-live]');
    if (!chat) return;

    const list = chat.querySelector('[data-chat-live-list]');
    const listEmpty = chat.querySelector('[data-chat-live-list-empty]');
    const search = chat.querySelector('[data-chat-search]');
    const create = chat.querySelector('[data-chat-new]');
    const title = chat.querySelector('[data-chat-title]');
    const timeline = chat.querySelector('[data-chat-timeline]');
    const history = chat.querySelector('[data-chat-live-history]');
    const feedback = chat.querySelector('[data-chat-live-feedback]');
    const form = chat.querySelector('[data-chat-composer]');
    const input = form.querySelector('[data-chat-input]');
    const send = form.querySelector('[data-chat-send]');
    const retry = chat.querySelectorAll('[data-chat-live-retry]');
    const media = matchMedia('(max-width: 820px)');
    const clock = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' });
    const date = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: '2-digit' });
    const states = {
        accepted: 'Na fila', queued: 'Na fila', pending: 'Na fila',
        running: 'Em execução', active: 'Em execução',
        failed: 'Falhou', interrupted: 'Interrompida', cancelled: 'Cancelada',
        uncertain: 'Resultado incerto',
    };
    const liveStates = new Set(['accepted', 'queued', 'pending', 'running', 'active', 'uncertain']);
    const conversations = new Map();
    let active;
    let loadingList = false;
    let connected = false;
    let loadedList = false;
    let creating = false;
    let feedbackSource = '';

    class RequestError extends Error {
        constructor(status, code = '') {
            super(code || 'request_failed');
            this.status = status;
            this.code = code;
        }
    }

    async function request(path, body) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 6000);
        const headers = { Accept: 'application/json' };
        const options = { credentials: 'same-origin', cache: 'no-store', signal: controller.signal, headers };
        if (body !== undefined) {
            options.method = 'POST';
            options.body = JSON.stringify(body);
            headers['Content-Type'] = 'application/json';
            headers['X-CSRF-Token'] = chat.dataset.chatCsrf;
        }
        try {
            const response = await fetch(path, options);
            const payload = await response.json().catch(() => null);
            if (!response.ok || !payload) throw new RequestError(response.status, payload?.error?.code);
            return payload;
        } catch (error) {
            if (error instanceof RequestError) throw error;
            throw new RequestError(0);
        } finally {
            clearTimeout(timeout);
        }
    }

    function connectionMessage(error) {
        if (error.status === 401) return 'Sessão expirada. Entre novamente no painel.';
        if (error.status === 403) return 'Acesso recusado. Reabra a página para renovar a sessão.';
        return 'Gateway Web indisponível.';
    }

    function setFeedback(text = '', source = '', error = false) {
        feedbackSource = source;
        feedback.dataset.kind = error ? 'error' : 'status';
        feedback.hidden = !text;
        feedback.textContent = text;
    }

    function toggleRetry(enabled) {
        for (const button of retry) button.hidden = !enabled;
    }

    function readStorage(key) {
        try { return sessionStorage.getItem(key); } catch { return null; }
    }

    function writeStorage(key, value) {
        try {
            if (value === null) sessionStorage.removeItem(key);
            else sessionStorage.setItem(key, value);
        } catch { /* A conversa ainda funciona quando o navegador bloqueia armazenamento. */ }
    }

    function endpoint(thread) {
        return `/api/conversations/${encodeURIComponent(thread.id)}/messages`;
    }

    function clone(selector) {
        return chat.querySelector(selector).content.firstElementChild.cloneNode(true);
    }

    function setTime(element, value, includeDate = false) {
        const when = new Date(Number(value) * 1000);
        if (!value || !Number.isFinite(when.getTime())) return;
        const sameDay = when.toDateString() === new Date().toDateString();
        element.dateTime = when.toISOString();
        element.textContent = includeDate && !sameDay ? date.format(when) : clock.format(when);
    }

    function register(record) {
        let thread = conversations.get(record.id);
        if (!thread) {
            const row = clone('[data-chat-thread-template]');
            const control = row.querySelector('[data-chat-thread]');
            control.dataset.chatThread = record.id;
            thread = { id: record.id, row, control, draft: '', attempt: null, messages: new Map() };
            conversations.set(thread.id, thread);
        }
        thread.title = record.title || 'Nova conversa';
        thread.row.querySelector('[data-chat-thread-title]').textContent = thread.title;
        setTime(thread.row.querySelector('[data-chat-thread-time]'), record.updated_at, true);
        return thread;
    }

    function filter() {
        const normalize = (value) => value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('pt-BR');
        const query = normalize(search.value.trim());
        let count = 0;
        for (const thread of conversations.values()) {
            thread.row.hidden = !normalize(thread.title).includes(query);
            if (!thread.row.hidden) count++;
        }
        if (loadedList) {
            listEmpty.hidden = count > 0;
            listEmpty.textContent = query ? 'Nenhuma conversa encontrada.' : 'Nenhuma conversa ainda.';
        }
    }

    function syncControls() {
        create.disabled = !connected || loadingList || creating;
        input.disabled = !active;
        input.readOnly = Boolean(active?.sending);
        send.disabled = !active || active.sending || !input.value.trim();
    }

    function showPanel(panel, focus = true) {
        chat.dataset.chatPanel = panel;
        for (const region of chat.querySelectorAll('[data-chat-region]')) {
            const selected = region.dataset.chatRegion === panel;
            region.inert = media.matches && !selected;
            if (selected && media.matches && focus) region.focus({ preventScroll: true });
        }
    }

    function appendText(container, text) {
        const appendParagraph = (value) => {
            if (!value) return;
            const paragraph = document.createElement('p');
            paragraph.textContent = value;
            container.append(paragraph);
        };
        const fences = /^```([^\s`]*)[ \t]*\r?\n([\s\S]*?)^```[ \t]*$/gm;
        let start = 0;
        for (const block of text.matchAll(fences)) {
            appendParagraph(text.slice(start, block.index).trim());
            const code = clone('[data-chat-code-template]');
            code.querySelector('[data-chat-code-label]').textContent = block[1] || 'Código';
            code.querySelector('code').textContent = block[2];
            container.append(code);
            start = block.index + block[0].length;
        }
        appendParagraph(start ? text.slice(start).trim() : text);
    }

    function renderHistory(thread, stickToEnd = false) {
        const nearEnd = timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop < 80;
        const position = timeline.scrollTop;
        const rendered = document.createDocumentFragment();
        const items = thread ? [...thread.messages.values()].sort((left, right) => left.sequence - right.sequence) : [];
        for (const item of items) {
            const role = item.role === 'assistant' ? 'assistant' : 'user';
            const node = clone(`[data-chat-message-template='${role}']`);
            setTime(node.querySelector('[data-chat-message-time]'), item.created_at);
            appendText(node.querySelector('[data-chat-message-text]'), item.text);
            const label = node.querySelector('[data-chat-message-state]');
            if (role === 'user' && Object.hasOwn(states, item.state)) {
                label.hidden = false;
                label.dataset.state = item.state;
                label.textContent = states[item.state];
            }
            rendered.append(node);
        }
        if (!rendered.childNodes.length) {
            const empty = document.createElement('p');
            empty.className = 'chat-empty';
            empty.textContent = thread
                ? (thread.loaded ? 'Escreva uma mensagem para começar.' : 'Carregando mensagens…')
                : (loadedList ? 'Crie uma conversa para começar.' : 'Carregando conversas…');
            rendered.append(empty);
        }
        history.replaceChildren(rendered);
        timeline.scrollTop = stickToEnd || nearEnd ? timeline.scrollHeight : position;
    }

    function rememberThread(thread, navigate) {
        active = thread;
        writeStorage('onmyoji.chat.active', thread.id);
        for (const option of conversations.values()) {
            if (option === active) option.control.setAttribute('aria-current', 'true');
            else option.control.removeAttribute('aria-current');
        }
        title.textContent = thread.title;
        input.value = thread.draft;
        syncControls();
        setFeedback();
        renderHistory(thread, true);
        if (navigate) showPanel('messages');
        void refreshHistory(thread);
    }

    function validMessage(message) {
        return message && typeof message.id === 'string' && typeof message.text === 'string'
            && Number.isSafeInteger(message.sequence) && ['user', 'assistant'].includes(message.role);
    }

    function mergeMessage(thread, message) {
        if (!validMessage(message)) return false;
        const previous = thread.messages.get(message.id);
        if (previous?.updated_at > message.updated_at) return false;
        if (previous?.state === message.state && previous?.text === message.text) return false;
        thread.messages.set(message.id, message);
        return true;
    }

    function historyStart(thread) {
        let latest = 0;
        let unsettled = Infinity;
        for (const message of thread.messages.values()) {
            latest = Math.max(latest, message.sequence);
            if (message.role === 'user' && liveStates.has(message.state)) unsettled = Math.min(unsettled, message.sequence);
        }
        return Math.min(latest, unsettled - 1);
    }

    async function refreshHistory(thread) {
        if (!thread || thread.loading || thread.sending) return;
        thread.loading = true;
        const opening = !thread.loaded;
        let changed = opening;
        let after = opening ? 0 : historyStart(thread);
        try {
            while (true) {
                const page = await request(`${endpoint(thread)}${after ? `?after=${after}` : ''}`);
                if (page.conversation?.id === thread.id) register(page.conversation);
                for (const message of page.messages) changed = mergeMessage(thread, message) || changed;
                if (!Number.isSafeInteger(page.next_cursor) || page.next_cursor <= after) break;
                after = page.next_cursor;
            }
            thread.loaded = true;
            reconcileAttempt(thread);
            if (thread === active) {
                title.textContent = thread.title;
                if (feedbackSource === 'history') {
                    setFeedback();
                    toggleRetry(false);
                }
                if (changed) renderHistory(thread, opening);
            }
        } catch (error) {
            if (thread === active && feedbackSource !== 'send') {
                setFeedback(connectionMessage(error), 'history', true);
                toggleRetry(true);
            }
        } finally {
            thread.loading = false;
        }
    }

    async function loadConversations() {
        if (loadingList) return;
        loadingList = true;
        syncControls();
        try {
            const { conversations: choices } = await request('/api/conversations');
            const selectedId = active?.id ?? readStorage('onmyoji.chat.active');
            const returned = new Set(choices.map((record) => record.id));
            for (const id of conversations.keys()) if (!returned.has(id)) conversations.delete(id);
            for (const record of choices) register(record);
            list.replaceChildren(...choices.map((record) => conversations.get(record.id).row));
            connected = true;
            loadedList = true;
            if (feedbackSource === 'list' || feedbackSource === 'history') setFeedback();
            toggleRetry(false);
            filter();
            const selected = conversations.get(selectedId) ?? conversations.values().next().value;
            if (selected && selected !== active) rememberThread(selected, false);
            else if (selected) void refreshHistory(selected);
            else {
                active = undefined;
                renderHistory();
                showPanel('threads', false);
            }
        } catch (error) {
            connected = false;
            if (!loadedList) {
                listEmpty.hidden = false;
                listEmpty.textContent = connectionMessage(error);
                showPanel('threads', false);
            }
            setFeedback(connectionMessage(error), 'list', true);
            toggleRetry(true);
        } finally {
            loadingList = false;
            syncControls();
        }
    }

    async function createConversation() {
        if (!connected || creating) return;
        creating = true;
        syncControls();
        try {
            const { conversation } = await request('/api/conversations', {});
            const thread = register(conversation);
            search.value = '';
            list.prepend(thread.row);
            filter();
            rememberThread(thread, true);
            input.focus({ preventScroll: true });
        } catch (error) {
            setFeedback('Não foi possível confirmar a criação. Atualize a lista de conversas.', 'list', true);
            toggleRetry(true);
        } finally {
            creating = false;
            syncControls();
        }
    }

    function attemptKey(thread) {
        return `onmyoji.chat.pending.${thread.id}`;
    }

    function newMessageId() {
        if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
        return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }

    async function messageId(thread, text) {
        if (thread.attempt?.text === text) return thread.attempt.id;
        let fingerprint = '';
        if (crypto.subtle) {
            const bytes = new TextEncoder().encode(`${chat.dataset.chatCsrf}\0${text}`);
            const digest = await crypto.subtle.digest('SHA-256', bytes);
            fingerprint = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
        }
        const stored = readStorage(attemptKey(thread));
        const savedId = fingerprint && stored?.startsWith(`${fingerprint}:`) ? stored.slice(fingerprint.length + 1) : '';
        const id = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(savedId)
            ? savedId : newMessageId();
        if (fingerprint) writeStorage(attemptKey(thread), `${fingerprint}:${id}`);
        thread.attempt = { text, id };
        return id;
    }

    function forgetAttempt(thread) {
        thread.attempt = null;
        writeStorage(attemptKey(thread), null);
    }

    function reconcileAttempt(thread) {
        const storedId = readStorage(attemptKey(thread))?.split(':').at(-1);
        const id = thread.attempt?.id ?? storedId;
        if (!id || ![...thread.messages.values()].some((message) => message.client_message_id === id)) return;
        const confirmedDraft = thread.attempt?.text === thread.draft.trim();
        forgetAttempt(thread);
        if (confirmedDraft) thread.draft = '';
        if (thread === active && confirmedDraft) {
            input.value = '';
            setFeedback();
            syncControls();
        }
    }

    async function submitMessage(event) {
        event.preventDefault();
        const thread = active;
        const text = input.value.trim();
        if (!thread || !text || thread.sending) return;
        thread.sending = true;
        syncControls();
        setFeedback('Enviando…', 'send');
        try {
            const clientMessageId = await messageId(thread, text);
            const { message } = await request(endpoint(thread), { client_message_id: clientMessageId, text });
            if (!validMessage(message)) throw new RequestError(0);
            mergeMessage(thread, message);
            forgetAttempt(thread);
            thread.draft = '';
            if (thread === active) {
                input.value = '';
                setFeedback();
                renderHistory(thread, true);
            }
        } catch (error) {
            if (thread === active) {
                let failure = 'Envio sem confirmação. Para tentar o mesmo envio, não edite a mensagem.';
                if (error.status === 400 || error.status === 413) {
                    failure = 'A mensagem foi recusada. Revise o conteúdo e tente novamente.';
                } else if (error.status === 429) {
                    failure = 'A fila está cheia. Aguarde antes de tentar novamente.';
                } else if (error.status === 503) {
                    failure = 'Gateway Web indisponível. Tente enviar novamente sem editar a mensagem.';
                } else if (error.status === 401 || error.status === 403) {
                    failure = connectionMessage(error);
                }
                setFeedback(failure, 'send', true);
            }
        } finally {
            thread.sending = false;
            syncControls();
            if (thread === active) void refreshHistory(thread);
        }
    }

    search.addEventListener('input', filter);
    create.addEventListener('click', createConversation);
    for (const button of retry) button.addEventListener('click', loadConversations);
    for (const button of chat.querySelectorAll('[data-chat-show]')) {
        button.addEventListener('click', () => showPanel(button.dataset.chatShow));
    }
    list.addEventListener('click', (event) => {
        const control = event.target.closest('[data-chat-thread]');
        if (control) rememberThread(conversations.get(control.dataset.chatThread), true);
    });
    input.addEventListener('input', () => {
        if (!active) return;
        active.draft = input.value;
        if (active.attempt && input.value.trim() !== active.attempt.text) forgetAttempt(active);
        syncControls();
    });
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !send.disabled) {
            event.preventDefault();
            form.requestSubmit(send);
        }
    });
    form.addEventListener('submit', submitMessage);
    media.addEventListener('change', () => showPanel(chat.dataset.chatPanel, false));
    const refreshVisibleHistory = () => {
        if (chat.isConnected && !document.hidden) void refreshHistory(active);
    };
    document.addEventListener('visibilitychange', refreshVisibleHistory);
    document.addEventListener('portal:section', refreshVisibleHistory);
    setInterval(refreshVisibleHistory, 2200);
    showPanel(chat.dataset.chatPanel, false);
    void loadConversations();
})();
