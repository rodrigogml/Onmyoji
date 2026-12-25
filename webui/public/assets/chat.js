import { bindCodeActions, copyMessageText, renderMessageText } from './chat-format.js';
import { bindChatComposer, bindComposerPaste, pastedTextInsertion, preparePastedImages } from './chat-composer.js';
import { bindChatShortcuts } from './keyboard-shortcuts.js';
import { bindChatNavigation } from './chat-navigation.js';
import { bindConversationExport, readDemoConversationForExport } from './chat-export.js';
import { notifyChat } from './chat-notifications.js';
import { bindCatalogueMode, bindConversationLifecycle, bindConversationMenu, bindThreadContextMenu } from './chat-menu.js';

export function initializeChat(chat) {
    if (!chat) return;

    const search = chat.querySelector('[data-chat-search]');
    const searchOpen = chat.querySelector('[data-chat-search-open]');
    const searchEmpty = chat.querySelector('[data-chat-search-empty]');
    const title = chat.querySelector('[data-chat-title]');
    const timeline = chat.querySelector('[data-chat-timeline]');
    const composer = chat.querySelector('[data-chat-composer]');
    const field = composer?.querySelector('[data-chat-input]');
    const picker = composer?.querySelector('[data-chat-picker]');
    const attach = composer?.querySelector('[data-chat-attach]');
    const draftFiles = composer?.querySelector('[data-chat-draft-files]');
    const voice = composer?.querySelector('[data-chat-voice]');
    const voicePreview = composer?.querySelector('[data-chat-voice-preview]');
    const dropOverlay = composer?.querySelector('[data-chat-drop-overlay]');
    const send = composer?.querySelector('[data-chat-send]');
    const status = chat.querySelector('[data-chat-status]');
    const conversationMenu = chat.querySelector('[data-chat-conversation-menu]');
    const filesTitle = chat.querySelector('[data-chat-files-title]');
    const archiveAction = chat.querySelector('[data-chat-archive]');
    const restoreAction = chat.querySelector('[data-chat-restore]');
    const restoreArchived = chat.querySelector('[data-chat-restore-archived]');
    const create = chat.querySelector('[data-chat-new]');
    const renameDialog = chat.querySelector('[data-chat-rename-dialog]');
    const renameForm = chat.querySelector('[data-chat-rename-form]');
    const renameInput = chat.querySelector('[data-chat-rename-input]');
    if (!search || !searchEmpty || !title || !timeline || !composer || !field || !picker || !attach
        || !draftFiles || !voice || !voicePreview || !dropOverlay || !send || !status) return;

    const codeTemplate = chat.querySelector('[data-chat-code-template]');
    const { input, refresh: refreshComposer } = bindChatComposer(field, codeTemplate);
    const media = window.matchMedia('(max-width: 820px)');
    const navigatePanel = bindChatNavigation(chat, media, showPanel);
    const regions = new Map([...chat.querySelectorAll('[data-chat-region]')].map((region) => [region.dataset.chatRegion, region]));
    const groups = new Map([...chat.querySelectorAll('[data-chat-group]')].map((group) => [group.dataset.chatGroup, group]));
    const sampleFiles = chat.querySelector('[data-chat-files]');
    const filesContainer = sampleFiles?.parentElement ?? regions.get('files');
    const histories = new Map([...timeline.querySelectorAll('[data-chat-history]')].map((history) => [history.dataset.chatHistory, history]));
    const filePanels = new Map([...chat.querySelectorAll('[data-chat-files]')].map((files) => [files.dataset.chatFiles, files]));
    const threads = new Map();
    bindCodeActions(chat);
    const clock = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' });
    const sizeFormat = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 });
    const newDraft = () => ({ text: '', files: [], voice: false });
    let active = null;
    let unassignedDraft = newDraft();
    const currentDraft = () => active?.draft ?? unassignedDraft;
    let nextThread = 0;
    let nextFile = 0;
    let dragDepth = 0;
    let desktopFilesPreference = null;
    let desktopFilesOverlay = false;
    let filesFromList;
    let renameThread;
    let archivedCatalogue = false;
    const selections = new Map();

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

    function registerThread(control, history, files, draft = newDraft()) {
        const row = control.closest('[data-chat-item]');
        if (!row || !history || !files) return null;
        const thread = {
            control, row, history, files, draft,
            scroll: 0,
        };
        row.querySelector('[data-chat-thread-menu-toggle]').setAttribute('aria-label', `Opções de ${threadTitle(thread)}`);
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
        closeThreadContextMenu(true);
        const query = normalize(search.value.trim());
        let matches = 0;
        for (const thread of threads.values()) {
            const preview = thread.control.querySelector('[data-chat-thread-snippet]')?.textContent ?? '';
            thread.row.hidden = Boolean(thread.archived) !== archivedCatalogue || !normalize(`${threadTitle(thread)} ${preview}`).includes(query);
            if (!thread.row.hidden) matches++;
        }
        for (const [name, group] of groups) {
            group.hidden = !groupList(name)?.querySelector('[data-chat-item]:not([hidden])');
        }
        searchEmpty.hidden = matches !== 0;
        searchEmpty.textContent = query ? 'Nenhuma conversa encontrada.'
            : archivedCatalogue ? 'Nenhuma conversa arquivada.' : 'Nenhuma conversa ainda.';
    }

    function changePin(thread, button) {
        if (thread.archived) return;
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
        const filesThread = filesFromList?.thread ?? active;
        const desktopFilesOpen = Boolean(filesThread) && !media.matches && (desktopFilesPreference ?? chat.clientWidth > 1060);
        chat.toggleAttribute('data-chat-files-open', desktopFilesOpen);
        const filesVisible = media.matches ? selected === 'files' : desktopFilesOpen;
        const wasOverlay = desktopFilesOverlay;
        const messageHadFocus = regions.get('messages')?.contains(document.activeElement);
        desktopFilesOverlay = desktopFilesOpen && chat.clientWidth <= 1060;
        if (desktopFilesOverlay) closeConversationMenu();
        for (const [name, region] of regions) {
            region.inert = media.matches ? name !== selected
                : (name === 'files' && !filesVisible) || (name === 'messages' && desktopFilesOverlay);
        }
        for (const thread of threads.values()) {
            thread.files.hidden = thread.files.inert = thread !== filesThread;
        }
        const heading = filesFromList ? `Arquivos de ${threadTitle(filesFromList.thread)}` : 'Arquivos';
        if (filesTitle.textContent !== heading) filesTitle.textContent = heading;
        syncFileCount();
        if (desktopFilesOverlay && !wasOverlay && messageHadFocus) focusFiles();
    }

    function showPanel(panel, focus = true) {
        if (!regions.has(panel)) return;
        if (navigatePanel(panel)) return;
        closeConversationMenu();
        closeThreadContextMenu();
        chat.dataset.chatPanel = panel;
        syncRegions();
        if (media.matches && focus) regions.get(panel).focus({ preventScroll: true });
    }

    function setFilesOpen(open, thread = active, trigger = null) {
        if (open && !thread) return;
        const previousTrigger = filesFromList?.trigger;
        filesFromList = open && trigger ? { thread, trigger } : undefined;
        if (media.matches) {
            showPanel(open ? 'files' : previousTrigger ? 'threads' : 'messages', false);
        } else {
            desktopFilesPreference = open;
            syncRegions();
        }
        if (open) focusFiles();
        else if (previousTrigger) (previousTrigger.getClientRects().length ? previousTrigger : searchOpen).focus({ preventScroll: true });
        else (conversationMenu.disabled ? regions.get('messages') : conversationMenu)?.focus({ preventScroll: true });
    }

    function focusFiles() {
        (regions.get('files')?.querySelector('[data-chat-close-files]') ?? regions.get('files'))?.focus({ preventScroll: true });
    }

    function syncFileCount() {
        const filesThread = filesFromList?.thread ?? active;
        const list = filesThread?.files.querySelector('.chat-files-list');
        const count = list?.children.length ?? 0;
        for (const node of chat.querySelectorAll('[data-chat-file-count]')) node.textContent = String(count);
        const empty = filesThread?.files.querySelector('[data-chat-files-empty]');
        if (empty) empty.hidden = count !== 0;
    }

    function renderDraft() {
        const draft = currentDraft();
        input.value = draft.text;
        refreshComposer();
        voicePreview.hidden = !draft.voice;
        voice.setAttribute('aria-pressed', String(draft.voice));
        const chips = document.createDocumentFragment();
        for (const file of draft.files) {
            const chip = clone('draft');
            if (!chip) break;
            putText(chip, '[data-chat-draft-name]', file.name);
            const remove = chip.querySelector('[data-chat-remove-file]');
            if (remove) {
                remove.dataset.chatRemoveFile = file.id;
                remove.setAttribute('aria-label', `Remover ${file.name}`);
            }
            const paste = chip.querySelector('[data-chat-paste-file]');
            paste.hidden = !file.pastedText;
            if (file.pastedText) paste.addEventListener('click', () => { void pasteDraftFile(file.id); });
            chips.append(chip);
        }
        draftFiles.replaceChildren(chips);
        draftFiles.hidden = draft.files.length === 0;
    }

    function syncThreadSelection() {
        for (const thread of threads.values()) {
            if (!media.matches && thread === active) thread.control.setAttribute('aria-current', 'true');
            else thread.control.removeAttribute('aria-current');
        }
    }

    function activate(thread, navigate = true) {
        closeConversationMenu();
        if (navigate) filesFromList = undefined;
        if (active && active !== thread) {
            active.draft.text = input.value;
            active.scroll = timeline.scrollTop;
        }
        active = thread;
        chat.toggleAttribute('data-chat-has-conversation', Boolean(thread));
        syncThreadSelection();
        if (thread) selections.set(Boolean(thread.archived), thread);
        for (const choice of threads.values()) {
            const selected = choice === thread;
            choice.history.hidden = !selected;
            choice.history.inert = !selected;
        }
        title.textContent = thread ? threadTitle(thread) : 'Conversas';
        composer.hidden = Boolean(thread?.archived);
        restoreArchived.hidden = !thread?.archived;
        conversationMenu.disabled = !thread;
        archiveAction.hidden = Boolean(thread?.archived);
        restoreAction.hidden = !thread?.archived;
        syncRegions();
        renderDraft();
        if (navigate) {
            showPanel('messages');
            timeline.scrollTop = thread?.scroll ?? 0;
        }
    }

    function prepareNewConversation() {
        changeCatalogue(false, false);
        activate(null);
        if (!media.matches) input.focus({ preventScroll: true });
    }

    function createThread(draft) {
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
        putText(control, '[data-chat-thread-snippet]', 'Sem mensagens');
        row.querySelector('[data-chat-pin]')?.setAttribute('aria-label', 'Fixar conversa: Nova conversa');
        const thread = registerThread(control, history, files, draft);
        if (!thread) return;

        changeCatalogue(false, false);
        list.prepend(row);
        timeline.append(history);
        filesContainer.append(files);
        search.value = '';
        filterThreads();
        activate(thread);
        unassignedDraft = newDraft();
        return thread;
    }

    function addFiles(files, draft = currentDraft(), pastedText = null) {
        if (!files.length || (draft === currentDraft() && active?.archived)) return;
        for (const file of files) {
            draft.files.push({ id: String(++nextFile), name: file.name, size: file.size, pastedText });
        }
        if (draft !== currentDraft()) return;
        renderDraft();
        announce(files.length === 1 ? 'Arquivo anexado ao rascunho.' : `${files.length} arquivos anexados ao rascunho.`);
    }

    async function pasteDraftFile(id) {
        const draft = currentDraft();
        const file = draft.files.find((entry) => entry.id === id);
        if (!file?.pastedText) return;
        const text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(await file.pastedText.arrayBuffer());
        if (!chat.isConnected || draft !== currentDraft() || !draft.files.includes(file)) return;
        const insertion = pastedTextInsertion(input, text);
        draft.files = draft.files.filter((entry) => entry !== file);
        draft.text = insertion.text;
        renderDraft();
        input.setSelectionRange(insertion.caret, insertion.caret);
        input.focus({ preventScroll: true });
        announce('Texto inserido na mensagem.');
    }

    function removeFile(button) {
        const files = currentDraft().files;
        const index = files.findIndex((file) => file.id === button.dataset.chatRemoveFile);
        if (index === -1) return;
        files.splice(index, 1);
        renderDraft();
        const buttons = draftFiles.querySelectorAll('[data-chat-remove-file]');
        (buttons[Math.min(index, buttons.length - 1)] ?? attach).focus({ preventScroll: true });
        announce('Anexo removido do rascunho.');
    }

    function setVoice(recording) {
        if (active?.archived) return;
        currentDraft().voice = recording;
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

    function setTime(element, instant) {
        if (!element) return;
        element.textContent = clock.format(instant);
        if (element.tagName === 'TIME') element.dateTime = instant.toISOString();
    }

    function sendMessage() {
        const draft = currentDraft();
        const text = input.value;
        let blocked = '';
        if (active?.archived) blocked = 'Conversa arquivada. Restaure para enviar mensagens.';
        else if (draft.voice) blocked = 'Conclua ou descarte a gravação antes de enviar.';
        else if (!text.trim() && !draft.files.length) blocked = 'Digite uma mensagem ou anexe um arquivo.';
        if (blocked) {
            notifyChat(send, { kind: 'warning', text: blocked }, { key: 'chat-send-blocked' });
            return;
        }
        notifyChat(send, null, { key: 'chat-send-blocked' });
        const message = clone('message');
        const textNode = message?.querySelector('[data-chat-message-text]');
        const messageFiles = message?.querySelector('[data-chat-message-files]');
        if (!textNode || !messageFiles) return;

        const isNew = !active;
        if (isNew && !createThread(draft)) return;
        const now = new Date();
        renderMessageText(textNode, text, codeTemplate);
        textNode.hidden = text.trim() === '';
        const userActions = message.querySelector('[data-chat-user-message-actions]');
        userActions.hidden = textNode.hidden;
        const copy = userActions.querySelector('[data-chat-message-action="copy"]');
        copy.addEventListener('click', () => { void copyMessageText(copy, text); });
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
        if (isNew) {
            putText(active.control, '[data-chat-thread-title]', [...preview].slice(0, 54).join(''));
            active.row.querySelector('[data-chat-thread-menu-toggle]').setAttribute('aria-label', `Opções de ${threadTitle(active)}`);
            const pin = active.row.querySelector('[data-chat-pin]');
            pin?.setAttribute('aria-label', `Fixar conversa: ${threadTitle(active)}`);
            if (pin) pin.title = `${active.row.hasAttribute('data-chat-pinned') ? 'Desafixar' : 'Fixar'} conversa: ${threadTitle(active)}`;
            title.textContent = threadTitle(active);
        }
        putText(active.control, '[data-chat-thread-snippet]', preview);
        active.row.parentElement?.prepend(active.row);
        active.draft = newDraft();
        filterThreads();
        syncFileCount();
        renderDraft();
        input.focus({ preventScroll: true });
        timeline.scrollTop = timeline.scrollHeight;
        announce('Mensagem adicionada à conversa de demonstração.');
    }

    function hasDraggedFiles(event) {
        return !media.matches && Array.from(event.dataTransfer?.types ?? []).includes('Files');
    }

    function setDragging(dragging) {
        composer.toggleAttribute('data-chat-dragging', dragging);
        dropOverlay.hidden = !dragging;
    }

    function preferredThread() {
        const selected = selections.get(archivedCatalogue);
        if (selected && Boolean(selected.archived) === archivedCatalogue) return selected;
        return [...threads.values()].find((thread) => Boolean(thread.archived) === archivedCatalogue);
    }

    function changeCatalogue(archived, navigate = true) {
        if (archivedCatalogue === archived) return;
        archivedCatalogue = archived;
        create.hidden = archived;
        search.value = '';
        filterThreads();
        if (navigate) {
            activate(preferredThread(), false);
            showPanel('threads', false);
        }
        syncCatalogueMode(archived, navigate);
    }

    const syncCatalogueMode = bindCatalogueMode(chat, changeCatalogue);
    const openLifecycle = bindConversationLifecycle(chat, {
        apply({ action, thread }) {
            for (const [key, selected] of selections) if (selected === thread) selections.delete(key);
            if (action === 'delete') {
                thread.draft = newDraft();
                threads.delete(thread.control.dataset.chatThread);
                thread.row.remove();
                thread.history.remove();
                thread.files.remove();
                if (active === thread) active = undefined;
                return;
            }
            thread.archived = action === 'archive';
            thread.row.querySelector('[data-chat-pin]').hidden = thread.archived;
            const destination = thread.archived ? 'archived' : thread.row.hasAttribute('data-chat-pinned') ? 'pinned' : 'recent';
            groupList(destination).prepend(thread.row);
        },
        completed({ action, thread }) {
            if (filesFromList?.thread === thread) setFilesOpen(false);
            filterThreads();
            if (action === 'archive') {
                prepareNewConversation();
            } else {
                if (!active || active === thread) activate(preferredThread(), false);
                showPanel('threads');
                searchOpen.focus({ preventScroll: true });
            }
            const messages = { archive: 'Conversa arquivada.', restore: 'Conversa restaurada.', delete: 'Conversa excluída.' };
            notifyChat(searchOpen, { kind: 'success', text: messages[action] }, { key: 'chat-lifecycle' });
        },
        failure: () => 'Não foi possível alterar a conversa de demonstração.',
    });

    function chooseLifecycle(action, thread = active) {
        if (thread) openLifecycle(action, thread, threadTitle(thread));
    }
    bindChatShortcuts(chat, input, {
        archive: () => { if (!active?.archived) chooseLifecycle('archive'); },
        'new-conversation': prepareNewConversation,
        'new-conversation-learning-off': prepareNewConversation,
    });

    function openRename(thread = active) {
        if (!thread) return;
        renameThread = thread;
        renameInput.value = threadTitle(thread);
        renameInput.removeAttribute('aria-invalid');
        renameDialog.showModal();
        renameInput.select();
    }

    restoreArchived.addEventListener('click', () => chooseLifecycle('restore'));
    const exportConversation = bindConversationExport(chat, () => active && readDemoConversationForExport(threadTitle(active), active.history));
    const closeConversationMenu = bindConversationMenu(chat, {
        export: exportConversation,
        files: () => setFilesOpen(true),
        rename: openRename,
        archive: () => chooseLifecycle('archive'),
        restore: () => chooseLifecycle('restore'),
        delete: () => chooseLifecycle('delete'),
    });
    const { close: closeThreadContextMenu } = bindThreadContextMenu(chat, {
        findThread: (id) => threads.get(id),
        isArchived: (thread) => thread.archived,
        actions: {
            rename: openRename,
            files: (thread, button) => setFilesOpen(true, thread, button),
            archive: (thread) => chooseLifecycle('archive', thread),
            restore: (thread) => chooseLifecycle('restore', thread),
            delete: (thread) => chooseLifecycle('delete', thread),
        },
    });
    renameInput.addEventListener('input', () => {
        if (renameInput.hasAttribute('aria-invalid')) notifyChat(renameInput, null, { key: 'chat-rename', dialog: renameDialog });
    });
    renameForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!renameThread) return;
        const name = renameInput.value.trim();
        if (!name || [...name].length > 100) {
            renameInput.setAttribute('aria-invalid', 'true');
            renameInput.focus();
            notifyChat(renameInput, { kind: 'error', text: 'Use de 1 a 100 caracteres para o título.' },
                { key: 'chat-rename', dialog: renameDialog });
            return;
        }
        putText(renameThread.control, '[data-chat-thread-title]', name);
        renameThread.row.querySelector('[data-chat-thread-menu-toggle]').setAttribute('aria-label', `Opções de ${name}`);
        const pin = renameThread.row.querySelector('[data-chat-pin]');
        pin?.setAttribute('aria-label', `Fixar conversa: ${name}`);
        if (pin) pin.title = `${renameThread.row.hasAttribute('data-chat-pinned') ? 'Desafixar' : 'Fixar'} conversa: ${name}`;
        if (active === renameThread) title.textContent = name;
        if (filesFromList?.thread === renameThread) filesTitle.textContent = `Arquivos de ${name}`;
        filterThreads();
        renameDialog.close();
        announce('Conversa de demonstração renomeada.');
    });
    renameDialog.addEventListener('close', () => {
        if (!renameDialog.open) renameThread = undefined;
    });
    renameDialog.querySelector('[data-chat-rename-cancel]').addEventListener('click', () => renameDialog.close());

    for (const control of chat.querySelectorAll('[data-chat-thread]')) {
        const id = control.dataset.chatThread;
        registerThread(control, histories.get(id), filePanels.get(id));
    }
    const initial = chat.hasAttribute('data-chat-landing') ? null
        : [...threads.values()].find(({ control }) => control.getAttribute('aria-current') === 'true') ?? threads.values().next().value;
    if (initial) initial.draft.text = input.value;
    filterThreads();
    activate(initial, false);
    syncRegions();
    chat.addEventListener('portal:chat-landing', () => {
        filesFromList = undefined;
        activate(null, false);
    });

    const chatResizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(syncRegions) : null;
    if (chatResizeObserver) chatResizeObserver.observe(chat);
    else window.addEventListener('resize', syncRegions);

    search.addEventListener('input', filterThreads);
    create.addEventListener('click', prepareNewConversation);
    for (const button of chat.querySelectorAll('[data-chat-show]')) {
        button.addEventListener('click', () => showPanel(button.dataset.chatShow));
    }
    for (const button of chat.querySelectorAll('[data-chat-close-files]')) {
        button.addEventListener('click', () => setFilesOpen(false));
    }
    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || event.repeat || !chat.isConnected
            || !chat.getClientRects().length || document.querySelector('dialog:modal, #settings-drawer[role="dialog"]')
            || chat.querySelector('[role="menu"]:not([hidden])')) return;
        const filesOverlay = desktopFilesOverlay || (media.matches && chat.dataset.chatPanel === 'files');
        if (!filesOverlay && !active) return;
        event.preventDefault();
        if (filesOverlay) setFilesOpen(false);
        else prepareNewConversation();
    });
    media.addEventListener('change', () => {
        syncThreadSelection();
        dragDepth = 0;
        setDragging(false);
        syncRegions();
    });

    chat.addEventListener('click', (event) => {
        const target = event.target.closest('[data-chat-thread], [data-chat-pin], [data-chat-remove-file]');
        if (!target) return;
        if (target.hasAttribute('data-chat-thread')) {
            const thread = threads.get(target.dataset.chatThread);
            if (thread) activate(thread);
        } else if (target.hasAttribute('data-chat-pin')) {
            const row = target.closest('[data-chat-item]');
            const thread = threads.get(row?.querySelector('[data-chat-thread]')?.dataset.chatThread);
            if (thread) changePin(thread, target);
        } else {
            removeFile(target);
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
    bindComposerPaste(input, {
        async pasteImages(files) {
            const draft = currentDraft();
            const { images, failed } = await preparePastedImages(files);
            if (!chat.isConnected) return;
            addFiles(images, draft);
            if (failed && draft === currentDraft()) announce('Não foi possível ler uma das imagens da área de transferência.');
        },
        attachText: (file) => addFiles([file], currentDraft(), file),
    });
    voice.addEventListener('click', () => setVoice(!currentDraft().voice));
    voicePreview.querySelector('[data-chat-cancel-voice]')?.addEventListener('click', () => setVoice(false));
    voicePreview.querySelector('[data-chat-add-voice]')?.addEventListener('click', () => {
        const draft = currentDraft();
        if (!draft.voice) return;
        draft.voice = false;
        draft.files.push({ id: String(++nextFile), name: 'Áudio de demonstração', voice: true });
        renderDraft();
        voice.focus({ preventScroll: true });
        announce('Áudio de demonstração anexado ao rascunho.');
    });
    input.addEventListener('input', () => {
        currentDraft().text = input.value;
        refreshComposer();
    });
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            sendMessage();
        }
    }, true);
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
}
