const sizeFormat = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 });
const attachmentId = /^[A-Za-z0-9_-]{16,64}$/;
const imageTypes = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);

function formatSize(bytes) {
    if (bytes >= 1024 ** 3) return `${sizeFormat.format(bytes / 1024 ** 3)} GiB`;
    if (bytes >= 1024 ** 2) return `${sizeFormat.format(bytes / 1024 ** 2)} MiB`;
    if (bytes >= 1024) return `${sizeFormat.format(bytes / 1024)} KiB`;
    return `${sizeFormat.format(bytes)} B`;
}

function validAttachment(file) {
    return file && typeof file.id === 'string' && attachmentId.test(file.id) && typeof file.name === 'string'
        && Number.isSafeInteger(file.size) && file.size >= 0;
}

function attachmentPath(thread, file) {
    const endpoint = `/api/conversations/${encodeURIComponent(thread.id)}/attachments`;
    return file ? `${endpoint}/${encodeURIComponent(file.id)}` : endpoint;
}

function nameDownload(link, thread, file) {
    link.href = attachmentPath(thread, file);
    link.download = file.name;
    link.setAttribute('aria-label', `Baixar ${file.name}`);
    link.title = file.name;
}

export function sameAttachments(left = [], right = []) {
    return left.length === right.length && left.every((file, index) => file.id === right[index].id);
}

