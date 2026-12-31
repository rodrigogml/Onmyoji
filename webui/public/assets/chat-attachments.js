import { notifyChat, showChatFeedback } from './chat-notifications.js';
import { bindChatRecorder } from './chat-recorder.js';
import { openAttachmentDrafts } from './chat-draft-attachments.js';
import { messageTextLimit } from './chat-shared-content.js';
import { bindComposerPaste, pastedTextInsertion, preparePastedImages } from './chat-composer.js';
import { updateSpecialistPrompt } from './chat-specialists.js';

const sizeFormat = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 });
const attachmentId = /^[A-Za-z0-9_-]{16,64}$/;
const imageTypes = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);
const audioTypes = new Set(['audio/webm', 'audio/mp4', 'audio/ogg', 'audio/mpeg', 'audio/wav', 'audio/flac', 'audio/aac']);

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
    return left.length === right.length && left.every((file, index) =>
        file.id === right[index].id && file.media_type === right[index].media_type);
}

export function bindChatAttachments(chat, {
    getThread, request, newId, draftChanged, draftFeedback, legacyDraftText, draftRestored, attachmentTextAdded, storageFeedback, controlsChanged,
}) {
    const composer = chat.querySelector('[data-chat-composer]');
    const input = composer.querySelector('[data-chat-input]');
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
    const audioTemplate = chat.querySelector('[data-chat-audio-template]');
    const draftRows = new Map();
    const transcriptions = new WeakMap();
    const transcribing = (thread) => transcriptions.has(thread);
    const draftStorage = openAttachmentDrafts(chat.dataset.chatDraftScope, chat.dataset.chatLegacyDraftScope);
    const viewer = chat.querySelector('[data-chat-image-dialog]');
    const original = viewer.querySelector('[data-chat-original]');
    const imageStatus = viewer.querySelector('[data-chat-image-status]');
    let imageTrigger;
    let dragDepth = 0;
    let viewedThread;
    const storageId = (thread) => thread.id ?? (thread.record.project_id ? `new.${thread.record.project_id}` : 'new');

    function directory(thread) {
        if (!directories.has(thread)) directories.set(thread, { files: null, cursor: null, stale: true });
        return directories.get(thread);
    }

    function canAttach(thread) {
        return Boolean(thread && !thread.deleted && !thread.record.archived && !thread.sending && !thread.recoveringDraft
            && !thread.attachmentDraftRestore && !thread.committingDraftFile);
    }

    function syncStorageStatus(thread) {
        if (thread !== getThread()) return;
        if (thread.attachmentDraftRestore || thread.attachmentDraftWrite) chips.setAttribute('aria-busy', 'true');
        else chips.removeAttribute('aria-busy');
    }

    function restoreDraft(thread, refresh = false) {
        if (thread.attachmentDraftRestore || (!refresh && thread.attachmentDraftRestore !== undefined)) {
            return thread.attachmentDraftRestore;
        }
        const initialText = thread.draft;
        let restored;
        const pending = draftStorage.load(storageId(thread), legacyDraftText(thread))
            .then((draft) => {
                if (thread.attachmentDraftRestore !== pending || thread.deleted) return;
                thread.attachmentDraft = draft.entries;
                if (thread.draft === initialText) {
                    thread.draft = draft.text;
                    thread.specialistDraft = draft.specialist ?? null;
                }
                if (refresh || (!thread.attempt && draft.attempt?.text === thread.draft.trim())) thread.attempt = draft.attempt;
                restored = draft;
            })
            .catch(() => {
                if (thread.attachmentDraftRestore === pending && !thread.deleted) {
                    storageFeedback(thread, 'O navegador não conseguiu restaurar o rascunho.');
                }
            })
            .finally(() => {
                if (thread.attachmentDraftRestore !== pending) return;
                thread.attachmentDraftRestore = null;
                draftRestored(thread, restored);
                if (thread === getThread() && chat.isConnected) {
                    renderDraft(thread);
                    controlsChanged();
                }
            });
        thread.attachmentDraftRestore = pending;
        syncStorageStatus(thread);
        return pending;
    }

    function persistDraft(thread, operation) {
        const pending = operation.then(
            (result) => {
                storageFeedback(thread, '');
                return result;
            },
            () => {
                if (!thread.deleted) storageFeedback(thread, 'O navegador não conseguiu salvar o rascunho para reabrir a conversa.');
                return null;
            },
        );
        thread.attachmentDraftWrite = pending;
        syncStorageStatus(thread);
        return pending.finally(() => {
            if (thread.attachmentDraftWrite !== pending) return;
            thread.attachmentDraftWrite = null;
            syncStorageStatus(thread);
        });
    }

    function draftCheckpoint(thread) {
        return { text: thread.draft, specialist: thread.specialistDraft, uploadIds: thread.attachmentDraft.map((entry) => entry.uploadId) };
    }

    function persistFiles(thread, previousIds) {
        return persistDraft(thread, draftStorage.save(storageId(thread), thread.attachmentDraft, previousIds));
    }

    async function addSharedContent(thread, token) {
        const result = await draftStorage.addShare(storageId(thread), token, newId, directory(thread).limits, formatSize);
        if (result.draft) {
            thread.draft = result.draft.text;
            thread.specialistDraft = result.draft.specialist ?? null;
            thread.attachmentDraft = result.draft.entries;
            draftChanged(thread);
        }
        return result;
    }

    function persistDraftText(thread) {
        return persistDraft(thread, draftStorage.saveText(storageId(thread), thread.draft, thread.specialistDraft));
    }

    function persistDraftAttempt(thread) {
        return persistDraft(thread, draftStorage.saveAttempt(thread.id, thread.attempt, draftCheckpoint(thread)));
    }

    function moveDraft(source, destination) {
        destination.attachmentDraft = source.attachmentDraft;
        destination.specialistDraft = source.specialistDraft;
        destination.attachmentDraftRestore = null;
        return persistDraft(destination, draftStorage.move(storageId(source), destination.id, source.draft, destination.attachmentDraft, source.specialistDraft));
    }

    function applyCapabilities(thread, page) {
        directory(thread).limits = page.limits;
        const available = page.voice_replies === true;
        if (thread.voiceAvailable !== available) {
            thread.voiceAvailable = available;
            if (thread === getThread()) controlsChanged();
        }
    }

    async function primeCapabilities(thread) {
        const state = directory(thread);
        if (!state.limits && !state.capabilitiesRequest) {
            const path = thread.id ? `${attachmentPath(thread)}?limit=1` : '/api/conversations/options?attachments=1';
            state.capabilitiesRequest = request(path)
                .then((page) => { if (!thread.deleted) applyCapabilities(thread, page); })
                .finally(() => { delete state.capabilitiesRequest; });
        }
        await state.capabilitiesRequest;
    }

    const recorder = bindChatRecorder(composer, {
        getThread, canAttach: (thread) => canAttach(thread) && !transcribing(thread),
        addFiles, saveRecording, report: draftFeedback, changed: controlsChanged,
        async captureLimit(thread) {
            await primeCapabilities(thread);
            const { max_files, max_file_bytes, max_batch_bytes, max_audio_bytes, max_audio_seconds } = directory(thread).limits;
            if (thread.attachmentDraft.length >= max_files) return { bytes: 0 };
            const used = thread.attachmentDraft.reduce((sum, entry) => sum + entry.file.size, 0);
            return { bytes: Math.min(max_audio_bytes ?? max_file_bytes, max_batch_bytes - used),
                seconds: max_audio_seconds ?? 0 };
        },
    });

    function setDragging(dragging) {
        composer.toggleAttribute('data-chat-dragging', dragging);
        overlay.hidden = !dragging;
    }

    function syncDraftControls() {
        const thread = getThread();
        const enabled = canAttach(thread);
        picker.disabled = attach.disabled = !enabled;
        for (const [id, { remove, transcribe, paste }] of draftRows) {
            remove.disabled = !enabled || transcriptions.get(thread) === id;
            transcribe.disabled = !enabled || transcribing(thread) || recorder.active(thread);
            paste.disabled = !enabled || input.readOnly || transcribing(thread);
        }
        recorder.sync();
        if (!enabled) {
            dragDepth = 0;
            setDragging(false);
        }
    }

    function renderDraft(thread) {
        const entries = thread?.attachmentDraft ?? [];
        const live = new Set(entries.map((entry) => entry.uploadId));
        for (const [id, row] of draftRows) {
            if (!live.has(id)) {
                row.node.remove();
                if (row.url) URL.revokeObjectURL(row.url);
                draftRows.delete(id);
            }
        }
        for (const { uploadId, file, voiceNote, pastedText } of entries) {
            if (draftRows.has(uploadId)) continue;
            const chip = draftTemplate.content.firstElementChild.cloneNode(true);
            const name = chip.querySelector('[data-chat-draft-name]');
            name.textContent = file.name;
            name.title = `${file.name} · ${formatSize(file.size)}`;
            const remove = chip.querySelector('[data-chat-remove-file]');
            remove.dataset.chatRemoveFile = uploadId;
            remove.setAttribute('aria-label', `Remover ${file.name}`);
            const transcribe = chip.querySelector('[data-chat-transcribe-file]');
            transcribe.hidden = !voiceNote;
            transcribe.dataset.chatTranscribeFile = uploadId;
            const paste = chip.querySelector('[data-chat-paste-file]');
            paste.hidden = !pastedText;
            paste.dataset.chatPasteFile = uploadId;
            const row = { node: chip, remove, transcribe, paste };
            if (imageTypes.has(file.type)) {
                row.url = URL.createObjectURL(file);
                const image = document.createElement('img');
                image.alt = '';
                image.className = 'chat-draft-image';
                image.src = row.url;
                chip.querySelector('[data-chat-draft-icon]').replaceChildren(image);
            }
            if (file.type.startsWith('audio/')) {
                row.url = URL.createObjectURL(file);
                const audio = document.createElement('audio');
                audio.controls = true;
                audio.preload = 'metadata';
                audio.src = row.url;
                audio.setAttribute('aria-label', `Ouvir ${file.name}`);
                chip.classList.add('chat-audio-draft');
                chip.append(audio);
            }
            chips.append(chip);
            draftRows.set(uploadId, row);
        }
        chips.hidden = !entries.length;
        syncStorageStatus(thread);
        syncDraftControls();
    }

    function addFiles(thread, files, voiceNotes = [], { staged = [], pastedText = false } = {}) {
        if (!files.length) return [];
        const { uploadIds } = draftCheckpoint(thread);
        const limits = directory(thread).limits;
        const limit = limits?.max_files ?? 50;
        let bytes = thread.attachmentDraft.reduce((total, { file }) => total + file.size, 0);
        const added = [];
        let warning = '';
        for (const [index, file] of files.entries()) {
            const stored = staged[index] ?? null;
            if (!stored && thread.attachmentDraft.length >= limit) {
                warning ||= `Anexe até ${limit} arquivos por mensagem.`;
                break;
            }
            if (!stored && limits && file.size > limits.max_file_bytes) {
                warning ||= `“${file.name}” excede o limite de ${formatSize(limits.max_file_bytes)} por arquivo.`;
                continue;
            }
            if (!stored && limits && bytes + file.size > limits.max_batch_bytes) {
                warning ||= `Os anexos podem somar até ${formatSize(limits.max_batch_bytes)} por mensagem.`;
                continue;
            }
            const entry = { file, voiceNote: voiceNotes.includes(file), pastedText, uploadId: newId(), stored };
            if (stored) thread.attachmentDraft.splice(index, 0, entry);
            else thread.attachmentDraft.push(entry);
            bytes += file.size;
            added.push(entry);
        }
        if (added.length) {
            void persistFiles(thread, uploadIds);
            if (thread === getThread()) renderDraft(thread);
            draftChanged(thread);
            if (thread === getThread()) status.textContent = added.length === 1 ? 'Arquivo anexado ao rascunho.' : `${added.length} arquivos anexados ao rascunho.`;
        }
        if (warning) draftFeedback(thread, warning, 'warning');
        return added;
    }

    function discardUpload(thread, entry) {
        if (entry.stored) void request(attachmentPath(thread, entry.stored), undefined, 'DELETE').catch(() => {});
    }

    async function pasteImages(thread, files) {
        if (!canAttach(thread)) return;
        thread.committingDraftFile = true;
        controlsChanged();
        try {
            const { images, failed } = await preparePastedImages(files);
            if (thread.deleted) return;
            addFiles(thread, images);
            if (failed) draftFeedback(thread, 'Não foi possível ler uma das imagens da área de transferência.', 'warning');
        } finally {
            thread.committingDraftFile = false;
            controlsChanged();
        }
    }

    async function pasteDraftFile(button) {
        const thread = getThread();
        if (button.disabled || !canAttach(thread)) return;
        const entry = thread.attachmentDraft.find(({ uploadId }) => uploadId === button.dataset.chatPasteFile);
        if (!entry?.pastedText) return;
        thread.committingDraftFile = true;
        controlsChanged();
        try {
            const text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(await entry.file.arrayBuffer());
            if (!chat.isConnected || thread.deleted || getThread() !== thread) return;
            const insertion = pastedTextInsertion(input, text);
            const next = { draft: thread.draft, specialistDraft: thread.specialistDraft };
            updateSpecialistPrompt(next, insertion.text);
            const saved = await persistDraft(thread, draftStorage.replaceWithText(storageId(thread), entry.uploadId,
                insertion.text, draftCheckpoint(thread), next.specialistDraft));
            if (!saved) throw new Error('draft_changed');
            if (thread.deleted) return;
            thread.draft = insertion.text;
            thread.specialistDraft = next.specialistDraft;
            thread.attachmentDraft = thread.attachmentDraft.filter((file) => file !== entry);
            discardUpload(thread, entry);
            attachmentTextAdded(thread, insertion.caret);
            draftChanged(thread);
            if (thread === getThread()) status.textContent = 'Texto inserido na mensagem.';
        } catch {
            if (!thread.deleted) draftFeedback(thread, 'Não foi possível colar o texto no rascunho. O anexo foi preservado.');
        } finally {
            thread.committingDraftFile = false;
            if (thread === getThread() && chat.isConnected) renderDraft(thread);
            controlsChanged();
        }
    }

    function saveRecording(thread, file, transcribe) {
        const [entry] = addFiles(thread, [file], [file]);
        if (transcribe && entry) void transcribeRecording(thread, entry.uploadId);
        return Boolean(entry);
    }

    async function transcribeRecording(thread, id) {
        if (!canAttach(thread) || transcribing(thread) || recorder.active(thread)) return;
        const entry = thread.attachmentDraft.find(({ uploadId, voiceNote }) => uploadId === id && voiceNote);
        if (!entry) return;
        const action = draftRows.get(id)?.transcribe;
        if (thread === getThread() && document.activeElement === action) input.focus({ preventScroll: true });
        transcriptions.set(thread, id);
        draftFeedback(thread, 'Transcrevendo áudio…', 'pending');
        controlsChanged();
        try {
            const { text } = await request('/api/conversations/draft-transcription/attachments', entry.file, 'POST', { timeoutMs: 345000 });
            if (!canAttach(thread) || !thread.attachmentDraft.includes(entry)) return;
            if (typeof text !== 'string' || !text.trim()) {
                draftFeedback(thread, 'Nenhuma fala foi reconhecida.');
                return;
            }
            const separator = thread.draft && !thread.draft.endsWith('\n') ? '\n' : '';
            const combined = thread.draft + separator + text;
            if ([...combined].length > messageTextLimit) {
                draftFeedback(thread, 'A transcrição excederia o limite da mensagem. Reduza o texto e tente novamente.');
                return;
            }
            thread.committingDraftFile = true;
            controlsChanged();
            const saved = await persistDraft(thread, draftStorage.replaceWithText(storageId(thread), id, combined, draftCheckpoint(thread)));
            if (thread.deleted) return;
            if (!saved) {
                draftFeedback(thread, 'Não foi possível salvar a transcrição no rascunho. A gravação foi preservada.');
                return;
            }
            thread.draft = combined;
            thread.attachmentDraft = thread.attachmentDraft.filter((file) => file !== entry);
            attachmentTextAdded(thread);
            discardUpload(thread, entry);
            draftChanged(thread);
            if (thread === getThread()) status.textContent = 'Transcrição adicionada à mensagem.';
        } catch (error) {
            if (thread.deleted) return;
            const message = error.code === 'transcription_empty' ? 'Nenhuma fala foi reconhecida.'
                : error.code === 'transcription_unavailable' ? 'Confira o perfil EccoVox em Áudio e tente novamente.'
                : 'Não foi possível transcrever o áudio. Tente novamente.';
            draftFeedback(thread, message);
        } finally {
            transcriptions.delete(thread);
            thread.committingDraftFile = false;
            if (thread.sendFeedback?.kind === 'pending' && thread.sendFeedback.source === 'attachments') draftFeedback(thread, '');
            if (thread === getThread() && chat.isConnected) renderDraft(thread);
            controlsChanged();
        }
    }

    function removeFile(button) {
        const thread = getThread();
        if (!canAttach(thread) || button.disabled) return;
        const index = thread.attachmentDraft.findIndex((file) => file.uploadId === button.dataset.chatRemoveFile);
        if (index < 0) return;
        const { uploadIds } = draftCheckpoint(thread);
        const [removed] = thread.attachmentDraft.splice(index, 1);
        discardUpload(thread, removed);
        void persistFiles(thread, uploadIds);
        renderDraft(thread);
        draftChanged(thread);
        status.textContent = 'Anexo removido.';
        const remaining = chips.querySelectorAll('[data-chat-remove-file]');
        (remaining[Math.min(index, remaining.length - 1)] ?? attach).focus({ preventScroll: true });
    }

    function clearDraft(thread, specialist = null) {
        const expected = thread.deleted ? undefined : draftCheckpoint(thread);
        thread.attachmentDraftRestore = null;
        thread.attachmentDraft = [];
        thread.specialistDraft = specialist;
        if (thread === getThread()) renderDraft(thread);
        return persistDraft(thread, draftStorage.clear(storageId(thread), expected, specialist));
    }

    function resetUploads(thread) {
        const { uploadIds } = draftCheckpoint(thread);
        for (const entry of thread.attachmentDraft) {
            discardUpload(thread, entry);
            entry.stored = null;
            entry.uploadId = newId();
        }
        void persistFiles(thread, uploadIds);
        if (thread === getThread()) renderDraft(thread);
    }

    async function stage(thread, progress, signal) {
        const total = thread.attachmentDraft.length;
        const attachmentIds = [];
        const voiceNoteIds = [];
        for (const [index, entry] of thread.attachmentDraft.entries()) {
            signal.throwIfAborted();
            if (!entry.stored) {
                progress(`Enviando arquivo ${index + 1} de ${total}…`);
                const query = new URLSearchParams({ name: entry.file.name, upload_id: entry.uploadId });
                try {
                    const { attachment } = await request(`${attachmentPath(thread)}?${query}`, entry.file, 'POST', { signal });
                    if (!validAttachment(attachment)) throw new Error('invalid_attachment_response');
                    entry.stored = attachment;
                    await persistDraft(thread, draftStorage.saveStaged(thread.id, [entry]));
                } catch (error) {
                    error.attachmentName = entry.file.name;
                    throw error;
                }
            }
            attachmentIds.push(entry.stored.id);
            if (entry.voiceNote) voiceNoteIds.push(entry.stored.id);
        }
        signal.throwIfAborted();
        return { attachmentIds, voiceNoteIds };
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

    function audioCard(thread, file, voiceNote = false) {
        const card = audioTemplate.content.firstElementChild.cloneNode(true);
        const name = card.querySelector('[data-chat-audio-name]');
        name.textContent = voiceNote ? 'Mensagem de voz' : file.name;
        name.title = file.name;
        const audio = card.querySelector('audio');
        audio.setAttribute('aria-label', `Ouvir ${file.name}`);
        audio.src = attachmentPath(thread, file) + '?view=audio';
        nameDownload(card.querySelector('[data-chat-audio-download]'), thread, file);
        return card;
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
            if (image.parentNode !== original || !viewer.open) return;
            imageStatus.hidden = true;
            notifyChat(download, { kind: 'error', text: 'Não foi possível exibir a imagem.' },
                { key: 'chat-image', dialog: viewer });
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
                const prior = previous.get(file.id);
                if (prior && prior.dataset.mediaType === file.media_type) return prior;
                let row;
                if (imageTypes.has(file.media_type) || audioTypes.has(file.media_type)) {
                    row = document.createElement('li');
                    row.append(audioTypes.has(file.media_type) ? audioCard(thread, file) : imageButton(thread, file));
                } else {
                    row = fileTemplate.content.firstElementChild.cloneNode(true);
                    nameDownload(row.querySelector('[data-chat-file-download]'), thread, file);
                    row.querySelector('[data-chat-file-name]').textContent = file.name;
                    row.querySelector('[data-chat-file-meta]').textContent = formatSize(file.size);
                }
                row.dataset.attachmentId = file.id;
                row.dataset.mediaType = file.media_type;
                return row;
            });
            if (panelList.children.length !== rows.length || rows.some((row, index) => row !== panelList.children[index])) {
                let next = panelList.firstElementChild;
                for (const row of rows) {
                    if (row === next) next = next.nextElementSibling;
                    else panelList.insertBefore(row, next);
                }
                while (next) {
                    const following = next.nextElementSibling;
                    next.remove();
                    next = following;
                }
                if (focused?.isConnected) focused.focus({ preventScroll: true });
            }
        }
        const busy = String(Boolean(state?.loading && !state.loading.background));
        if (panelList.getAttribute('aria-busy') !== busy) panelList.setAttribute('aria-busy', busy);
        fileCount.hidden = !state?.files;
        const count = state?.files ? `${state.files.length}${state.cursor ? '+' : ''}` : '';
        if (fileCount.textContent !== count) fileCount.textContent = count;
        panelRetry.hidden = !state?.error;
        panelMore.hidden = !state?.cursor;
        panelMore.disabled = busy === 'true';
        const message = state?.error ? 'Não foi possível carregar os arquivos.'
            : state?.files ? (state.files.length ? '' : 'Nenhum arquivo nesta conversa.') : 'Carregando arquivos…';
        panelStatus.hidden = !message;
        showChatFeedback(panelStatus, message, state?.error ? 'error' : '');
    }

    async function loadDirectory(thread, { append = false, background = false } = {}) {
        if (!thread || thread.deleted) return;
        const state = directory(thread);
        if (state.loading && (!state.loading.background || background)) return;
        if (append && !state.cursor) return;
        const pagingWithFocus = append && thread === viewedThread && document.activeElement === panelMore;
        const previousCount = state.files?.length ?? 0;
        state.stale = append && (state.stale || Boolean(state.loading?.background));
        const operation = { background: background && Boolean(state.files) };
        state.loading = operation;
        if (!operation.background) {
            state.error = false;
            if (thread === viewedThread) renderDirectory(thread);
        }
        let succeeded = false;
        try {
            const files = new Map((append ? state.files : []).map(file => [file.id, file]));
            const wanted = operation.background ? Math.max(50, previousCount) : 0;
            let cursor = append ? state.cursor : null;
            do {
                const params = new URLSearchParams();
                if (cursor) params.set('cursor', cursor);
                if (wanted) params.set('limit', Math.min(100, wanted - files.size));
                const page = await request(`${attachmentPath(thread)}${params.size ? `?${params}` : ''}`);
                if (thread.deleted || state.loading !== operation) return;
                if (!Array.isArray(page.attachments)) throw new Error('invalid_attachment_list');
                for (const file of page.attachments.filter(validAttachment)) files.set(file.id, file);
                applyCapabilities(thread, page);
                if (page.next_cursor === cursor) break;
                cursor = page.next_cursor ?? null;
            } while (cursor && files.size < wanted);
            state.files = [...files.values()];
            state.cursor = cursor;
            state.error = false;
            succeeded = true;
        } catch {
            if (state.loading === operation) {
                if (!operation.background) state.error = true;
                state.stale = true;
            }
        } finally {
            if (state.loading === operation) {
                state.loading = null;
                if (thread === viewedThread && !thread.deleted) {
                    renderDirectory(thread, succeeded);
                    if (pagingWithFocus && [panelMore, document.body].includes(document.activeElement)) {
                        const next = state.error ? panelRetry : panelList.children[previousCount]?.firstElementChild ?? panelMore;
                        next.focus({ preventScroll: true });
                    }
                    if (state.stale && succeeded) void loadDirectory(thread, { background: true });
                }
            }
        }
    }

    function showDirectory(thread) {
        if (thread === viewedThread) return;
        viewedThread = thread;
        if (!thread) return;
        renderDirectory(thread, true);
        void loadDirectory(thread, { background: true });
    }

    function refreshDirectory(thread) {
        directory(thread).stale = true;
        if (thread === viewedThread) void loadDirectory(thread, { background: true });
    }

    function renderFile(thread, file, kind, caption) {
        if (!validAttachment(file)) return null;
        if (kind === 'sticker' && ['image/webp', 'video/webm'].includes(file.media_type)) {
            const video = file.media_type === 'video/webm';
            const sticker = document.createElement(video ? 'video' : 'img');
            sticker.className = 'chat-sticker';
            if (video) {
                sticker.setAttribute('aria-label', caption || file.name);
                sticker.controls = true;
                sticker.muted = true;
                sticker.playsInline = true;
                sticker.preload = 'metadata';
            } else {
                sticker.alt = caption || file.name;
                sticker.loading = 'lazy';
            }
            const reducedMotion = !video && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            sticker.src = attachmentPath(thread, file) + (reducedMotion ? '?view=thumbnail' : '?view=sticker');
            return sticker;
        }
        if (kind !== 'file' && imageTypes.has(file.media_type)) return imageButton(thread, file);
        if (kind !== 'file' && audioTypes.has(file.media_type)) return audioCard(thread, file, kind === 'voice');
        const link = pillTemplate.content.firstElementChild.cloneNode(true);
        nameDownload(link, thread, file);
        link.querySelector('span').textContent = file.name;
        return link;
    }

    function renderMessageFiles(thread, container, attachments = [], voiceNoteIds = []) {
        const links = attachments.filter(validAttachment).map((file) =>
            renderFile(thread, file, voiceNoteIds.includes(file.id) ? 'voice' : undefined));
        container.replaceChildren(...links);
        container.hidden = links.length === 0;
    }

    async function recoverFiles(thread, attachments = [], voiceNoteIds = []) {
        const files = [];
        const voiceNotes = [];
        const recovered = attachments.filter(validAttachment);
        for (const attachment of recovered) {
            const blob = await request(attachmentPath(thread, attachment), undefined, 'GET', { binaryResponse: true });
            const file = new File([blob], attachment.name, { type: attachment.media_type || blob.type });
            files.push(file);
            if (voiceNoteIds.includes(attachment.id)) voiceNotes.push(file);
        }
        return { files, voiceNotes, recovered };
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
    bindComposerPaste(input, {
        pasteImages: (files) => { void pasteImages(getThread(), files); },
        attachText: (file) => {
            const thread = getThread();
            if (canAttach(thread)) addFiles(thread, [file], [], { pastedText: true });
        },
    });
    chips.addEventListener('click', (event) => {
        const paste = event.target.closest('[data-chat-paste-file]');
        if (paste) void pasteDraftFile(paste);
        const transcribe = event.target.closest('[data-chat-transcribe-file]');
        if (transcribe) void transcribeRecording(getThread(), transcribe.dataset.chatTranscribeFile);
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
    panelMore.addEventListener('click', () => { void loadDirectory(viewedThread, { append: true }); });
    panelRetry.addEventListener('click', () => { void loadDirectory(viewedThread); });

    return { addFiles, addSharedContent, clearDraft, moveDraft, persistDraftAttempt, persistDraftText, primeCapabilities, recorder, recoverFiles,
        refreshDirectory, renderDraft, renderFile, renderMessageFiles, resetUploads, restoreDraft, showDirectory, stage, syncDraftControls,
        transcribing, busy: (thread) => recorder.active(thread) || transcribing(thread) || Boolean(thread.committingDraftFile) };
}
