(() => {
    const chat = document.querySelector('[data-chat]');
    if (!chat) return;

    const search = chat.querySelector('[data-chat-search]');
    const searchEmpty = chat.querySelector('[data-chat-search-empty]');
    const title = chat.querySelector('[data-chat-title]');
    const timeline = chat.querySelector('[data-chat-timeline]');
    const composer = chat.querySelector('[data-chat-composer]');
    const input = composer?.querySelector('[data-chat-input]');
    const picker = composer?.querySelector('[data-chat-picker]');
    const attach = composer?.querySelector('[data-chat-attach]');
    const draftFiles = composer?.querySelector('[data-chat-draft-files]');
    const voice = composer?.querySelector('[data-chat-voice]');
    const voicePreview = composer?.querySelector('[data-chat-voice-preview]');
    const dropOverlay = composer?.querySelector('[data-chat-drop-overlay]');
    const send = composer?.querySelector('[data-chat-send]');
    const status = chat.querySelector('[data-chat-status]');
    if (!search || !searchEmpty || !title || !timeline || !composer || !input || !picker || !attach
        || !draftFiles || !voice || !voicePreview || !dropOverlay || !send || !status) return;

    const media = window.matchMedia('(max-width: 820px)');
    const regions = new Map([...chat.querySelectorAll('[data-chat-region]')].map((region) => [region.dataset.chatRegion, region]));
    const groups = new Map([...chat.querySelectorAll('[data-chat-group]')].map((group) => [group.dataset.chatGroup, group]));
    const fileButtons = chat.querySelectorAll('[data-chat-toggle-files]');
    const sampleFiles = chat.querySelector('[data-chat-files]');
    const filesContainer = sampleFiles?.parentElement ?? regions.get('files');
    const histories = new Map([...timeline.querySelectorAll('[data-chat-history]')].map((history) => [history.dataset.chatHistory, history]));
    const filePanels = new Map([...chat.querySelectorAll('[data-chat-files]')].map((files) => [files.dataset.chatFiles, files]));
    const threads = new Map();
    const copyTimers = new WeakMap();
    const clock = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' });
    const sizeFormat = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 });
    let active = null;
    let nextThread = 0;
    let nextFile = 0;
    let dragDepth = 0;
    let desktopFilesPreference = null;
    let desktopFilesOverlay = false;

    function clone(name) {
        return chat.querySelector(`template[data-chat-${name}-template]`)?.content.firstElementChild?.cloneNode(true);
    }

    function putText(parent, selector, value) {
        const element = parent.querySelector(selector);
        if (element) element.textContent = value;
    }

    function announce(message) {
        status.textContent = message;
    }

    function registerThread(control, history, files, isNew = false) {
        const row = control.closest('[data-chat-item]');
        if (!row || !history || !files) return null;
        const thread = {
            control, row, history, files, isNew,
            draft: { text: '', files: [], voice: false },
            scroll: 0,
        };
        threads.set(control.dataset.chatThread, thread);
        return thread;
    }

    function threadTitle(thread) {
        return thread.control.querySelector('[data-chat-thread-title]')?.textContent.trim() || 'Nova conversa';
    }

    function groupList(name) {
        return groups.get(name)?.querySelector('[data-chat-group-list]');
    }

    function normalize(value) {
        return value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('pt-BR');
    }

    function filterThreads() {
        const query = normalize(search.value.trim());
        let matches = 0;
        for (const thread of threads.values()) {
            const preview = thread.control.querySelector('[data-chat-thread-preview]')?.textContent ?? '';
            thread.row.hidden = !normalize(`${threadTitle(thread)} ${preview}`).includes(query);
            if (!thread.row.hidden) matches++;
        }
        for (const [name, group] of groups) {
            group.hidden = !groupList(name)?.querySelector('[data-chat-item]:not([hidden])');
        }
        searchEmpty.hidden = matches !== 0;
    }

    function changePin(thread, button) {
        const pinned = !thread.row.hasAttribute('data-chat-pinned');
        const destination = groupList(pinned ? 'pinned' : 'recent');
        if (!destination) return;
        const restoreFocus = document.activeElement === button;
        thread.row.toggleAttribute('data-chat-pinned', pinned);
        button.setAttribute('aria-pressed', String(pinned));
        button.title = `${pinned ? 'Desafixar' : 'Fixar'} conversa: ${threadTitle(thread)}`;
        destination.prepend(thread.row);
        filterThreads();
        if (restoreFocus) button.focus({ preventScroll: true });
        announce(pinned ? 'Conversa fixada.' : 'Conversa desafixada.');
    }

    function syncRegions() {
        const selected = chat.dataset.chatPanel;
        const desktopFilesOpen = !media.matches && (desktopFilesPreference ?? chat.clientWidth > 1060);
        chat.toggleAttribute('data-chat-files-open', desktopFilesOpen);
        const filesVisible = media.matches ? selected === 'files' : desktopFilesOpen;
        const wasOverlay = desktopFilesOverlay;
        const messageHadFocus = regions.get('messages')?.contains(document.activeElement);
        desktopFilesOverlay = desktopFilesOpen && chat.clientWidth <= 1060;
        for (const [name, region] of regions) {
            region.inert = media.matches ? name !== selected
                : (name === 'files' && !filesVisible) || (name === 'messages' && desktopFilesOverlay);
        }
        for (const button of fileButtons) button.setAttribute('aria-expanded', String(filesVisible));
        if (desktopFilesOverlay && !wasOverlay && messageHadFocus) focusFiles();
    }

    function showPanel(panel, focus = true) {
        if (!regions.has(panel)) return;
        chat.dataset.chatPanel = panel;
        syncRegions();
        if (media.matches && focus) regions.get(panel).focus({ preventScroll: true });
    }

    function setFilesOpen(open) {
        if (media.matches) {
            showPanel(open ? 'files' : 'messages');
            return;
        }
        const focusWasInFiles = regions.get('files')?.contains(document.activeElement);
        desktopFilesPreference = open;
        syncRegions();
        if (desktopFilesOverlay) focusFiles();
        else if (!open && focusWasInFiles) fileButtons[0]?.focus({ preventScroll: true });
    }

    function focusFiles() {
        (regions.get('files')?.querySelector('[data-chat-close-files]') ?? regions.get('files'))?.focus({ preventScroll: true });
    }

    function syncFileCount() {
        const list = active.files.querySelector('.chat-files-list');
        const count = list?.children.length ?? 0;
        for (const node of chat.querySelectorAll('[data-chat-file-count]')) node.textContent = String(count);
        const empty = active.files.querySelector('[data-chat-files-empty]');
        if (empty) empty.hidden = count !== 0;
    }

    function syncSend() {
        send.disabled = !active || active.draft.voice || (!input.value.trim() && active.draft.files.length === 0);
    }

    function renderDraft() {
        input.value = active.draft.text;
        voicePreview.hidden = !active.draft.voice;
        voice.setAttribute('aria-pressed', String(active.draft.voice));
        const chips = document.createDocumentFragment();
        for (const file of active.draft.files) {
            const chip = clone('draft');
            if (!chip) break;
            putText(chip, '[data-chat-draft-name]', file.name);
            const remove = chip.querySelector('[data-chat-remove-file]');
            if (remove) {
                remove.dataset.chatRemoveFile = file.id;
                remove.setAttribute('aria-label', `Remover ${file.name}`);
            }
            chips.append(chip);
        }
        draftFiles.replaceChildren(chips);
        draftFiles.hidden = active.draft.files.length === 0;
        syncSend();
    }

    function activate(thread, navigate = true) {
        if (active && active !== thread) {
            active.draft.text = input.value;
            active.scroll = timeline.scrollTop;
        }
        active = thread;
        for (const choice of threads.values()) {
            const selected = choice === thread;
            if (selected) choice.control.setAttribute('aria-current', 'true');
            else choice.control.removeAttribute('aria-current');
            choice.history.hidden = !selected;
            choice.history.inert = !selected;
            choice.files.hidden = !selected;
            choice.files.inert = !selected;
        }
        title.textContent = threadTitle(thread);
        syncFileCount();
        renderDraft();
        if (navigate) {
            showPanel('messages');
            timeline.scrollTop = thread.scroll;
        }
    }

    function createThread() {
        const row = clone('thread');
        const history = clone('history');
        const files = clone('files');
        const list = groupList('recent');
        const control = row?.querySelector('[data-chat-thread]');
        if (!control || !history || !files || !list || !filesContainer) return;

        const id = `demo-${++nextThread}`;
        control.dataset.chatThread = id;
        history.dataset.chatHistory = id;
        files.dataset.chatFiles = id;
        putText(control, '[data-chat-thread-title]', 'Nova conversa');
        putText(control, '[data-chat-thread-preview]', 'Sem mensagens');
        row.querySelector('[data-chat-pin]')?.setAttribute('aria-label', 'Fixar conversa: Nova conversa');
        const thread = registerThread(control, history, files, true);
        if (!thread) return;

        list.prepend(row);
        timeline.append(history);
        filesContainer.append(files);
        search.value = '';
        filterThreads();
        activate(thread);
        if (!media.matches) input.focus({ preventScroll: true });
        announce('Nova conversa aberta.');
    }

    function addFiles(files) {
        if (!active || !files.length) return;
        for (const file of files) {
            active.draft.files.push({ id: String(++nextFile), name: file.name, size: file.size });
        }
        renderDraft();
        announce(files.length === 1 ? 'Arquivo anexado ao rascunho.' : `${files.length} arquivos anexados ao rascunho.`);
    }

    function removeFile(button) {
        const index = active.draft.files.findIndex((file) => file.id === button.dataset.chatRemoveFile);
        if (index === -1) return;
        active.draft.files.splice(index, 1);
        renderDraft();
        const buttons = draftFiles.querySelectorAll('[data-chat-remove-file]');
        (buttons[Math.min(index, buttons.length - 1)] ?? attach).focus({ preventScroll: true });
        announce('Anexo removido do rascunho.');
    }

    function setVoice(recording) {
        if (!active) return;
        active.draft.voice = recording;
        renderDraft();
        const control = recording ? voicePreview.querySelector('[data-chat-cancel-voice]') : voice;
        control?.focus({ preventScroll: true });
        announce(recording ? 'Gravação de demonstração iniciada.' : 'Gravação de demonstração cancelada.');
    }

    function formatSize(bytes) {
        let value = bytes;
        let unit = 0;
        const units = ['B', 'KB', 'MB', 'GB'];
        while (value >= 1024 && unit < units.length - 1) {
            value /= 1024;
            unit++;
        }
        return `${sizeFormat.format(value)} ${units[unit]}`;
    }

    function appendFile(file) {
        const card = clone('file');
        const list = active.files.querySelector('.chat-files-list');
        if (!card || !list) return;
        putText(card, '[data-chat-file-name]', file.name);
        putText(card, '[data-chat-file-meta]', file.voice ? 'Áudio de demonstração' : formatSize(file.size));
        list.append(card);
    }

    function appendMessageText(element, text) {
        const lines = text.split(/\r?\n/);
        let plain = [];
        for (let index = 0; index < lines.length; index++) {
            const opener = /^\s*\x60{3}[ \t]*([\w+.#-]*)[ \t]*$/.exec(lines[index]);
            if (!opener) {
                plain.push(lines[index]);
                continue;
            }

            let end = index + 1;
            while (end < lines.length && !/^\s*\x60{3}[ \t]*$/.test(lines[end])) end++;
            const code = end < lines.length ? clone('code') : null;
            if (!code) {
                plain = plain.concat(lines.slice(index));
                break;
            }
            if (plain.length) element.append(document.createTextNode(plain.join('\n')));
            plain = [];
            putText(code, '[data-chat-code-label]', opener[1] || 'Código');
            putText(code, 'pre > code', lines.slice(index + 1, end).join('\n'));
            element.append(code);
            index = end;
        }
        if (plain.length) element.append(document.createTextNode(plain.join('\n')));
    }

    function setTime(element, instant) {
        if (!element) return;
        element.textContent = clock.format(instant);
        if (element.tagName === 'TIME') element.dateTime = instant.toISOString();
    }

    function sendMessage() {
        if (send.disabled) return;
        const message = clone('message');
        const textNode = message?.querySelector('[data-chat-message-text]');
        const messageFiles = message?.querySelector('[data-chat-message-files]');
        if (!textNode || !messageFiles) return;

        const draft = active.draft;
        const text = input.value;
        const now = new Date();
        appendMessageText(textNode, text);
        textNode.hidden = text.trim() === '';
        for (const file of draft.files) {
            const pill = document.createElement('span');
            pill.className = 'chat-message-file';
            pill.textContent = file.name;
            messageFiles.append(pill);
            appendFile(file);
        }
        messageFiles.hidden = draft.files.length === 0;
        setTime(message.querySelector('[data-chat-message-time]'), now);
        active.history.querySelector('[data-chat-history-empty]')?.remove();
        active.history.append(message);

        const preview = text.trim().replace(/\s+/g, ' ').slice(0, 160) || draft.files[0]?.name || 'Mensagem com anexo';
        if (active.isNew) {
            putText(active.control, '[data-chat-thread-title]', [...preview].slice(0, 54).join(''));
            const pin = active.row.querySelector('[data-chat-pin]');
            pin?.setAttribute('aria-label', `Fixar conversa: ${threadTitle(active)}`);
            if (pin) pin.title = `${active.row.hasAttribute('data-chat-pinned') ? 'Desafixar' : 'Fixar'} conversa: ${threadTitle(active)}`;
            title.textContent = threadTitle(active);
            active.isNew = false;
        }
        putText(active.control, '[data-chat-thread-preview]', preview);
        setTime(active.row.querySelector('[data-chat-thread-time]'), now);
        active.row.parentElement?.prepend(active.row);
        active.draft = { text: '', files: [], voice: false };
        filterThreads();
        syncFileCount();
        renderDraft();
        input.focus({ preventScroll: true });
        timeline.scrollTop = timeline.scrollHeight;
        announce('Mensagem adicionada à conversa de demonstração.');
    }

    function copyFeedback(button, visible, message) {
        const label = button.querySelector('span');
        if (label) {
            const previous = copyTimers.get(button);
            if (previous) clearTimeout(previous.timer);
            const original = previous?.original ?? label.textContent;
            label.textContent = visible;
            const timer = setTimeout(() => {
                label.textContent = original;
                copyTimers.delete(button);
            }, 2400);
            copyTimers.set(button, { original, timer });
        }
        announce(message);
    }

    function selectSnippet(button, snippet) {
        const selection = window.getSelection();
        if (!selection) {
            copyFeedback(button, 'Selecione o código', 'Selecione o código para copiar.');
            return;
        }
        const range = document.createRange();
        range.selectNodeContents(snippet);
        selection.removeAllRanges();
        selection.addRange(range);
        copyFeedback(button, 'Ctrl/Cmd+C', 'Código selecionado. Use o atalho de copiar.');
    }

    async function copySnippet(button) {
        const snippet = button.closest('.chat-code')?.querySelector('pre > code');
        if (!snippet) return;
        if (!navigator.clipboard?.writeText) {
            selectSnippet(button, snippet);
            return;
        }
        try {
            await navigator.clipboard.writeText(snippet.textContent);
            copyFeedback(button, 'Copiado', 'Código copiado.');
        } catch {
            selectSnippet(button, snippet);
        }
    }

    function hasDraggedFiles(event) {
        return !media.matches && Array.from(event.dataTransfer?.types ?? []).includes('Files');
    }

    function setDragging(dragging) {
        composer.toggleAttribute('data-chat-dragging', dragging);
        dropOverlay.hidden = !dragging;
    }

    for (const control of chat.querySelectorAll('[data-chat-thread]')) {
        const id = control.dataset.chatThread;
        registerThread(control, histories.get(id), filePanels.get(id));
    }
    const initial = [...threads.values()].find(({ control }) => control.getAttribute('aria-current') === 'true')
        ?? threads.values().next().value;
    if (!initial) return;
    filterThreads();
    activate(initial, false);
    syncRegions();

    const chatResizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(syncRegions) : null;
    if (chatResizeObserver) chatResizeObserver.observe(chat);
    else window.addEventListener('resize', syncRegions);

    search.addEventListener('input', filterThreads);
    chat.querySelector('[data-chat-new]')?.addEventListener('click', createThread);
    for (const button of chat.querySelectorAll('[data-chat-show]')) {
        button.addEventListener('click', () => showPanel(button.dataset.chatShow));
    }
    for (const button of fileButtons) {
        button.addEventListener('click', () => setFilesOpen(media.matches || !chat.hasAttribute('data-chat-files-open')));
    }
    for (const button of chat.querySelectorAll('[data-chat-close-files]')) {
        button.addEventListener('click', () => setFilesOpen(false));
    }
    regions.get('files')?.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && desktopFilesOverlay && !event.defaultPrevented) {
            event.preventDefault();
            setFilesOpen(false);
        }
    });
    media.addEventListener('change', () => {
        dragDepth = 0;
        setDragging(false);
        syncRegions();
    });

    chat.addEventListener('click', (event) => {
        const target = event.target.closest('[data-chat-thread], [data-chat-pin], [data-chat-remove-file], [data-chat-copy]');
        if (!target) return;
        if (target.hasAttribute('data-chat-thread')) {
            const thread = threads.get(target.dataset.chatThread);
            if (thread) activate(thread);
        } else if (target.hasAttribute('data-chat-pin')) {
            const row = target.closest('[data-chat-item]');
            const thread = threads.get(row?.querySelector('[data-chat-thread]')?.dataset.chatThread);
            if (thread) changePin(thread, target);
        } else if (target.hasAttribute('data-chat-remove-file')) {
            removeFile(target);
        } else {
            copySnippet(target);
        }
    });

    attach.addEventListener('click', (event) => {
        event.preventDefault();
        picker.click();
    });
    picker.addEventListener('change', () => {
        addFiles([...picker.files]);
        picker.value = '';
    });
    voice.addEventListener('click', () => setVoice(!active.draft.voice));
    voicePreview.querySelector('[data-chat-cancel-voice]')?.addEventListener('click', () => setVoice(false));
    voicePreview.querySelector('[data-chat-add-voice]')?.addEventListener('click', () => {
        if (!active.draft.voice) return;
        active.draft.voice = false;
        active.draft.files.push({ id: String(++nextFile), name: 'Áudio de demonstração', voice: true });
        renderDraft();
        voice.focus({ preventScroll: true });
        announce('Áudio de demonstração anexado ao rascunho.');
    });
    input.addEventListener('input', () => {
        active.draft.text = input.value;
        syncSend();
    });
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            sendMessage();
        }
    });
    composer.addEventListener('submit', (event) => {
        event.preventDefault();
        sendMessage();
    });
    composer.addEventListener('dragenter', (event) => {
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dragDepth++;
        setDragging(true);
    });
    composer.addEventListener('dragover', (event) => {
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
    });
    composer.addEventListener('dragleave', () => {
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0) setDragging(false);
    });
    composer.addEventListener('drop', (event) => {
        if (!hasDraggedFiles(event)) return;
        event.preventDefault();
        dragDepth = 0;
        setDragging(false);
        addFiles([...event.dataTransfer.files]);
    });
})();