export function bindChatAttachments(chat, { getThread, request, newId, draftChanged, draftFeedback }) {
    const composer = chat.querySelector('[data-chat-composer]');
    const conversation = chat.querySelector('[data-chat-region="messages"]');
    const picker = composer.querySelector('[data-chat-picker]');
    const attach = composer.querySelector('[data-chat-attach]');
    const chips = composer.querySelector('[data-chat-draft-files]');
    const overlay = conversation.querySelector('[data-chat-drop-overlay]');
    const status = chat.querySelector('[data-chat-status]');
    const panelStatus = chat.querySelector('[data-chat-files-status]');
    const panelList = chat.querySelector('[data-chat-files-list]');
    const fileCount = chat.querySelector('[data-chat-file-count]');
    const panelRetry = chat.querySelector('[data-chat-files-retry]');
    const panelMore = chat.querySelector('[data-chat-files-more]');
    const directories = new WeakMap();
    const draftTemplate = chat.querySelector('[data-chat-draft-template]');
    const fileTemplate = chat.querySelector('[data-chat-file-template]');
    const pillTemplate = chat.querySelector('[data-chat-message-file-template]');
    const imageTemplate = chat.querySelector('[data-chat-image-template]');
    const viewer = chat.querySelector('[data-chat-image-dialog]');
    const original = viewer.querySelector('[data-chat-original]');
    const imageStatus = viewer.querySelector('[data-chat-image-status]');
    let imageTrigger;
    let dragDepth = 0;
    let viewedThread;

    function directory(thread) {
        if (!directories.has(thread)) directories.set(thread, { files: null, cursor: null, stale: true });
        return directories.get(thread);
    }

    function canAttach(thread) {
        return Boolean(thread && !thread.deleted && !thread.record.archived && !thread.sending && !thread.recoveringDraft);
    }

    function setDragging(dragging) {
        composer.toggleAttribute('data-chat-dragging', dragging);
        overlay.hidden = !dragging;
    }

    function syncDraftControls() {
        const enabled = canAttach(getThread());
        picker.disabled = attach.disabled = !enabled;
        for (const button of chips.querySelectorAll('[data-chat-remove-file]')) button.disabled = !enabled;
        if (!enabled) {
            dragDepth = 0;
            setDragging(false);
        }
    }

    function renderDraft(thread) {
        const rows = (thread?.attachmentDraft ?? []).map(({ uploadId, file }) => {
            const chip = draftTemplate.content.firstElementChild.cloneNode(true);
            const name = chip.querySelector('[data-chat-draft-name]');
            name.textContent = file.name;
            name.title = `${file.name} · ${formatSize(file.size)}`;
            const remove = chip.querySelector('[data-chat-remove-file]');
            remove.dataset.chatRemoveFile = uploadId;
            remove.setAttribute('aria-label', `Remover ${file.name}`);
            return chip;
        });
        chips.replaceChildren(...rows);
        chips.hidden = rows.length === 0;
        syncDraftControls();
    }

    function addFiles(thread, files) {
        if (!files.length) return;
        const limits = directory(thread).limits;
        const limit = limits?.max_files ?? 10;
        let bytes = thread.attachmentDraft.reduce((total, { file }) => total + file.size, 0);
        let added = 0;
        let warning = '';
        for (const file of files) {
            if (thread.attachmentDraft.length >= limit) {
                warning ||= `Anexe até ${limit} arquivos por mensagem.`;
                break;
            }
            if (limits && file.size > limits.max_file_bytes) {
                warning ||= `“${file.name}” excede o limite de ${formatSize(limits.max_file_bytes)} por arquivo.`;
                continue;
            }
            if (limits && bytes + file.size > limits.max_batch_bytes) {
                warning ||= `Os anexos podem somar até ${formatSize(limits.max_batch_bytes)} por mensagem.`;
                continue;
            }
            thread.attachmentDraft.push({ file, uploadId: newId(), stored: null });
            bytes += file.size;
            added++;
        }
        if (added) {
            if (thread === getThread()) renderDraft(thread);
            draftChanged(thread);
            if (thread === getThread()) status.textContent = added === 1 ? 'Arquivo anexado ao rascunho.' : `${added} arquivos anexados ao rascunho.`;
        }
        if (warning) draftFeedback(thread, warning);
    }

    function discardUpload(thread, entry) {
        if (entry.stored) void request(attachmentPath(thread, entry.stored), undefined, 'DELETE').catch(() => {});
    }

    function removeFile(button) {
        const thread = getThread();
        if (!canAttach(thread)) return;
        const index = thread.attachmentDraft.findIndex((file) => file.uploadId === button.dataset.chatRemoveFile);
        if (index < 0) return;
        const [removed] = thread.attachmentDraft.splice(index, 1);
        discardUpload(thread, removed);
        renderDraft(thread);
        draftChanged(thread);
        status.textContent = 'Anexo removido.';
        const remaining = chips.querySelectorAll('[data-chat-remove-file]');
        (remaining[Math.min(index, remaining.length - 1)] ?? attach).focus({ preventScroll: true });
    }

    function clearDraft(thread) {
        thread.attachmentDraft = [];
        if (thread === getThread()) renderDraft(thread);
    }

    function resetUploads(thread) {
        for (const entry of thread.attachmentDraft) {
            discardUpload(thread, entry);
            entry.stored = null;
            entry.uploadId = newId();
        }
        if (thread === getThread()) renderDraft(thread);
    }

    async function stage(thread, progress, signal) {
        const total = thread.attachmentDraft.length;
        const ids = [];
        for (const [index, entry] of thread.attachmentDraft.entries()) {
            signal.throwIfAborted();
            if (!entry.stored) {
                progress(`Enviando arquivo ${index + 1} de ${total}…`);
                const query = new URLSearchParams({ name: entry.file.name, upload_id: entry.uploadId });
                try {
                    const { attachment } = await request(`${attachmentPath(thread)}?${query}`, entry.file, 'POST', { signal });
                    if (!validAttachment(attachment)) throw new Error('invalid_attachment_response');
                    entry.stored = attachment;
                } catch (error) {
                    error.attachmentName = entry.file.name;
                    throw error;
                }
            }
            ids.push(entry.stored.id);
        }
        signal.throwIfAborted();
        return ids;
    }

    function imageButton(thread, file) {
        const button = imageTemplate.content.firstElementChild.cloneNode(true);
        const path = attachmentPath(thread, file);
        button.dataset.chatImageOpen = path;
        button.setAttribute('aria-label', `Ampliar ${file.name}`);
        button.title = file.name;
        button.querySelector('[data-chat-file-name]').textContent = file.name;
        button.querySelector('[data-chat-file-meta]').textContent = formatSize(file.size);
        const thumbnail = button.querySelector('img');
        thumbnail.addEventListener('error', () => {
            thumbnail.hidden = true;
            button.querySelector('[data-chat-thumb-fallback]').hidden = false;
        }, { once: true });
        thumbnail.src = path + '?view=thumbnail';
        return button;
    }

    function openImage(button) {
        const path = button.dataset.chatImageOpen;
        const name = button.querySelector('[data-chat-file-name]').textContent;
        const download = viewer.querySelector('[data-chat-image-download]');
        download.href = path;
        download.download = name;
        download.setAttribute('aria-label', `Baixar ${name}`);
        viewer.querySelector('[data-chat-image-title]').textContent = name;
        imageStatus.textContent = 'Carregando imagem…';
        imageStatus.hidden = false;
        const image = new Image();
        image.alt = name;
        image.decoding = 'async';
        image.hidden = true;
        image.addEventListener('load', () => {
            if (image.parentNode !== original) return;
            image.hidden = false;
            imageStatus.hidden = true;
        }, { once: true });
        image.addEventListener('error', () => {
            if (image.parentNode === original) imageStatus.textContent = 'Não foi possível exibir a imagem.';
        }, { once: true });
        original.replaceChildren(image);
        imageTrigger = button;
        viewer.showModal();
        image.src = path + '?view=image';
    }

    function renderDirectory(thread, updateList = false) {
        const state = thread ? directory(thread) : null;
        if (updateList) {
            const focused = panelList.contains(document.activeElement) ? document.activeElement : null;
            const previous = new Map([...panelList.children].map((row) => [row.dataset.attachmentId, row]));
            const rows = (state?.files ?? []).map((file) => {
                if (previous.has(file.id)) return previous.get(file.id);
                let row;
                if (imageTypes.has(file.media_type)) {
                    row = document.createElement('li');
                    row.append(imageButton(thread, file));
                } else {
                    row = fileTemplate.content.firstElementChild.cloneNode(true);
                    nameDownload(row.querySelector('[data-chat-file-download]'), thread, file);
                    row.querySelector('[data-chat-file-name]').textContent = file.name;
                    row.querySelector('[data-chat-file-meta]').textContent = formatSize(file.size);
                }
                row.dataset.attachmentId = file.id;
                return row;
            });
            if (panelList.children.length !== rows.length || rows.some((row, index) => row !== panelList.children[index])) {
                panelList.replaceChildren(...rows);
                if (focused?.isConnected) focused.focus({ preventScroll: true });
            }
        }
        panelList.setAttribute('aria-busy', String(Boolean(state?.loading)));
        fileCount.hidden = !state?.files;
        fileCount.textContent = state?.files ? `${state.files.length}${state.cursor ? '+' : ''}` : '';
        panelRetry.hidden = !state?.error;
        panelMore.hidden = !state?.cursor;
        panelMore.disabled = Boolean(state?.loading);
        const message = state?.error ? 'Não foi possível carregar os arquivos.'
            : state?.files ? (state.files.length ? '' : 'Nenhum arquivo nesta conversa.') : 'Carregando arquivos…';
        panelStatus.hidden = !message;
        panelStatus.textContent = message;
    }

    async function loadDirectory(thread, append = false) {
        if (!thread || thread.deleted) return;
        const state = directory(thread);
        if (state.loading || (append && !state.cursor)) return;
        const pagingWithFocus = append && thread === viewedThread && document.activeElement === panelMore;
        const previousCount = state.files?.length ?? 0;
        state.loading = true;
        state.stale = false;
        state.error = false;
        if (thread === viewedThread) renderDirectory(thread);
        try {
            const query = append ? `?${new URLSearchParams({ cursor: state.cursor })}` : '';
            const page = await request(`${attachmentPath(thread)}${query}`);
            if (thread.deleted) return;
            if (!Array.isArray(page.attachments)) throw new Error('invalid_attachment_list');
            const files = new Map((append ? state.files : []).map((file) => [file.id, file]));
            for (const file of page.attachments.filter(validAttachment)) files.set(file.id, file);
            state.files = [...files.values()];
            state.cursor = page.next_cursor ?? null;
            state.limits = page.limits;
        } catch {
            state.error = true;
            state.stale = true;
        } finally {
            state.loading = false;
            if (thread === viewedThread) {
                renderDirectory(thread, !state.error);
                if (pagingWithFocus && [panelMore, document.body].includes(document.activeElement)) {
                    const next = state.error ? panelRetry : panelList.children[previousCount]?.firstElementChild ?? panelMore;
                    next.focus({ preventScroll: true });
                }
                if (state.stale && !state.error) void loadDirectory(thread);
            }
        }
    }

    function showDirectory(thread) {
        if (thread === viewedThread) return;
        viewedThread = thread;
        if (!thread) return;
        renderDirectory(thread, true);
        void loadDirectory(thread);
    }

    function refreshDirectory(thread) {
        directory(thread).stale = true;
        if (thread === viewedThread) void loadDirectory(thread);
    }

    function renderMessageFiles(thread, container, attachments = []) {
        const links = attachments.filter(validAttachment).map((file) => {
            if (imageTypes.has(file.media_type)) return imageButton(thread, file);
            const link = pillTemplate.content.firstElementChild.cloneNode(true);
            nameDownload(link, thread, file);
            link.querySelector('span').textContent = file.name;
            return link;
        });
        container.replaceChildren(...links);
        container.hidden = links.length === 0;
    }

    async function recoverFiles(thread, attachments = []) {
        const files = [];
        for (const attachment of attachments.filter(validAttachment)) {
            const blob = await request(attachmentPath(thread, attachment), undefined, 'GET', { binaryResponse: true });
            files.push(new File([blob], attachment.name, { type: blob.type }));
        }
        return files;
    }

    const hasFiles = (event) => Array.from(event.dataTransfer?.types ?? []).includes('Files');
    chat.addEventListener('click', (event) => {
        const button = event.target.closest('[data-chat-image-open]');
        if (button && !viewer.open) openImage(button);
    });
    viewer.querySelector('[data-chat-image-close]').addEventListener('click', () => viewer.close());
    viewer.addEventListener('click', (event) => {
        if (event.target === viewer) viewer.close();
    });
    viewer.addEventListener('close', () => {
        if (viewer.open) return;
        original.replaceChildren();
        if (imageTrigger?.isConnected) imageTrigger.focus({ preventScroll: true });
        imageTrigger = null;
    });
    attach.addEventListener('click', () => { if (canAttach(getThread())) picker.click(); });
    picker.addEventListener('change', () => {
        const thread = getThread();
        if (canAttach(thread)) addFiles(thread, [...picker.files]);
        picker.value = '';
    });
    chips.addEventListener('click', (event) => {
        const button = event.target.closest('[data-chat-remove-file]');
        if (button) removeFile(button);
    });
    conversation.addEventListener('dragenter', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        if (canAttach(getThread())) {
            dragDepth++;
            setDragging(true);
        }
    });
    chat.addEventListener('dragover', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        const overConversation = conversation.contains(event.target);
        event.dataTransfer.dropEffect = overConversation && canAttach(getThread()) ? 'copy' : 'none';
        if (!overConversation && dragDepth) {
            dragDepth = 0;
            setDragging(false);
        }
    });
    conversation.addEventListener('dragleave', () => {
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0) setDragging(false);
    });
    chat.addEventListener('drop', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        dragDepth = 0;
        setDragging(false);
        const thread = getThread();
        if (conversation.contains(event.target) && canAttach(thread)) addFiles(thread, [...event.dataTransfer.files]);
    });
    panelMore.addEventListener('click', () => { void loadDirectory(viewedThread, true); });
    panelRetry.addEventListener('click', () => { void loadDirectory(viewedThread); });

    return { addFiles, clearDraft, recoverFiles, refreshDirectory, renderDraft, renderMessageFiles, resetUploads, showDirectory, stage, syncDraftControls };
}
