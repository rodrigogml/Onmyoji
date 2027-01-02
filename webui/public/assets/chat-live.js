import { renderMessageText, messageDaySeparator, bindCodeActions, copyMessageText } from './chat-format.js';
import { renderResponseBlocks } from './chat-response-blocks.js';
import { bindChatComposer } from './chat-composer.js';
import { messageTextLimit } from './chat-shared-content.js';
import { bindChatShortcuts } from './keyboard-shortcuts.js';
import { bindChatGoals } from './chat-goals.js';
import { bindTurnControls } from './chat-turn-controls.js';
import { bindExecutionTimers, executionClock } from './chat-execution-time.js';
import { bindLearning } from './chat-learning.js';
import { bindPlanningQuestions } from './chat-planning.js';
import { bindChatSkills } from './chat-skills.js';
import { afterSpecialistSend, bindChatSpecialists, sameSpecialist, specialistFields, specialistName, updateSpecialistPrompt } from './chat-specialists.js';
import { participants, renderInteraction } from './chat-specialist-interactions.js';
import { bindChatProjects } from './chat-projects.js';
import { bindChatBrowser } from './browser-viewer.js';
import { bindThreadSwipe } from './chat-swipe.js';
import { bindChatNavigation } from './chat-navigation.js';
import { bindChatAttachments, sameAttachments } from './chat-attachments.js';
import { bindReplyAudio, narratedAttachment } from './chat-reply-audio.js';
import { bindChatRadio } from './chat-radio.js';
import { nativeAvailable, nativeCall, nativeReady, nativeState, onNativeEvent } from './native-bridge.js';
import { bindChatSharePicker } from './chat-share-picker.js';
import { createCommentPanel, mergeCommentWindow, prependCommentPage, visibleActivityKinds } from './chat-activity.js';
import { bindChatTelemetry, sameTelemetry } from './chat-telemetry.js';
import { bindConversationExport, readConversationForExport, turnFailure } from './chat-export.js';
import { notifyChat, showChatFeedback } from './chat-notifications.js';
import { bindCatalogueMode, bindConversationLifecycle, bindConversationMenu, bindConversationPreferences, bindModelPreferences, bindThreadContextMenu } from './chat-menu.js';

export function initializeChat(chat) {
    if (!chat) return;

    bindCodeActions(chat);
    const codeTemplate = chat.querySelector('[data-chat-code-template]');
    const catalogue = chat.querySelector('[data-chat-live-catalogue]');
    const recentTitle = chat.querySelector('[data-chat-live-recent-title]');
    const lists = {
        pinned: chat.querySelector('[data-chat-live-list="pinned"]'),
        recent: chat.querySelector('[data-chat-live-list="recent"]'),
    };
    const listEmpty = chat.querySelector('[data-chat-live-list-empty]');
    const more = chat.querySelector('[data-chat-live-more]');
    const search = chat.querySelector('[data-chat-search]');
    const searchOpen = chat.querySelector('[data-chat-search-open]');
    const create = chat.querySelector('[data-chat-new]');
    const createLabel = create.querySelector('[data-chat-new-label]');
    const title = chat.querySelector('[data-chat-title]');
    const timeline = chat.querySelector('[data-chat-timeline]');
    const history = chat.querySelector('[data-chat-live-history]');
    const status = chat.querySelector('[data-chat-status]');
    const historyActions = chat.querySelector('[data-chat-live-history-actions]');
    const older = chat.querySelector('[data-chat-live-older]');
    const nextActions = chat.querySelector('[data-chat-live-next-actions]');
    const newer = chat.querySelector('[data-chat-live-newer]');
    const latest = chat.querySelector('[data-chat-live-latest]');
    const form = chat.querySelector('[data-chat-composer]');
    const { input, refresh: refreshComposer } = bindChatComposer(form.querySelector('[data-chat-input]'), codeTemplate);
    const send = form.querySelector('[data-chat-send]');
    const call = form.querySelector('[data-chat-call]');
    const cancelUpload = chat.querySelector('[data-chat-cancel-upload]');
    const fileClose = chat.querySelector('[data-chat-close-files]');
    const filesTitle = chat.querySelector('[data-chat-files-title]');
    const regions = new Map([...chat.querySelectorAll('[data-chat-region]')].map((region) => [region.dataset.chatRegion, region]));
    const listFeedback = chat.querySelector('[data-chat-list-feedback]');
    const historyFeedback = chat.querySelector('[data-chat-history-feedback]');
    const composerFeedback = chat.querySelector('[data-chat-composer-feedback]');
    const composerStatus = chat.querySelector('[data-chat-composer-status]');
    const composerStatusLabel = composerStatus.querySelector('[data-chat-composer-status-label]');
    const showElapsed = bindExecutionTimers(chat);
    const queue = chat.querySelector('[data-chat-queued]');
    const queuePreview = queue.querySelector('[data-chat-queued-preview]');
    const queueMenu = queue.querySelector('[data-chat-queued-menu]');
    const queuePopover = chat.querySelector('[data-chat-queue-popover]');
    const redirectQueued = queuePopover.querySelector('[data-chat-queue-action="steer"]');
    const planningToggle = chat.querySelector('[data-chat-planning-toggle]');
    const listRetry = chat.querySelector('[data-chat-live-retry="list"]');
    const historyRetry = chat.querySelector('[data-chat-live-retry="history"]');
    const conversationMenu = chat.querySelector('[data-chat-conversation-menu]');
    const modelShortcut = chat.querySelector('[data-chat-model-open]');
    const archiveAction = chat.querySelector('[data-chat-archive]');
    const restoreAction = chat.querySelector('[data-chat-restore]');
    const restoreArchived = chat.querySelector('[data-chat-restore-archived]');
    const replyModes = chat.querySelector('[data-chat-reply-modes]');
    const radioIndicator = chat.querySelector('[data-chat-radio-indicator]');
    const renameDialog = chat.querySelector('[data-chat-rename-dialog]');
    const renameForm = chat.querySelector('[data-chat-rename-form]');
    const renameInput = chat.querySelector('[data-chat-rename-input]');
    const renameSave = chat.querySelector('[data-chat-rename-save]');
    const renameCancel = chat.querySelector('[data-chat-rename-cancel]');
    const media = matchMedia('(max-width: 820px)');
    const navigatePanel = bindChatNavigation(chat, media, showPanel);
    const clock = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' });
    const states = {
        accepted: 'Na fila', queued: 'Na fila', pending: 'Na fila',
        running: 'Executando…', active: 'Executando…',
        waiting_for_user: 'Interação', stopping: 'Interrompendo…', verifying_stop: 'Verificando interrupção…',
        failed: 'Falhou', interrupted: 'Interrompida', cancelled: 'Cancelada',
        uncertain: 'Resultado incerto',
    };
    const liveStates = new Set(['accepted', 'queued', 'pending', 'running', 'active', 'uncertain']);
    const queuedStates = new Set(['accepted', 'queued', 'pending']);
    const conversations = new Map();
    const cataloguePageSize = 30;
    const historyPageSize = 20;
    const historyWindowLimit = 60;
    const historyEdge = 120;
    let catalogueIds = new Set();
    let catalogueCursor = null;
    let catalogueQuery = '';
    let catalogueRequest = 0;
    let catalogueFailures = 0;
    let catalogueReconnectAt = Infinity;
    let cataloguePollAfter = 0;
    let archivedCatalogue = readStorage('onmyoji.chat.catalogue') === 'archived';
    let searchTimer;
    let renameTarget;
    let active;
    const radio = bindChatRadio(chat, () => active,
        (thread, id) => request(`${endpoint(thread)}/${encodeURIComponent(id)}`));
    const browser = bindChatBrowser(chat, request);
    let planningAvailable = false;
    const drafts = new Map();
    let newDraft = draftFor('');
    let openFromProject = new URL(location.href).searchParams.get('new') === '1';
    const projects = bindChatProjects(chat, { request, changeFilter: changeProjectFilter, selectDraft, openDraft, placeChildren });
    const composerThread = () => active ?? newDraft;
    const closedSelection = 'closed';
    const selections = new Map();
    let catalogueLoading = null;
    let connected = false;
    let loadedList = false;
    let catalogueFailure = '';
    let selectionFailure = '';
    let desktopFilesOpen = false;
    let filesFromList;
    let telemetrySelection;
    let lastTimelineScroll = 0;
    let anchorTimer;
    let shownQueue;
    const emptyHistory = history.querySelector('.chat-empty');
    const syncPlanningQuestions = bindPlanningQuestions(chat.querySelector('[data-chat-planning-questions]'), {
        async answer(thread, id, answers) {
            const { answered } = await request(`${conversationEndpoint(thread.id)}/planning-questions/${encodeURIComponent(id)}/answer`, { answers });
            if (answered !== true) throw new RequestError(0);
        },
        refresh(thread) {
            if (thread === active) void refreshHistory(thread, { retrying: true });
        },
        restoreFocus: () => input.focus({ preventScroll: true }),
    });

    class RequestError extends Error {
        constructor(status, code = '', conversation = null, detail = '') {
            super(code || 'request_failed');
            this.status = status;
            this.code = code;
            this.conversation = conversation;
            this.detail = detail;
        }
    }

    async function requestOnce(path, body, method, { binaryResponse = false, signal, timeoutMs = 6000, priority, keepalive } = {}) {
        const binaryRequest = body instanceof Blob;
        const controller = signal ? null : new AbortController();
        const timeout = controller && setTimeout(() => controller.abort(), binaryResponse ? 300000 : timeoutMs);
        const headers = { Accept: binaryResponse ? 'application/octet-stream' : 'application/json' };
        const options = { method, credentials: 'same-origin', cache: 'no-store', signal: signal ?? controller.signal, headers };
        if (priority) options.priority = priority;
        if (keepalive) options.keepalive = true;
        if (method !== 'GET') headers['X-CSRF-Token'] = chat.dataset.chatCsrf;
        if (body !== undefined) {
            options.body = binaryRequest ? body : JSON.stringify(body);
            headers['Content-Type'] = binaryRequest ? 'application/octet-stream' : 'application/json';
        }
        try {
            const response = await fetch(path, options);
            if (response.ok && binaryResponse) return await response.blob();
            const payload = await response.json().catch(() => null);
            if (!response.ok || !payload) throw new RequestError(response.status, payload?.error?.code, payload?.conversation, payload?.error?.message);
            return payload;
        } catch (error) {
            if (error instanceof RequestError) throw error;
            throw new RequestError(0, signal?.aborted ? 'upload_cancelled' : '');
        } finally {
            clearTimeout(timeout);
        }
    }

    async function request(path, body, method = body === undefined ? 'GET' : 'POST', options) {
        const resource = path.split('?', 1)[0];
        const read = method === 'GET' && !options?.signal && !options?.binaryResponse
            && (resource === '/api/conversations' || (/^\/api\/conversations\/[a-zA-Z0-9_-]{16,64}\/messages$/.test(resource)
                && !/[?&](?:export|goal)=/.test(path)));
        if (!read) {
            const validatesModel = (method === 'POST' && (resource === '/api/conversations'
                || /^\/api\/conversations\/[a-zA-Z0-9_-]{16,64}\/messages$/.test(resource)))
                || (method === 'PATCH' && /^\/api\/conversations\/[a-zA-Z0-9_-]{16,64}$/.test(resource));
            return requestOnce(path, body, method, validatesModel ? { timeoutMs: 75000, ...options } : options);
        }
        const readOptions = { timeoutMs: 9500, ...options };
        const started = performance.now();
        try {
            return await requestOnce(path, body, method, readOptions);
        } catch (error) {
            // As atualizações periódicas já retomam leituras que ficaram presas até o limite.
            if (![0, 502, 503, 504, 520, 521, 522, 523, 524].includes(error.status) || performance.now() - started >= 2500) throw error;
            await new Promise(resolve => setTimeout(resolve, 240 + Math.random() * 160));
            return requestOnce(path, body, method, readOptions);
        }
    }

    function gatewayUnavailable(error) {
        return error.status === 503 && (!error.code || error.code === 'service_unavailable');
    }

    function connectionMessage(error) {
        if (error.detail && /^(?:invalid_project|project_)/.test(error.code)) return error.detail;
        if (error.status === 401) return 'Sessão expirada. Entre novamente no painel.';
        if (error.status === 403) return 'Acesso recusado. Reabra a página para renovar a sessão.';
        if (error.code === 'gateway_timeout') return 'O Gateway demorou para responder. Tente novamente.';
        if (error.code === 'database_busy') return 'As conversas estão sendo atualizadas. Tente novamente em instantes.';
        if (error.code === 'panel_timeout' || error.code === 'panel_busy') return 'O painel está demorando para responder. Tente novamente.';
        if (gatewayUnavailable(error)) return 'Gateway de Conversas indisponível. Confira o estado em Daemon → Serviços internos.';
        return 'Não foi possível concluir a operação. Tente novamente.';
    }

    function renderSendFeedback(thread) {
        if (thread !== composerThread()) return;
        const visible = chat.isConnected && (!media.matches || chat.dataset.chatPanel === 'messages');
        const notice = thread.sendFeedback;
        showChatFeedback(composerFeedback, notice?.inline ? notice.text : '', notice?.kind);
        notifyChat(input, notice && !notice.inline && visible ? notice : null, {
            key: 'chat-send-result', retry: notice?.retry, retryLabel: 'Tentar novamente', passive: true,
        });
    }

    function setSendFeedback(thread, text = '', source = 'send', kind = 'info', retry = null) {
        if (!thread) return;
        const inline = kind === 'pending';
        thread.sendFeedback = text ? { text, source, kind, inline, retry } : null;
        renderSendFeedback(thread);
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

    function legacyDraftKey(id, project = '') {
        return id ? `onmyoji.chat.draft.${id}` : `onmyoji.chat.draft.new.${chat.dataset.chatLegacyDraftScope}${project ? `.${project}` : ''}`;
    }

    function planningKey(thread) {
        const scope = chat.dataset.chatDraftScope;
        return `onmyoji.chat.planning.${scope}.${thread.id ?? `new.${thread.record.project_id ?? ''}`}`;
    }

    function planningSelected(thread) {
        return thread.planning ?? readStorage(planningKey(thread)) === 'true';
    }

    function selectPlanning(thread, planning) {
        thread.planning = planning;
        writeStorage(planningKey(thread), planning ? 'true' : null);
    }

    function learningKey(project) {
        return `onmyoji.chat.learning-preference.${chat.dataset.chatDraftScope}.new.${project || ''}`;
    }

    function selectLearning(thread, mode) {
        thread.shortcutLearningMode = undefined;
        thread.learningMode = mode;
        writeStorage(learningKey(thread.record.project_id), mode || null);
    }

    function draftFor(project) {
        if (!drafts.has(project)) {
            const key = learningKey(project);
            const legacyKey = `onmyoji.chat.learning.${chat.dataset.chatDraftScope}.new.${project}`;
            const legacyMode = readStorage(legacyKey);
            // A chave antiga também guardava o modo desligado aplicado pelo atalho.
            const learningMode = readStorage(key) ?? (legacyMode === 'off' ? '' : legacyMode || '');
            if (legacyMode !== null) {
                writeStorage(key, learningMode || null);
                writeStorage(legacyKey, null);
            }
            drafts.set(project, { draft: readStorage(legacyDraftKey(undefined, project)) ?? '', attachmentDraft: [],
                learningMode, record: { project_id: project || null } });
        }
        return drafts.get(project);
    }

    function setDraft(thread, text) {
        updateSpecialistPrompt(thread, text);
        thread.draft = text;
        void attachments.persistDraftText(thread).then((result) => {
            if (result === null && !thread.deleted && thread.draft === text) {
                writeStorage(legacyDraftKey(thread.id, thread.record.project_id), text || null);
            }
        });
    }

    function forgetDraftText(thread) {
        thread.draft = '';
        writeStorage(legacyDraftKey(thread.id, thread.record.project_id), null);
    }

    function conversationEndpoint(id) {
        return `/api/conversations/${encodeURIComponent(id)}`;
    }

    function selectionKey(archived = archivedCatalogue) {
        return archived ? 'onmyoji.chat.archived' : 'onmyoji.chat.active';
    }

    function readSelection(archived = archivedCatalogue) {
        return selections.has(archived) ? selections.get(archived) : readStorage(selectionKey(archived));
    }

    function saveSelection(value, archived = archivedCatalogue) {
        selections.set(archived, value);
        writeStorage(selectionKey(archived), value);
    }

    function endpoint(thread) {
        return `${conversationEndpoint(thread.id)}/messages`;
    }

    function clone(selector) {
        return chat.querySelector(selector).content.firstElementChild.cloneNode(true);
    }

    const telemetry = bindChatTelemetry(chat, {
        clone, endpoint, request, closePanel: fileClose,
        refreshContext: (thread) => { if (thread) void refreshHistory(thread, { retrying: true }); },
        openChanges: (thread, messageId, trigger) => setFilesOpen(true, thread, null, { view: 'changes', messageId, trigger }),
    });
    let extensionOptions;
    let extensionsKey;
    const extensionsLoading = new Map();
    let extensionsExpiry = 0;
    const specialists = bindChatSpecialists(chat, {
        input, request, projects, activeThread:composerThread, changeFilter:changeProjectFilter,
        refreshMention: () => skills.refreshMention(),
        preserveSkills: (thread, text) => skills.preserve(thread, text),
        changed(thread) {
            forgetAttempt(thread);
            if (!thread.id) saveSelection(closedSelection);
        },
        profilesChanged() {
            if (!active) return;
            for (const entry of active.messageNodes.values()) {
                if (entry.item?.interaction) updateInteractionAvatars(entry.node, entry.item.interaction);
                if (!entry.item?.specialist) continue;
                specialists.author(entry, entry.item);
                if (entry.comments) specialists.activity(entry.comments.node, entry.item.specialist);
            }
        },
    });
    function updateInteractionAvatars(node, interaction) {
        const [sender, recipient] = participants(interaction);
        specialists.avatar(node, sender);
        specialists.avatar(node.querySelector('.specialist-message-recipient'), recipient);
    }
    const skills = bindChatSkills(chat, {
        input, activeThread: composerThread, specialists, projects, selectDraft,
        async loadCatalogue() {
            const project = composerThread().record.project_id || '';
            const key = `${project}:${projects.revision(project)}`;
            if (key === extensionsKey && Date.now() < extensionsExpiry) return extensionOptions;
            if (!extensionsLoading.has(key)) {
                const loading = (async () => {
                    const deadline = Date.now() + 20000;
                    while (true) {
                        const params = new URLSearchParams({ extensions: '1' });
                        if (project) params.set('project', project);
                        const options = await request(`/api/conversations/options?${params}`, undefined, 'GET', { timeoutMs: 12000 });
                        if (options.skills?.loading !== true) {
                            extensionOptions = options;
                            extensionsKey = key;
                            extensionsExpiry = Date.now() + (options.skills?.available ? 30000 : 3000);
                            return options;
                        }
                        if (Date.now() >= deadline) throw new Error('skills_loading_timeout');
                        await new Promise((resolve) => setTimeout(resolve, 450));
                    }
                })().finally(() => extensionsLoading.delete(key));
                extensionsLoading.set(key, loading);
            }
            return extensionsLoading.get(key);
        },
    });
    const goals = bindChatGoals(chat, {
        input, request, endpoint,
        async startConversation(draft, adopt, submit) {
            if (attachments.busy(draft)) throw new RequestError(409, 'recording_in_progress');
            draft.sending = true;
            saveSelection(closedSelection);
            syncControls();
            let thread;
            try {
                thread = await createConversation(draft, { navigate: false, adopt });
                return await submit(thread);
            } finally {
                draft.sending = false;
                if (thread) thread.sending = false;
                syncControls();
                if (thread && thread === active) void refreshHistory(thread);
            }
        },
        consumeCommand(thread, command) {
            if (thread.draft !== command) return;
            setDraft(thread, '');
            skills.reset(thread);
            forgetAttempt(thread);
            if (thread === composerThread() && input.value === command) {
                input.value = '';
                refreshComposer();
            }
        },
    });

    function setTime(element, value) {
        const when = new Date(Number(value) * 1000);
        if (!value || !Number.isFinite(when.getTime())) return;
        element.dateTime = when.toISOString();
        element.textContent = clock.format(when);
    }

    function register(record, planningQuestionPending) {
        let thread = conversations.get(record.id);
        if (!thread) {
            const row = clone('[data-chat-thread-template]');
            const control = row.querySelector('[data-chat-thread]');
            control.dataset.chatThread = record.id;
            const pin = row.querySelector('[data-chat-live-pin]');
            pin.dataset.chatLivePin = record.id;
            const menuToggle = row.querySelector('[data-chat-thread-menu-toggle]');
            thread = {
                id: record.id, row, control, pin, menuToggle, draft: readStorage(legacyDraftKey(record.id)) ?? '',
                attachmentDraft: [], attempt: null, messages: new Map(), messageNodes: new Map(), nextCursor: 0,
            };
            const mode = readStorage(`onmyoji.chat.voice.${thread.id}`);
            thread.replyMode = ['audio', 'radio'].includes(mode) ? mode : 'text';
            conversations.set(thread.id, thread);
        }
        if (record.read_state && (!thread.readState || record.read_state.revision > thread.readState.revision)) {
            thread.readState = record.read_state;
        }
        if (thread.record?.revision > record.revision
            || (thread.record?.revision === record.revision && thread.record.updated_at > record.updated_at)) {
            renderThreadPreview(thread);
            return thread;
        }
        const activityChanged = ['show_activity', 'reasoning_summary', 'show_execution']
            .some((key) => thread.record?.[key] !== record[key]);
        const archiveChanged = thread.record?.archived !== record.archived;
        const lifecycleChanged = archiveChanged || thread.record?.sync_pending !== record.sync_pending;
        const questionChanged = thread.record?.question_pending !== record.question_pending
            || (typeof planningQuestionPending === 'boolean' && Boolean(thread.planningQuestionPending) !== planningQuestionPending);
        if (typeof planningQuestionPending === 'boolean') thread.planningQuestionPending = planningQuestionPending;
        thread.executionClock = record.archived ? null : executionClock(record, thread.executionClock);
        thread.record = record;
        if (activityChanged) {
            const activityEnabled = visibleActivityKinds(record).length > 0;
            thread.reloadVisible = activityEnabled && thread.messages.size > 0;
            if (!activityEnabled) {
                for (const message of thread.messages.values()) {
                    delete message.activity;
                    delete message.activity_before;
                }
            }
        }
        thread.title = record.title || 'Nova conversa';
        thread.menuToggle.setAttribute('aria-label', `Opções de ${thread.title}`);
        if (thread === active && title.textContent !== thread.title) title.textContent = thread.title;
        const rowTitle = thread.row.querySelector('[data-chat-thread-title]');
        if (rowTitle.textContent !== thread.title) rowTitle.textContent = thread.title;
        renderThreadPreview(thread);
        const pinLabel = `${record.pinned ? 'Desafixar' : 'Fixar'} conversa: ${thread.title}`;
        thread.pin.title = pinLabel;
        thread.pin.hidden = record.archived === true;
        thread.pin.setAttribute('aria-label', `Fixar conversa: ${thread.title}`);
        thread.pin.setAttribute('aria-pressed', String(record.pinned === true));
        importReadSequence(thread);
        if (thread === active && (activityChanged || lifecycleChanged || questionChanged)) {
            if (lifecycleChanged && thread.sendFeedback?.source === 'lifecycle') setSendFeedback(thread);
            syncControls();
            if (activityChanged || archiveChanged) renderHistory(thread, 'preserve');
            if (archiveChanged) renderCatalogue();
        }
        return thread;
    }

    function isUnread(thread) {
        const sequence = thread.readState?.last_read_sequence;
        return sequence === null || thread.record.last_reply_sequence > (sequence ?? 0);
    }

    function renderThreadPreview(thread) {
        const preview = thread.row.querySelector('[data-chat-thread-preview]');
        const snippet = preview.querySelector('[data-chat-thread-snippet]');
        // Uma mensagem na fila pode ser mais recente que o turno que está executando.
        const latest = thread.executionClock ? 'running' : thread.record.last_message_state;
        const planningPending = !thread.record.archived && thread.planningQuestionPending;
        const questionPending = planningPending || thread.record.question_pending;
        const state = planningPending || (questionPending && !['running', 'active', 'uncertain'].includes(latest))
            ? 'waiting_for_user' : Object.hasOwn(states, latest) ? latest : '';
        const text = thread.record.preview ?? '';
        const eventLabel = thread.record.event_type === 'email.received' ? 'E-mail' : thread.record.notification ? 'Evento' : '';
        const excerpt = eventLabel ? [eventLabel, text].filter(Boolean).join(' · ') : text;
        if (snippet.textContent !== excerpt) snippet.textContent = excerpt;
        const manuallyUnread = thread.readState?.last_read_sequence === null;
        const unread = (!state || manuallyUnread) && isUnread(thread);
        const indicatorLabel = questionPending ? 'Pergunta pendente' : unread ? (manuallyUnread ? 'Conversa não lida' : 'Resposta não lida') : '';
        if (thread.previewState === state && thread.previewIndicatorLabel === indicatorLabel) {
            if (thread.previewBadge) showElapsed(thread.previewBadge, thread.executionClock);
            return;
        }
        thread.previewState = state;
        thread.previewIndicatorLabel = indicatorLabel;
        thread.previewBadge = null;
        preview.replaceChildren(snippet);
        if (state) {
            const badge = document.createElement('span');
            badge.className = 'chat-live-message-state';
            badge.dataset.state = state;
            const label = document.createElement('span');
            label.textContent = states[state];
            label.toggleAttribute('data-chat-context-active', state === 'running' || state === 'active');
            badge.append(label);
            thread.previewBadge = badge;
            showElapsed(badge, thread.executionClock);
            preview.prepend(badge);
        }
        thread.control.querySelector('.chat-thread-indicator')?.remove();
        if (indicatorLabel) {
            const indicator = document.createElement('span');
            indicator.className = 'chat-thread-indicator ' + (questionPending ? 'chat-thread-question' : 'chat-thread-unread');
            if (questionPending) indicator.textContent = '?';
            indicator.setAttribute('role', 'img');
            indicator.setAttribute('aria-label', indicatorLabel);
            preview.before(indicator);
        }
    }

    async function saveReadState(thread, fields) {
        const { read_state: state } = await request(conversationEndpoint(thread.id), { read_state: fields }, 'PATCH');
        if (!thread.deleted && (!thread.readState || state.revision > thread.readState.revision)) {
            thread.readState = state;
            renderThreadPreview(thread);
        }
    }

    async function recordReadSequence(thread, sequence, legacyKey) {
        if (thread.reading || thread.mutating || !thread.readState) return;
        thread.reading = true;
        try {
            await saveReadState(thread, { sequence, revision: thread.readState.revision });
            if (legacyKey) localStorage.removeItem(legacyKey);
        } catch { /* O histórico e o catálogo tentam gravar novamente ao atualizar. */ }
        finally { thread.reading = false; }
    }

    function importReadSequence(thread) {
        if (thread.readState?.revision !== 0 || !thread.record.last_reply_sequence) return;
        const key = `onmyoji.chat.read.${thread.id}`;
        try {
            const sequence = Number(localStorage.getItem(key));
            if (Number.isSafeInteger(sequence) && sequence > 0 && sequence <= thread.record.last_reply_sequence) {
                void recordReadSequence(thread, sequence, key);
            }
        } catch { /* O cursor já gravado no Gateway continua disponível. */ }
    }

    function markVisibleReplyRead() {
        if (!active?.loaded || active.reading || active.mutating || document.hidden || !chat.isConnected
            || !chat.getClientRects().length || regions.get('messages').inert || active.hasNewer || !isUnread(active)) return;
        const sequence = active.record.last_reply_sequence;
        if (sequence === 0) {
            void recordReadSequence(active, sequence);
            return;
        }
        const node = history.querySelector(`[data-chat-sequence="${sequence}"]`);
        if (!node) return;
        const viewport = timeline.getBoundingClientRect();
        const bounds = node.getBoundingClientRect();
        if (bounds.top >= viewport.bottom || bounds.bottom <= viewport.top) return;
        void recordReadSequence(active, sequence);
    }

    function placeChildren(parent, ordered) {
        let cursor = parent.firstChild;
        for (const child of ordered) {
            if (child === cursor) cursor = cursor.nextSibling;
            else parent.insertBefore(child, cursor);
        }
        while (cursor) {
            const following = cursor.nextSibling;
            cursor.remove();
            cursor = following;
        }
    }

    function renderCatalogue() {
        const focus = catalogue.contains(document.activeElement) ? document.activeElement : null;
        const top = catalogue.scrollTop;
        const ordered = [...catalogueIds].map((id) => conversations.get(id))
            .filter((thread) => thread && Boolean(thread.record.archived) === archivedCatalogue).sort((left, right) =>
            right.record.updated_at - left.record.updated_at || (left.id < right.id ? 1 : -1));
        const pinned = archivedCatalogue ? [] : ordered.filter((thread) => thread.record.pinned);
        const recent = archivedCatalogue ? ordered : ordered.filter((thread) => !thread.record.pinned);
        recentTitle.hidden = archivedCatalogue;
        const grouped = projects.render(ordered, { archived: archivedCatalogue, searching: Boolean(catalogueQuery || specialists.filtering) });
        for (const [kind, items] of Object.entries({ pinned, recent })) {
            if (!grouped) placeChildren(lists[kind], items.map((thread) => thread.row));
            lists[kind].parentElement.hidden = grouped || items.length === 0;
        }
        if (loadedList) {
            listEmpty.hidden = ordered.length > 0;
            const text = catalogueQuery || specialists.filtering ? 'Nenhuma conversa encontrada.'
                : projects.eventTypeFilter ? 'Nenhum chat de evento nesta lista.'
                    : archivedCatalogue ? 'Nenhuma conversa arquivada.' : 'Nenhuma conversa ainda.';
            if (listEmpty.textContent !== text) listEmpty.textContent = text;
        }
        more.hidden = !catalogueCursor;
        if (focus?.isConnected && document.activeElement !== focus) focus.focus({ preventScroll: true });
        if (catalogue.scrollTop !== top) catalogue.scrollTop = top;
        syncThreadContextMenu();
    }

    const turnControls = bindTurnControls(chat, {
        active: () => active, request, conversationEndpoint, sync: syncControls, refresh: refreshHistory, feedback: setSendFeedback, goals,
    });

    function syncControls() {
        refreshComposer();
        browser.sync(active);
        const draft = composerThread();
        const isArchived = active?.record.archived === true;
        projects.sync(draft, Boolean(active), Boolean(draft.sending || attachments.busy(draft)));
        chat.toggleAttribute('data-chat-has-conversation', Boolean(active));
        form.hidden = isArchived;
        restoreArchived.hidden = !isArchived;
        restoreArchived.disabled = Boolean(active?.mutating);
        create.hidden = archivedCatalogue;
        create.disabled = Boolean(newDraft.sending);
        const destination = draftFor(projects.defaultProject());
        const hasDraft = Boolean(destination.draft.trim() || destination.attachmentDraft.length || destination.specialistDraft?.target);
        const draftLabel = hasDraft ? 'Retomar rascunho' : 'Nova conversa';
        if (createLabel.textContent !== draftLabel) createLabel.textContent = draftLabel;
        sharing.sync();
        const loadingList = catalogueLoading === 'foreground';
        more.disabled = loadingList;
        showChatFeedback(listFeedback, catalogueFailure, 'error');
        listRetry.hidden = !catalogueFailure;
        listRetry.disabled = loadingList;
        conversationMenu.disabled = active ? Boolean(active.mutating || active.sending || active.recoveringDraft) : !learning.available(draft);
        learning.sync(draft);
        modelShortcut.disabled = active ? conversationMenu.disabled || isArchived : Boolean(draft.sending);
        archiveAction.hidden = isArchived;
        restoreAction.hidden = !isArchived;
        replyModes.hidden = !active?.voiceAvailable || isArchived;
        for (const button of replyModes.querySelectorAll('[data-chat-reply-mode]')) {
            button.hidden = replyModes.hidden;
            button.setAttribute('aria-checked', String(button.dataset.chatReplyMode === active?.replyMode));
        }
        radioIndicator.hidden = replyModes.hidden || active?.replyMode !== 'radio';
        syncHistoryControls();
        input.disabled = isArchived;
        input.readOnly = Boolean(draft.sending || draft.finishingRecording || draft.recoveringDraft || draft.attachmentDraftRestore
            || draft.queueAction || draft.committingDraftFile);
        specialists.sync(draft);
        const planning = planningSelected(draft);
        planningToggle.setAttribute('aria-pressed', String(planning));
        planningToggle.setAttribute('aria-disabled', String(isArchived || input.readOnly || (!planningAvailable && !planning)));
        planningToggle.title = planning ? 'Desativar planejamento'
            : planningAvailable ? 'Ativar planejamento' : 'Modo de planejamento indisponível no Codex';
        planningToggle.setAttribute('aria-description', planningToggle.title);
        const openingHistory = draft.id && !draft.loaded && !draft.historyFailure;
        const preparingDraft = draft.attachmentDraftRestore || draft.committingDraftFile || draft.finishingRecording
            || attachments.transcribing(draft);
        send.setAttribute('aria-busy', String(Boolean(draft.sending || openingHistory || preparingDraft)));
        cancelUpload.hidden = !active?.uploadController;
        cancelUpload.disabled = Boolean(active?.uploadController?.signal.aborted);
        attachments.syncDraftControls();
        send.disabled = Boolean(openingHistory || draft.queueAction || preparingDraft);
        if (call) call.disabled = Boolean(input.readOnly || openingHistory || preparingDraft || attachments.busy(draft));
        syncComposerState();
        syncRegions();
        markVisibleReplyRead();
    }

    function isQueuedMessage(message) {
        return message.role === 'user' && queuedStates.has(message.state);
    }

    function syncComposerState() {
        const thread = active?.record.archived ? null : active;
        const keepEnd = !thread?.hasNewer && distanceFromEnd() <= 2;
        const viewportHeight = timeline.clientHeight;
        const controlState = turnControls.render(thread);
        const queued = turnControls.selected(thread);
        if (shownQueue !== queued?.id && queuePopover.matches(':popover-open')) queuePopover.hidePopover();
        shownQueue = queued?.id;
        queue.hidden = !queued;
        queueMenu.hidden = queued?.queue_routing === true;
        queueMenu.disabled = !Number.isFinite(queued?.queue_revision) || Boolean(thread?.queueAction || thread?.sending
            || thread?.recoveringDraft || thread?.attachmentDraftRestore || thread?.mutating || thread?.record.sync_pending);
        if (queued) {
            const [firstLine, ...remaining] = queued.text.split(/\r?\n/);
            const count = queued.attachments?.length ?? 0;
            const recipient = queued.specialist ? 'Para ' + specialistName(queued.specialist, Boolean(thread.record.project_id)) + ' · ' : '';
            const preview = recipient + (firstLine ? firstLine + (remaining.length ? '…' : '')
                : count === 1 ? '1 anexo' : `${count} anexos`);
            if (queuePreview.textContent !== preview) queuePreview.textContent = preview;
            queuePreview.title = preview;
            queue.dataset.state = queued.queue_routing ? 'routing' : 'pending';
            queue.setAttribute('aria-label', queued.queue_routing ? 'Direcionando mensagem' : 'Mensagem na fila');
        }

        const last = thread?.composerStatus;
        const currentRecipient = thread?.turnControl ? thread.turnControl.specialist : last?.specialist;
        const sameRecipient = sameSpecialist(queued?.specialist, currentRecipient);
        const canRedirect = Boolean(queued) && !thread.queuePaused && !thread.turnRequest
            && sameRecipient && Boolean(queued.planning) === Boolean(last?.planning);
        redirectQueued.disabled = !canRedirect;
        redirectQueued.title = canRedirect ? '' : thread?.queuePaused ? 'A fila está pausada.'
            : !sameRecipient ? 'O turno atual tem outro destinatário ou trabalho.' : 'O turno atual está em outro modo.';
        const planningThread = ['stopping', 'uncertain', 'verifying_stop'].includes(controlState) ? null : thread;
        const interaction = planningThread?.planningQuestionPending || (!controlState && !thread?.executionClock && thread?.record.question_pending);
        const state = interaction ? 'waiting_for_user' : controlState || (thread?.executionClock ? 'running'
            : last?.failure_code === 'cancelled' ? 'cancelled' : last?.state);
        const voice = thread?.composerVoiceState;
        const label = state === 'failed' && last?.failure_code === 'input_not_sent' ? 'Não enviada'
            : (queuedStates.has(state) ? '' : states[state]) || (voice === 'pending' ? 'Preparando áudio…'
                : voice === 'unavailable' ? 'Áudio indisponível' : '');
        composerStatus.hidden = !label;
        composerStatus.dataset.state = label ? (states[state] ? state : voice) : '';
        const executing = label === states.running;
        const attributedLabel = executing && currentRecipient ? specialistName(currentRecipient, Boolean(thread.record.project_id)) + ' · ' + label : label;
        composerStatus.toggleAttribute('data-specialist-running', Boolean(executing && currentRecipient));
        if (composerStatusLabel.textContent !== attributedLabel) composerStatusLabel.textContent = attributedLabel;
        composerStatusLabel.toggleAttribute('data-chat-context-active', executing);
        showElapsed(composerStatus, executing || state === 'waiting_for_user' ? thread?.executionClock : null);
        syncPlanningQuestions(planningThread);
        if (keepEnd && timeline.clientHeight !== viewportHeight) timeline.scrollTop = timeline.scrollHeight;
    }

    function syncRegions() {
        const movingOpenDetails = media.matches && desktopFilesOpen && telemetrySelection;
        const mobilePanel = movingOpenDetails ? 'files' : chat.dataset.chatPanel;
        const filesThread = filesFromList?.thread ?? active;
        const desktopVisible = Boolean(filesThread && !media.matches && desktopFilesOpen);
        const visible = Boolean(filesThread && (media.matches ? mobilePanel === 'files' : desktopVisible));
        const overlay = desktopVisible && chat.clientWidth <= 1060;
        chat.toggleAttribute('data-chat-files-open', desktopVisible);
        for (const [name, region] of regions) {
            region.inert = media.matches ? name !== mobilePanel : (name === 'files' && !visible) || (name === 'messages' && overlay);
        }
        browser.setVisible(!regions.get('messages').inert);
        radio.sync();
        goals.sync(composerThread(), !regions.get('messages').inert);
        skills.sync(composerThread());
        const view = telemetrySelection?.view ?? 'files';
        const heading = view === 'changes' ? 'Alterações do turno'
            : filesFromList ? `Arquivos de ${filesFromList.thread.title}` : 'Arquivos';
        if (filesTitle.textContent !== heading) filesTitle.textContent = heading;
        const closeLabel = view === 'changes' ? 'Fechar alterações' : 'Fechar arquivos';
        fileClose.setAttribute('aria-label', closeLabel);
        fileClose.title = closeLabel;
        attachments.showDirectory(visible && view === 'files' ? filesThread : undefined);
        telemetry.renderDetails({ view, visible, active, messageId: telemetrySelection?.messageId, showTabs: Boolean(active && !filesFromList) });
        if (regions.get('messages').inert) {
            projects.close();
            attachments.recorder.leave();
        }
    }

    function showPanel(panel, focus = true) {
        if (navigatePanel(panel)) return;
        closeConversationMenu();
        closeThreadContextMenu();
        if (media.matches && chat.dataset.chatPanel === 'messages' && panel !== 'messages') saveAnchor();
        chat.dataset.chatPanel = panel;
        syncRegions();
        if (media.matches && focus) regions.get(panel).focus({ preventScroll: true });
    }

    function setFilesOpen(open, thread = active, trigger = null, selection = undefined) {
        if (open && !thread) return;
        const listTrigger = filesFromList?.trigger;
        const previousSelection = telemetrySelection;
        filesFromList = open && trigger && !selection ? { thread, trigger } : undefined;
        telemetrySelection = open ? selection : undefined;
        closeConversationMenu();
        if (media.matches) {
            showPanel(open ? 'files' : listTrigger ? 'threads' : 'messages', false);
        } else {
            desktopFilesOpen = open;
            syncRegions();
        }
        if (open) {
            fileClose.focus({ preventScroll: true });
            return;
        }
        let triggerToFocus = previousSelection?.trigger ?? listTrigger;
        if (!triggerToFocus?.getClientRects().length && previousSelection?.messageId) {
            triggerToFocus = [...history.querySelectorAll('[data-chat-turn-changes-for]')].find((button) =>
                button.dataset.chatTurnChangesFor === previousSelection.messageId);
        }
        const fallback = listTrigger ? searchOpen : (conversationMenu.disabled ? regions.get('messages') : conversationMenu);
        (triggerToFocus?.getClientRects().length ? triggerToFocus : fallback).focus({ preventScroll: true });
    }

    function syncThreadSelection() {
        for (const thread of conversations.values()) {
            if (!media.matches && thread === active) thread.control.setAttribute('aria-current', 'true');
            else thread.control.removeAttribute('aria-current');
        }
    }

    function visibleMessage() {
        const limit = timeline.getBoundingClientRect().top;
        return [...history.querySelectorAll('[data-chat-sequence]')].find((node) => node.getBoundingClientRect().bottom > limit);
    }

    function distanceFromEnd() {
        return timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop;
    }

    function syncHistoryControls() {
        historyActions.hidden = active?.previousCursor == null;
        nextActions.hidden = !active?.hasNewer;
        const paging = Boolean(active?.historyRequest && !active.historyRequest.background);
        older.disabled = newer.disabled = latest.disabled = paging;
        latest.hidden = !active?.loaded || (!active.hasNewer && distanceFromEnd() < 80);
        if (history.getAttribute('aria-busy') !== String(paging)) history.setAttribute('aria-busy', String(paging));
        const failure = active ? active.historyFailure : selectionFailure;
        showChatFeedback(historyFeedback, failure, 'error');
        historyRetry.hidden = !failure;
        historyRetry.disabled = paging || (!active && catalogueLoading === 'foreground');
    }

    function anchorKey(thread) {
        return `onmyoji.chat.anchor.${thread.id}`;
    }

    function savedAnchor(thread) {
        try {
            const anchor = JSON.parse(readStorage(anchorKey(thread)));
            if (Number.isSafeInteger(anchor?.sequence) && anchor.sequence > 0
                && anchor.sequence <= 999999999999999 && Number.isFinite(anchor.offset)) return anchor;
        } catch { /* Posições locais inválidas são descartadas. */ }
        return null;
    }

    function saveAnchor() {
        clearTimeout(anchorTimer);
        const thread = active;
        if (!thread?.loaded || !timeline.clientHeight || (media.matches && chat.dataset.chatPanel !== 'messages')) return;
        if (!thread.hasNewer && distanceFromEnd() < 80) {
            writeStorage(anchorKey(thread), null);
            return;
        }
        const anchor = visibleMessage();
        if (!anchor) return;
        const offset = anchor.getBoundingClientRect().top - timeline.getBoundingClientRect().top;
        writeStorage(anchorKey(thread), JSON.stringify({ sequence: Number(anchor.dataset.chatSequence), offset }));
    }

    function restoreAnchor(anchor) {
        if (!anchor) return;
        const node = history.querySelector(`[data-chat-sequence="${anchor.sequence}"]`);
        if (node) timeline.scrollTop += node.getBoundingClientRect().top - timeline.getBoundingClientRect().top - anchor.offset;
        lastTimelineScroll = timeline.scrollTop;
        markVisibleReplyRead();
    }

    function blocksChanged(before, after) {
        return before !== after && JSON.stringify(before ?? null) !== JSON.stringify(after ?? null);
    }

    function filesEndpoint(thread) {
        return conversationEndpoint(thread.id) + '/attachments';
    }

    async function submitBlock(thread, item, block, value, file) {
        if (thread.record.archived || thread.deleted) throw new Error('Restaure a conversa para responder.');
        const attempts = thread.blockAttempts ??= new Map();
        const key = item.id + ':' + block.id;
        const signature = JSON.stringify(value);
        let attempt = attempts.get(key);
        if (!attempt || attempt.file !== file || attempt.signature !== signature) {
            const previous = file && attempt?.file === file ? attempt : null;
            attempt = { id: newMessageId(), signature, file, upload: previous?.upload, attachment: previous?.attachment,
                radio: thread.replyMode === 'radio' && thread.voiceAvailable !== false };
            attempts.set(key, attempt);
        }
        try {
            if (file && !attempt.attachment) {
                attempt.upload ??= newMessageId();
                const query = new URLSearchParams({ name: 'imagem-editada.png', upload_id: attempt.upload });
                const { attachment } = await request(filesEndpoint(thread) + '?' + query, file);
                if (!attachment?.id) throw new RequestError(0);
                attempt.attachment = attachment.id;
            }
            const focusRevision = radio.revision;
            const { message } = await request(endpoint(thread), {
                client_message_id: attempt.id,
                block_reply: { message_id: item.id, block_id: block.id, value },
                ...(attempt.radio ? { reply_mode: 'radio' } : {}),
                ...(attempt.attachment ? { attachment_ids: [attempt.attachment] } : {}),
            });
            if (!validMessage(message)) throw new RequestError(0);
            radio.sent(thread, message, focusRevision);
            const source = thread.messages.get(item.id);
            if (source) {
                mergeMessage(thread, { ...source, blocks: source.blocks.map(current => current.id === block.id
                    ? { ...current, answered: message.id, ...(block.type === 'grid' ? { accepted_changes: value.changes } : {}) }
                    : current) });
            }
            if (!thread.hasNewer) mergeMessage(thread, message);
            attempts.delete(key);
            if (thread === active) {
                renderHistory(thread, 'preserve');
                void refreshHistory(thread);
            }
        } catch (error) {
            if (error.code === 'block_already_answered') throw new Error('Este bloco já foi respondido.');
            if (error.code === 'invalid_block_reply') throw new Error(error.detail || 'Revise os dados informados.');
            throw new Error(connectionMessage(error) || 'Não foi possível enviar. Tente novamente.');
        }
    }

    function renderTurnError(thread, entry, item, failure) {
        if (!failure) {
            entry.error?.remove();
            entry.error = null;
            entry.failure = null;
            return;
        }
        if (!entry.error) {
            entry.error = clone('[data-chat-turn-error-template]');
            const heading = entry.error.querySelector('[data-chat-turn-error-title]');
            heading.id = `chat-turn-error-title-${item.id}`;
            entry.error.setAttribute('aria-labelledby', heading.id);
        }
        if (entry.failure !== failure) {
            const [heading, detail] = failure;
            entry.error.dataset.kind = item.state === 'uncertain' ? 'warning' : 'error';
            entry.error.querySelector('[data-chat-turn-error-title]').textContent = heading;
            entry.error.querySelector('[data-chat-turn-error-detail]').textContent = detail;
            entry.failure = failure;
        }
        const button = entry.error.querySelector('[data-chat-turn-resume]');
        button.hidden = !item.resume_token || thread.record.archived || thread.record.sync_pending;
        button.disabled = Boolean(entry.resuming);
        const status = entry.error.querySelector('[data-chat-turn-resume-status]');
        const feedback = entry.resumeFeedback;
        const text = entry.resuming ? 'Preparando retentativa…'
            : feedback && feedback.token === item.resume_token ? feedback.text : '';
        if (status.textContent !== text) status.textContent = text;
        status.hidden = !text || button.hidden;
        if (entry.turn.lastElementChild !== entry.error) entry.turn.append(entry.error);
    }

    async function resumeTurn(thread, message) {
        const entry = thread.messageNodes.get(message.id);
        if (!entry || !message.resume_token || entry.resuming || thread.record.archived || thread.record.sync_pending) return;
        const token = message.resume_token;
        entry.resuming = true;
        entry.resumeFeedback = null;
        renderHistory(thread, 'preserve');
        try {
            const result = await request(
                endpoint(thread),
                { resume_message_id: message.id, resume_token: token }, 'POST', { timeoutMs: 65000 },
            );
            if (!validMessage(result.message)) throw new RequestError(0);
            if (!thread.deleted) mergeMessage(thread, result.message);
        } catch (error) {
            const feedback = {
                resume_in_progress: 'O Codex ainda indica que o turno está em andamento.',
                resume_history_unavailable: 'O Codex ainda não confirmou o desfecho do turno. Tente novamente em instantes.',
                resume_unavailable: 'A conversa original do Codex está indisponível.',
                resume_superseded: 'A conversa já tem outra execução.',
                conversation_archived: 'Restaure a conversa para retomar.',
                conversation_sync_pending: 'Aguarde a sincronização da conversa com o Codex.',
            };
            const text = feedback[error.code] || ([401, 403].includes(error.status) ? connectionMessage(error)
                : 'Não foi possível confirmar a retentativa. Confira a conversa e tente novamente.');
            entry.resumeFeedback = { token, text };
        } finally {
            entry.resuming = false;
            if (thread === active && !thread.deleted) {
                renderHistory(thread, 'preserve');
                void refreshHistory(thread);
            }
        }
    }

    function renderHistory(thread, position = 'follow') {
        const nearEnd = distanceFromEnd() < 80 && !thread?.hasNewer;
        const scroll = timeline.scrollTop;
        const anchor = visibleMessage();
        const anchorTop = anchor?.getBoundingClientRect().top;
        const rendered = [];
        const items = thread ? [...thread.messages.values()].sort((left, right) => left.sequence - right.sequence) : [];
        const visibleKinds = thread ? visibleActivityKinds(thread.record) : [];
        const finalReplies = new Map(items.filter((item) => item.role === 'assistant' && !item.intermediate && item.state === 'completed' && item.in_reply_to)
            .map((item) => [item.in_reply_to, item.id]));
        let previousTime = null;
        for (const item of items) {
            if (isQueuedMessage(item) || item.queue_removed) continue;
            if (item.role === 'model_change' || item.role === 'specialist_interaction') {
                let entry = thread.messageNodes.get(item.id);
                if (item.role === 'specialist_interaction' && entry?.item !== item) {
                    const node = clone('[data-chat-interaction-template]');
                    node.dataset.chatSequence = item.sequence;
                    node.dataset.chatMessage = item.id;
                    setTime(node.querySelector('[data-chat-message-time]'), item.created_at);
                    renderInteraction(node, item.interaction, chat.dataset.chatAgent, Boolean(thread.record.project_id));
                    updateInteractionAvatars(node, item.interaction);
                    entry = { node, turn: node, item };
                    thread.messageNodes.set(item.id, entry);
                } else if (!entry) {
                    const node = document.createElement('p');
                    node.className = 'chat-model-change';
                    node.dataset.chatSequence = item.sequence;
                    node.dataset.chatMessage = item.id;
                    node.title = 'Alteração das preferências de execução';
                    node.textContent = item.text;
                    entry = { node, turn: node };
                    thread.messageNodes.set(item.id, entry);
                }
                const day = messageDaySeparator(item.created_at, previousTime);
                if (day) rendered.push(day);
                rendered.push(entry.node);
                previousTime = item.created_at;
                continue;
            }
            const role = item.role === 'assistant' ? 'assistant' : 'user';
            let entry = thread.messageNodes.get(item.id);
            if (!entry) {
                const node = clone(`[data-chat-message-template='${role}']`);
                const turn = role === 'user' ? document.createElement('div') : node;
                if (turn !== node) {
                    turn.className = 'chat-turn';
                    turn.append(node);
                }
                turn.dataset.chatSequence = item.sequence;
                turn.dataset.chatMessage = item.id;
                const recover = node.querySelector('[data-chat-message-retry]');
                if (recover) recover.dataset.chatMessageRetry = item.id;
                const fork = node.querySelector('[data-chat-message-action="fork"]');
                const forkStatus = node.querySelector('[data-chat-fork-status]');
                const userActions = node.querySelector('[data-chat-user-message-actions]');
                entry = { node, turn, recover, fork, forkStatus, userActions };
                const read = node.querySelector('[data-chat-message-action="read"]');
                if (read) {
                    entry.read = read;
                    entry.replyAudio = bindReplyAudio(node.querySelector('[data-chat-reply-audio]'), () => { void readReply(read); });
                }
                thread.messageNodes.set(item.id, entry);
            }
            entry.turn.dataset.chatSequence = item.sequence;
            if (entry.previousTime !== previousTime || entry.item?.created_at !== item.created_at) {
                entry.day = messageDaySeparator(item.created_at, previousTime);
                entry.previousTime = previousTime;
            }
            const hasFinalReply = finalReplies.has(item.id);
            const completed = role === 'user' && (item.state === 'completed' || hasFinalReply || entry.completed === true);
            const failure = turnFailure(item);
            if (entry.item !== item || entry.completed !== completed) {
                const narration = narratedAttachment(item);
                if (entry.read) {
                    entry.read.hidden = Boolean(item.intermediate);
                    if (narration) {
                        entry.replyAudio.setSource(narration, replyAudioUrl(thread, narration));
                    } else if (item.voice_state === 'pending' && entry.item?.voice_state !== 'pending') {
                        entry.replyAudio.notice('Preparando áudio…', { loading: true });
                    } else if (item.voice_state === 'unavailable' && entry.item?.voice_state === 'pending') {
                        entry.replyAudio.notice('Não foi possível gerar o áudio.', { retryable: true });
                    }
                }
                setTime(entry.node.querySelector('[data-chat-message-time]'), item.created_at);
                if (!entry.item || blocksChanged(entry.item.blocks, item.blocks)
                    || (item.blocks ? !sameAttachments(entry.item.attachments, item.attachments) : entry.item.text !== item.text)) {
                    const body = entry.node.querySelector('[data-chat-message-text]');
                    const composed = narration && item.blocks ? {
                        ...item, blocks: item.blocks.filter(block => block.attachment_id !== narration.id),
                    } : item;
                    if (composed.blocks) renderResponseBlocks(body, composed, codeTemplate, {
                        renderFile: (file, kind, caption) => attachments.renderFile(thread, file, kind, caption),
                        imageUrl: file => filesEndpoint(thread) + '/' + encodeURIComponent(file.id) + '?view=image',
                        submit: (block, value, file) => submitBlock(thread, item, block, value, file),
                    });
                    else {
                        body.replaceChildren();
                        renderMessageText(body, item.text, codeTemplate);
                    }
                    body.hidden = composed.blocks ? !composed.blocks.length : !item.text;
                }
                if (!item.blocks && !sameAttachments(entry.item?.attachments, item.attachments)) {
                    const files = narration ? item.attachments.filter(file => file.id !== narration.id) : item.attachments;
                    attachments.renderMessageFiles(thread, entry.node.querySelector('[data-chat-message-files]'), files, item.voice_note_ids);
                }
                if (entry.userActions) entry.userActions.hidden = !item.text?.trim();
                const memoryAction = entry.node.querySelector('[data-message-memory]');
                if (memoryAction) memoryAction.hidden = item.state !== 'completed' || item.intermediate || !item.text?.trim();
                const notSent = role === 'user' && item.state === 'failed' && item.failure_code === 'input_not_sent';
                if (failure && liveStates.has(entry.item?.state) && entry.failure !== failure) {
                    status.textContent = failure.join('. ');
                }
                entry.canRecoverDraft = notSent;
                entry.completed = completed;
                entry.item = item;
            }
            syncForkFeedback(thread, entry, item);
            specialists.author(entry, item);
            if (entry.recover) entry.recover.hidden = !entry.canRecoverDraft || thread.record.archived;
            if (role === 'user') telemetry.renderPlan(entry, item, completed);
            const changeMessage = role === 'user' ? (hasFinalReply ? null : item)
                : finalReplies.get(item.in_reply_to) === item.id ? thread.messages.get(item.in_reply_to) : null;
            telemetry.renderSummary(entry, thread, changeMessage);
            if (visibleKinds.length && item.activity?.length) {
                if (!entry.comments) {
                    entry.comments = createCommentPanel(clone('[data-chat-activity-template]'), codeTemplate, placeChildren,
                        (before) => loadEarlierComments(thread, item.id, before), completed);
                    entry.turn.append(entry.comments.node);
                }
                entry.comments.update(item, hasFinalReply, visibleKinds);
                specialists.activity(entry.comments.node, item.specialist);
            } else if (entry.comments) {
                entry.comments.node.remove();
                delete entry.comments;
            }
            if (role === 'user') renderTurnError(thread, entry, item, failure);
            if (entry.day) rendered.push(entry.day);
            rendered.push(entry.turn);
            if (entry.changes) rendered.push(entry.changes);
            previousTime = item.created_at;
        }
        if (!rendered.length) {
            const prompt = thread
                ? (thread.record.archived ? 'Nenhuma mensagem.' : 'Escreva uma mensagem para começar.')
                : (archivedCatalogue ? 'Selecione uma conversa arquivada.' : 'Crie uma conversa para começar.');
            const text = thread
                ? (thread.loaded ? prompt : thread.historyFailure ? 'Histórico indisponível.' : 'Carregando mensagens…')
                : (loadedList ? prompt : 'Carregando conversas…');
            if (emptyHistory.textContent !== text) emptyHistory.textContent = text;
            rendered.push(emptyHistory);
        }
        syncHistoryControls();
        placeChildren(history, rendered);
        if (position === 'end' || (position === 'follow' && nearEnd)) timeline.scrollTop = timeline.scrollHeight;
        else if (anchor?.isConnected) timeline.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
        else timeline.scrollTop = scroll;
        syncHistoryControls();
        lastTimelineScroll = timeline.scrollTop;
        syncRegions();
        radio.rendered(thread, finalReplies);
        markVisibleReplyRead();
    }

    function rememberThread(thread, navigate) {
        closeConversationMenu();
        if (navigate) filesFromList = undefined;
        if (active !== thread) {
            if (telemetrySelection) desktopFilesOpen = false;
            telemetrySelection = undefined;
            status.textContent = '';
            if (active) {
                saveAnchor();
                clearHistoryWindow(active);
            }
            notifyChat(send, null, { key: 'chat-send-blocked' });
            notifyChat(input, null, { key: 'chat-send-result' });
        }
        active = thread;
        selectionFailure = '';
        void attachments.primeCapabilities(thread).catch(() => {});
        saveSelection(thread.id, Boolean(thread.record.archived));
        syncThreadSelection();
        title.textContent = thread.title;
        input.value = thread.draft;
        void attachments.restoreDraft(thread);
        attachments.renderDraft(thread);
        syncControls();
        if (navigate) {
            writeStorage(anchorKey(thread), null);
            showPanel('messages');
        }
        renderSendFeedback(thread);
        renderHistory(thread, thread.loaded ? 'preserve' : 'end');
        void refreshHistory(thread, { latest: navigate });
    }

    function validMessage(message) {
        return message && typeof message.id === 'string' && typeof message.text === 'string'
            && Number.isSafeInteger(message.sequence) && (['user', 'assistant', 'model_change'].includes(message.role)
                || (message.role === 'specialist_interaction' && Boolean(message.interaction?.payload)));
    }

    async function loadEarlierComments(thread, messageId, before) {
        const { message } = await request(`${endpoint(thread)}/${encodeURIComponent(messageId)}?activity_before=${before}`);
        if (thread.deleted || !visibleActivityKinds(thread.record).length) return;
        const merged = prependCommentPage(thread.messages.get(messageId), message, before);
        if (!merged) return;
        thread.messages.set(messageId, merged);
        if (thread === active) renderHistory(thread, 'preserve');
    }

    function mergeMessage(thread, message) {
        if (!validMessage(message)) return false;
        const previous = thread.messages.get(message.id);
        if (previous?.updated_at > message.updated_at) return false;
        if (message.queue_removed || (message.role === 'user' && ['failed', 'uncertain'].includes(message.state))) {
            radio.cancel(message.id);
        }
        observeDirectedQueue(thread, message);
        const queued = !message.queue_removed && isQueuedMessage(message) && (Number.isFinite(message.queue_revision) || message.queue_routing);
        turnControls.observe(thread, message, queued);
        if (message.queue_removed) {
            if (thread.queuedMessage?.id === message.id) thread.queuedMessage = null;
            thread.messageNodes.delete(message.id);
            attachments.refreshDirectory(thread);
            return thread.messages.delete(message.id);
        }
        if (queued) {
            if (!thread.queuedMessage || thread.queuedMessage.id === message.id) thread.queuedMessage = message;
        } else if (thread.queuedMessage?.id === message.id) {
            thread.queuedMessage = null;
        }
        if (message.role === 'user' && !isQueuedMessage(message)
            && (!thread.composerStatus || message.id === thread.composerStatus.id || message.sequence >= thread.composerStatus.sequence)) {
            thread.composerStatus = message;
            if (liveStates.has(message.state)) thread.composerVoiceState = undefined;
        }
        if (message.role === 'assistant' && !message.intermediate && message.sequence >= (thread.composerVoiceSequence ?? 0)) {
            thread.composerVoiceSequence = message.sequence;
            thread.composerVoiceState = message.voice_state;
        }
        const attachmentsChanged = !sameAttachments(previous?.attachments, message.attachments);
        const commentsChanged = mergeCommentWindow(message, previous, visibleActivityKinds(thread.record).length > 0);
        if (previous?.sequence === message.sequence && previous?.created_at === message.created_at
            && previous?.state === message.state && previous?.text === message.text
            && previous?.planning === message.planning
            && sameSpecialist(previous?.specialist, message.specialist)
            && previous?.specialist?.revision === message.specialist?.revision
            && previous?.specialist_context_changed === message.specialist_context_changed
            && previous?.specialist_error === message.specialist_error
            && previous?.failure_code === message.failure_code && previous?.voice_state === message.voice_state
            && previous?.queue_revision === message.queue_revision && previous?.queue_routing === message.queue_routing
            && previous?.intermediate === message.intermediate && previous?.media_final_id === message.media_final_id
            && !blocksChanged(previous?.blocks, message.blocks)
            && !blocksChanged(previous?.interaction, message.interaction)
            && !attachmentsChanged && !commentsChanged && sameTelemetry(previous?.turn_details, message.turn_details)) return false;
        thread.messages.set(message.id, message);
        if (attachmentsChanged) attachments.refreshDirectory(thread);
        return true;
    }

    function applyComposerSnapshot(thread, page) {
        turnControls.snapshot(thread, page);
        thread.browser = page.browser;
        if (thread === active) browser.sync(thread);
        if (typeof page.planning_available === 'boolean') planningAvailable = page.planning_available;
        if (Object.hasOwn(page, 'planning_questions')) thread.planningQuestions = page.planning_questions;
        if (Object.hasOwn(page, 'queued_message')) {
            thread.queuedMessage = page.queued_message;
            observeDirectedQueue(thread, page.queued_message);
        }
        if (Object.hasOwn(page, 'composer_status')) thread.composerStatus = page.composer_status;
    }

    function observeDirectedQueue(thread, message) {
        if (!thread.directingMessageId || message?.id !== thread.directingMessageId || message.queue_routing) return;
        thread.directingMessageId = undefined;
        if (Number.isFinite(message.queue_revision)) {
            setSendFeedback(thread, 'O turno não aceitou o redirecionamento. A mensagem voltou à fila.', 'queue', 'warning');
        }
    }

    function boundHistoryWindow(thread, direction) {
        const excess = thread.messages.size - historyWindowLimit;
        if (excess <= 0) return;
        const ordered = [...thread.messages.values()].sort((left, right) => left.sequence - right.sequence);
        const prepend = direction === 'older';
        const discarded = prepend ? ordered.slice(-excess) : ordered.slice(0, excess);
        for (const { id } of discarded) {
            thread.messages.delete(id);
            thread.messageNodes.delete(id);
        }
        if (prepend) {
            thread.nextCursor = ordered[historyWindowLimit - 1].sequence;
            thread.hasNewer = true;
        } else {
            thread.previousCursor = ordered[excess].sequence;
        }
    }

    function preservesHistoryAnchor(thread, page, direction) {
        if (thread.messages.size + page.messages.length <= historyWindowLimit) return true;
        const visible = visibleMessage();
        if (!visible) return true;
        const sequences = [...new Set([...thread.messages.values(), ...page.messages.filter(validMessage)]
            .map((message) => message.sequence))].sort((left, right) => left - right);
        const index = sequences.indexOf(Number(visible.dataset.chatSequence));
        return index < 0 || (direction === 'older' ? index < historyWindowLimit : index >= sequences.length - historyWindowLimit);
    }

    function applyHistoryPage(thread, page, direction) {
        if (Object.hasOwn(page, 'context_usage')) thread.contextUsage = page.context_usage;
        if (page.conversation?.id === thread.id) register(page.conversation, Boolean(page.planning_questions));
        const replace = direction === 'latest' || direction === 'anchor';
        if (replace) {
            const incoming = new Set(page.messages.map((message) => message.id));
            for (const id of thread.messages.keys()) {
                if (incoming.has(id)) continue;
                thread.messages.delete(id);
                thread.messageNodes.delete(id);
            }
            thread.failedHistoryEdge = null;
        }
        let changed = replace;
        for (const message of page.messages) changed = mergeMessage(thread, message) || changed;
        applyComposerSnapshot(thread, page);
        if (direction !== 'older') {
            thread.nextCursor = page.next_cursor;
            const legacyHasNewer = direction === 'anchor' || (!replace && thread.hasNewer && page.messages.length > 0);
            thread.hasNewer = page.has_newer ?? legacyHasNewer;
        }
        if (direction !== 'newer') thread.previousCursor = page.previous_cursor;
        boundHistoryWindow(thread, direction);
        return changed;
    }

    function historyPageUrl(thread, query = '', limit = historyPageSize) {
        return `${endpoint(thread)}?limit=${limit}${query}`;
    }

    function unsettledMessages(thread) {
        const tracked = [...thread.messages.values()].filter((message) => message.voice_state === 'pending'
            || (message.role === 'user' && liveStates.has(message.state)));
        if (thread.queuedMessage && !thread.hasNewer && !tracked.some(({ id }) => id === thread.queuedMessage.id)) {
            tracked.push(thread.queuedMessage);
        }
        return tracked;
    }

    async function pollTrackedMessage(thread, current) {
        const unsettled = unsettledMessages(thread);
        if (!unsettled.length) return;
        const index = (thread.statusOffset ?? 0) % unsettled.length;
        thread.statusOffset = index + 1;
        const pending = unsettled[index];
        try {
            const { message } = await request(`${endpoint(thread)}/${encodeURIComponent(pending.id)}`);
            if (!current() || (!thread.messages.has(pending.id) && thread.queuedMessage?.id !== pending.id)) return;
            if (message.media_final_id && thread.messages.get(message.media_final_id)?.intermediate) {
                const { message: final } = await request(`${endpoint(thread)}/${encodeURIComponent(message.media_final_id)}`);
                if (!current()) return;
                mergeMessage(thread, final);
            }
            if (mergeMessage(thread, message) && thread === active) renderHistory(thread);
        } catch { /* A próxima consulta pode confirmar o estado individual. */ }
    }

    async function refreshHistory(thread, {
        latest: jumpToEnd = false, retrying = false, background = thread?.loaded && !jumpToEnd && !retrying,
    } = {}) {
        if (!thread || thread.deleted || thread.sending || thread.mutating || thread.queueAction || thread.turnRequest || thread.recoveringDraft) return;
        const inFlight = thread.historyRequest;
        if (inFlight && !(jumpToEnd && !inFlight.jumpToEnd) && !(inFlight.background && !background)) return;
        const opening = jumpToEnd || !thread.loaded;
        const awayFromEnd = () => thread.hasNewer || thread !== active || distanceFromEnd() >= 80;
        const operation = { direction: opening ? 'latest' : 'poll', jumpToEnd, background };
        thread.historyRequest = operation;
        const current = () => !thread.deleted && thread.historyRequest === operation;
        if (thread === active && !background) syncHistoryControls();
        try {
            if (thread.reloadVisible && !opening) {
                await reloadVisibleHistory(thread, current);
                if (!current()) return;
            }
            let anchor = jumpToEnd || !opening ? null : savedAnchor(thread);
            let page;
            if (anchor) {
                page = await request(historyPageUrl(thread, `&after=${anchor.sequence - 1}`));
                if (!current()) return;
                if (!page.messages.some((message) => message.sequence === anchor.sequence)) anchor = null;
            }
            if (!anchor) {
                const limit = !opening && !retrying && awayFromEnd() ? 1 : historyPageSize;
                page = (opening ? thread.prefetched : null)
                    ?? await request(historyPageUrl(thread, opening ? '' : `&after=${thread.nextCursor}`, limit));
            }
            if (!current() || resetProtectedHistory(thread, page)) return;
            thread.prefetched = null;
            if (thread.turnControl?.state === 'waiting_for_user' && page.turn_control?.state !== 'waiting_for_user') {
                // Uma resposta ou parada em outra aba altera uma pergunta já visível.
                thread.reloadVisible = true;
                await reloadVisibleHistory(thread, current);
                if (!current()) return;
            }
            if (opening || !thread.failedHistoryEdge) thread.historyFailure = '';
            thread.recheckLifecycle = false;
            thread.reloadVisible = false;
            if (!opening && awayFromEnd()) {
                if (Object.hasOwn(page, 'context_usage')) thread.contextUsage = page.context_usage;
                if (page.conversation?.id === thread.id) register(page.conversation, Boolean(page.planning_questions));
                applyComposerSnapshot(thread, page);
                // Ao voltar ao fim, a página será histórico, mesmo se a narração já estiver pronta.
                for (const item of page.messages) {
                    if (item.role === 'assistant' && !item.intermediate) radio.cancel(item.in_reply_to);
                }
                if (page.messages.length) thread.hasNewer = true;
            } else {
                const direction = anchor ? 'anchor' : opening ? 'latest' : 'newer';
                const changed = applyHistoryPage(thread, page, direction);
                thread.loaded = true;
                reconcileAttempt(thread);
                if (thread === active) {
                    if (changed) renderHistory(thread, opening ? 'end' : 'follow');
                    restoreAnchor(anchor);
                    syncHistoryControls();
                }
            }
            if (!opening && current() && thread === active) await pollTrackedMessage(thread, current);
            if (!current()) return;
            thread.failures = 0;
            const changing = thread.turnControl || thread.planningQuestions || thread.queuedMessage || liveStates.has(thread.composerStatus?.state) || unsettledMessages(thread).length;
            thread.pollAfter = Date.now() + (thread.record.sync_pending || changing ? 1900 : 6000);
        } catch (error) {
            if (!current()) return;
            if (error.status === 404 && error.code === 'not_found' && thread === active && !thread.mutating) {
                finishLifecycle({ action: 'delete', thread }, 'missing');
                return;
            }
            thread.failures = (thread.failures ?? 0) + 1;
            thread.pollAfter = Date.now() + Math.min(18000, 2200 * (2 ** Math.min(4, thread.failures)));
            if (!background || !thread.loaded) {
                if (!thread.failedHistoryEdge) thread.historyFailure = connectionMessage(error);
                if (thread === active && !thread.loaded) renderHistory(thread);
            }
        } finally {
            if (thread.historyRequest === operation) {
                finishHistoryRequest(thread);
                if (thread === active) syncControls();
            }
        }
    }

    // O cursor incremental não repete dados antigos. Retire a projeção anterior antes de buscar a nova.
    function resetProtectedHistory(thread, page) {
        if (!page.interaction_protection) return false;
        const previous = thread.interactionProtection;
        thread.interactionProtection = page.interaction_protection;
        if (!previous || previous === thread.interactionProtection) return false;
        if (thread === active) {
            saveAnchor();
            const dialog = chat.querySelector('[data-chat-mcp-dialog]');
            dialog.close();
            dialog.querySelector('[data-chat-mcp-body]').replaceChildren();
        }
        clearHistoryWindow(thread);
        if (thread === active) {
            renderHistory(thread, 'preserve');
            void refreshHistory(thread);
        }
        return true;
    }

    // Novos comentários e alterações nas perguntas podem pertencer a turnos anteriores ao cursor.
    async function reloadVisibleHistory(thread, current) {
        let first = Infinity;
        let last = 0;
        for (const message of thread.messages.values()) {
            first = Math.min(first, message.sequence);
            last = Math.max(last, message.sequence);
        }
        let cursor = first - 1;
        while (!thread.deleted && thread.reloadVisible && cursor < last) {
            const page = await request(`${endpoint(thread)}?after=${cursor}`);
            if (!thread.reloadVisible || !current() || resetProtectedHistory(thread, page)) return;
            if (page.conversation?.id === thread.id) register(page.conversation, Boolean(page.planning_questions));
            let changed = false;
            for (const message of page.messages) {
                if (thread.messages.has(message.id)) changed = mergeMessage(thread, message) || changed;
            }
            if (changed && thread === active) renderHistory(thread, 'preserve');
            if (page.next_cursor <= cursor) break;
            cursor = page.next_cursor;
        }
        thread.reloadVisible = false;
    }

    function clearHistoryWindow(thread) {
        thread.historyRequest = null;
        thread.interactionProtection = null;
        thread.turnControl = null;
        thread.queuedMessage = null;
        thread.queuedItems = null;
        thread.selectedQueuedId = undefined;
        thread.queuedCount = 0;
        thread.queuePaused = false;
        thread.queueRevision = '';
        thread.prefetched = null;
        thread.failedHistoryEdge = null;
        thread.pendingHistoryEdge = null;
        thread.loaded = false;
        thread.previousCursor = null;
        thread.nextCursor = 0;
        thread.hasNewer = false;
        thread.messages.clear();
        thread.messageNodes.clear();
    }

    async function loadLatest() {
        if (!active) return;
        const thread = active;
        const focused = document.activeElement === latest;
        writeStorage(anchorKey(thread), null);
        await refreshHistory(thread, { latest: true });
        if (focused && thread === active && document.activeElement === document.body) {
            (latest.hidden ? timeline : latest).focus({ preventScroll: true });
        }
    }

    async function loadAdjacent(direction, automatic = false) {
        const thread = active;
        if (!thread?.loaded || thread.turnRequest || (thread.historyRequest && !thread.historyRequest.background) || thread.sending || thread.mutating
            || (automatic && thread.failedHistoryEdge === direction)) return;
        const before = direction === 'older';
        const cursor = before ? thread.previousCursor : thread.hasNewer ? thread.nextCursor : null;
        if (cursor == null) return;

        const control = before ? older : newer;
        const focused = document.activeElement === control;
        const operation = { direction };
        thread.historyRequest = operation;
        syncHistoryControls();
        try {
            const page = await request(historyPageUrl(thread, before ? `&before=${cursor}` : `&after=${cursor}`));
            if (thread.historyRequest !== operation || thread.deleted || resetProtectedHistory(thread, page)) return;
            if (!preservesHistoryAnchor(thread, page, direction)) return;
            applyHistoryPage(thread, page, direction);
            thread.failedHistoryEdge = null;
            thread.historyFailure = '';
            thread.pollAfter = Date.now() + 1900;
            if (thread === active) {
                renderHistory(thread, 'preserve');
                saveAnchor();
            }
        } catch (error) {
            if (thread.historyRequest === operation && thread === active && !thread.deleted) {
                thread.failedHistoryEdge = direction;
                thread.historyFailure = connectionMessage(error);
            }
        } finally {
            if (thread.historyRequest === operation) {
                finishHistoryRequest(thread);
                if (thread === active) {
                    if (focused && document.activeElement === document.body) {
                        (control.parentElement.hidden ? timeline : control).focus({ preventScroll: true });
                    }
                }
            }
        }
    }

    function finishHistoryRequest(thread) {
        thread.historyRequest = null;
        const direction = thread.pendingHistoryEdge;
        thread.pendingHistoryEdge = null;
        if (thread !== active) return;
        syncHistoryControls();
        if (direction) pageAtHistoryEdge(direction);
    }

    function pageAtHistoryEdge(direction) {
        const thread = active;
        const distance = direction === 'older' ? timeline.scrollTop : distanceFromEnd();
        if (!thread?.loaded || distance > historyEdge) return;
        if (thread.historyRequest && !thread.historyRequest.background) {
            if (thread.historyRequest.direction !== direction) thread.pendingHistoryEdge = direction;
            return;
        }
        void loadAdjacent(direction, true);
    }

    function onHistoryScroll() {
        markVisibleReplyRead();
        const previous = lastTimelineScroll;
        const position = timeline.scrollTop;
        lastTimelineScroll = position;
        if (!chat.isConnected || !active?.loaded || position === previous || !timeline.clientHeight
            || (media.matches && chat.dataset.chatPanel !== 'messages')) return;
        clearTimeout(anchorTimer);
        anchorTimer = setTimeout(saveAnchor, 120);
        syncHistoryControls();
        if (position < previous && position <= historyEdge) {
            pageAtHistoryEdge('older');
        } else if (position > previous && distanceFromEnd() <= historyEdge) {
            if (active.hasNewer) pageAtHistoryEdge('newer');
            else if (Date.now() >= (active.pollAfter ?? 0)) void refreshHistory(active);
        }
    }

    async function restoreThread(requestNumber) {
        await attachments.restoreDraft(newDraft);
        if (active || requestNumber !== catalogueRequest) return;
        const linkedId = new URL(location.href).searchParams.get('conversation');
        const hasLinkedId = /^[A-Za-z0-9_-]{16,64}$/.test(linkedId ?? '');
        const selectedId = hasLinkedId ? linkedId : readSelection();
        const keepUnselected = () => !hasLinkedId && (chat.hasAttribute('data-chat-landing') || readSelection() === closedSelection
            || newDraft.sending || attachments.recorder.active(newDraft)
            || (!selectedId && (newDraft.draft || newDraft.attachmentDraft.length || newDraft.specialistDraft?.target)));
        if (keepUnselected()) return;
        let selected = conversations.get(selectedId);
        if (!selected && /^[A-Za-z0-9_-]{16,64}$/.test(selectedId ?? '')) {
            try {
                const page = await request(`${conversationEndpoint(selectedId)}/messages?limit=${historyPageSize}`);
                if (active || requestNumber !== catalogueRequest || keepUnselected()) return;
                selected = register(page.conversation);
                selected.prefetched = page;
            } catch (error) {
                if (active || requestNumber !== catalogueRequest || keepUnselected()) return;
                if (error.status !== 404) {
                    selectionFailure = connectionMessage(error);
                    return;
                }
                if (hasLinkedId) {
                    selectionFailure = '';
                    saveSelection(closedSelection);
                    notifyChat(searchOpen, { kind: 'warning', text: 'Esta conversa não está mais disponível.' },
                        { key: 'chat-linked-missing' });
                    return;
                }
                saveSelection(null);
            }
        }
        if (active || requestNumber !== catalogueRequest) return;
        selectionFailure = '';
        if (selected && !hasLinkedId && Boolean(selected.record.archived) !== archivedCatalogue) {
            saveSelection(null);
            selected = undefined;
        }
        selected ??= conversations.get(catalogueIds.values().next().value);
        if (selected) rememberThread(selected, hasLinkedId);
        else renderHistory();
    }

    function clearSelection(shortcutLearningMode) {
        saveAnchor();
        if (active) clearHistoryWindow(active);
        active = undefined;
        newDraft.shortcutLearningMode = shortcutLearningMode;
        desktopFilesOpen = false;
        filesFromList = undefined;
        telemetrySelection = undefined;
        selectionFailure = '';
        syncThreadSelection();
        title.textContent = 'Conversas';
        input.value = newDraft.draft;
        void attachments.restoreDraft(newDraft);
        attachments.renderDraft(newDraft);
        notifyChat(send, null, { key: 'chat-send-blocked' });
        renderSendFeedback(newDraft);
        syncControls();
        renderHistory();
    }

    function changeCatalogue(archived, showList = true) {
        if (archivedCatalogue === archived) return;
        archivedCatalogue = archived;
        writeStorage('onmyoji.chat.catalogue', archived ? 'archived' : null);
        clearTimeout(searchTimer);
        catalogueIds = new Set();
        catalogueCursor = null;
        catalogueQuery = '';
        catalogueFailure = '';
        loadedList = false;
        search.value = '';
        listEmpty.hidden = false;
        listEmpty.textContent = 'Carregando conversas…';
        clearSelection();
        if (showList) showPanel('threads', false);
        syncCatalogueMode(archived, showList);
        renderCatalogue();
        catalogue.scrollTop = 0;
        void loadConversations();
    }

    function changeProjectFilter() {
        clearTimeout(searchTimer);
        catalogueIds = new Set();
        catalogueCursor = null;
        catalogueFailure = '';
        loadedList = false;
        listEmpty.hidden = false;
        listEmpty.textContent = 'Carregando conversas…';
        void loadConversations();
    }

    async function loadConversations({ append = false, preserve = false, background = preserve } = {}) {
        if ((background || append) && catalogueLoading === 'foreground') return;
        if (append && !catalogueCursor) return;
        const requestNumber = ++catalogueRequest;
        const query = [...search.value.trim()].slice(0, 200).join('');
        const wanted = preserve ? Math.max(cataloguePageSize, catalogueIds.size) : cataloguePageSize;
        let cursor = append ? catalogueCursor : null;
        const choices = [];
        let participants;
        const projectList = projects.load();
        const filter = projects.filterValue;
        const eventType = projects.eventTypeFilter;
        catalogueLoading = background ? 'background' : 'foreground';
        if (!background) {
            catalogue.setAttribute('aria-busy', 'true');
            syncControls();
        }
        try {
            do {
                const params = new URLSearchParams({ limit: String(Math.min(wanted - choices.length, 100)) });
                if (archivedCatalogue) params.set('archived', 'true');
                if (query) params.set('q', query);
                if (cursor) params.set('cursor', cursor);
                specialists.addFilters(params);
                if (eventType) params.set('event_type', eventType);
                else if (filter === 'pinned') params.set('pinned', 'true');
                else if (filter === 'archived-projects') params.set('project_archived', 'true');
                else if (filter !== 'all') params.set('project', filter);
                const page = await request(`/api/conversations?${params}`);
                if (requestNumber !== catalogueRequest) return;
                if (page.specialists_enabled === true) specialists.activate();
                participants = page.participants;
                if (typeof page.planning_available === 'boolean') planningAvailable = page.planning_available;
                choices.push(...page.conversations);
                if (page.next_cursor === cursor) break;
                cursor = page.next_cursor;
            } while (preserve && !append && cursor && choices.length < wanted);
            await projectList;
            if (requestNumber !== catalogueRequest) return;
            specialists.participants(participants);
            const defaultProject = projects.defaultProject();
            if (defaultProject) void attachments.restoreDraft(draftFor(defaultProject))?.then(syncControls);
            if (!append) catalogueIds = new Set();
            for (const record of choices) register(record, record.planning_question_pending === true);
            for (const record of choices) catalogueIds.add(record.id);
            catalogueQuery = query;
            catalogueCursor = cursor;
            connected = true;
            catalogueFailures = 0;
            catalogueReconnectAt = Infinity;
            cataloguePollAfter = Date.now() + 4000;
            const restoreSelection = !background || !loadedList || selectionFailure;
            loadedList = true;
            catalogueFailure = '';
            renderCatalogue();
            if (openFromProject) {
                openFromProject = false;
                const url = new URL(location.href);
                if (url.searchParams.get('new') === '1') {
                    url.searchParams.delete('new');
                    window.history.replaceState(window.history.state, '', url);
                }
                const project = projects.defaultProject();
                if (project) openDraft(project);
                else if (!active) await restoreThread(requestNumber);
            } else if (!active && restoreSelection) await restoreThread(requestNumber);
        } catch (error) {
            if (requestNumber !== catalogueRequest) return;
            connected = false;
            const reconnectable = error.status === 0 || error.status >= 500;
            catalogueFailures++;
            catalogueReconnectAt = reconnectable
                ? Date.now() + Math.min(18000, 2200 * (2 ** Math.min(4, catalogueFailures)))
                : Infinity;
            if (!background || !loadedList) {
                if (!loadedList) listEmpty.hidden = true;
                catalogueFailure = connectionMessage(error);
            }
        } finally {
            if (requestNumber === catalogueRequest) {
                catalogueLoading = null;
                if (!background) catalogue.removeAttribute('aria-busy');
                syncControls();
            }
        }
    }

    function selectDraft(project, shortcutLearningMode) {
        if (newDraft.sending || attachments.recorder.active(newDraft)) return;
        newDraft = draftFor(projects.activeProject(project));
        clearSelection(shortcutLearningMode);
    }

    function openDraft(project = projects.defaultProject(), shortcutLearningMode) {
        const draftBusy = newDraft.sending || attachments.recorder.active(newDraft);
        if (shortcutLearningMode && draftBusy) return;
        closeConversationMenu();
        const url = new URL(location.href);
        if (url.searchParams.has('conversation')) {
            url.searchParams.delete('conversation');
            window.history.replaceState(window.history.state, '', url);
        }
        saveSelection(closedSelection);
        if (draftBusy) clearSelection();
        else selectDraft(project, shortcutLearningMode);
        showPanel('messages', false);
        input.focus({ preventScroll: true });
    }

    async function addShareToDraft(thread, token, hasFiles) {
        await attachments.restoreDraft(thread);
        if (thread.record.archived || thread.deleted) return { warning: 'Escolha uma conversa ativa.' };
        const project = thread.record.project_id;
        if (!thread.id && project && !projects.activeProject(project)) return { warning: 'Escolha um projeto ativo.' };
        if (thread.sending || thread.recoveringDraft || thread.queueAction || attachments.busy(thread)
            || (!thread.id && (newDraft.sending || attachments.busy(newDraft)))) {
            return { warning: 'Conclua a operação em andamento no rascunho e tente novamente.' };
        }
        thread.recoveringDraft = true;
        syncControls();
        try {
            if (hasFiles) {
                try {
                    await attachments.primeCapabilities(thread);
                } catch (error) {
                    return { warning: connectionMessage(error) };
                }
            }
            if (thread.record.archived || thread.deleted) return { warning: 'Escolha uma conversa ativa.' };
            const result = await attachments.addSharedContent(thread, token);
            if (result.draft) sharedDrafts?.postMessage({ conversation: thread.id, project });
            return result;
        } catch {
            return { warning: 'O navegador não conseguiu salvar o compartilhamento no rascunho. Tente novamente.' };
        } finally {
            thread.recoveringDraft = false;
            syncControls();
        }
    }

    async function createConversation(draft, { navigate = true, adopt } = {}) {
        const learningMode = draft.shortcutLearningMode ?? draft.learningMode;
        await attachments.restoreDraft(draft);
        if (draft.creationAttempt?.learningMode !== learningMode) {
            draft.creationAttempt = { id: newMessageId(), learningMode };
        }
        const project = draft.record.project_id;
        const body = {
            client_creation_id: draft.creationAttempt.id,
            ...(learningMode ? {learning_mode: learningMode} : {}),
            ...(project ? { project_id: project } : {}),
            ...draft.executionPreferences,
        };
        const { conversation } = await request('/api/conversations', body);
        const thread = register(conversation);
        thread.draft = draft.draft;
        thread.skillDraft = draft.skillDraft;
        selectPlanning(thread, planningSelected(draft));
        thread.sending = true;
        await attachments.moveDraft(draft, thread);
        const shouldOpen = composerThread() === draft || active === thread;
        if (shouldOpen && archivedCatalogue) changeCatalogue(false, false);
        forgetDraftText(draft);
        selectPlanning(draft, false);
        selectLearning(draft, '');
        drafts.delete(project || '');
        if (newDraft === draft) newDraft = draftFor(project || '');
        adopt?.(thread);
        if (!archivedCatalogue) {
            if (catalogueQuery) catalogueIds = new Set();
            search.value = '';
            if (!specialists.filtering && ['all', project || 'none'].includes(projects.filterValue)) catalogueIds.add(thread.id);
            renderCatalogue();
        }
        if (shouldOpen) {
            rememberThread(thread, navigate);
            if (navigate) input.focus({ preventScroll: true });
        }
        return thread;
    }

    function syncForkFeedback(thread, entry, message) {
        if (!entry.fork) return;
        entry.fork.hidden = message.intermediate === true;
        const feedback = thread.forkFeedback?.get(message.id);
        const pending = feedback?.kind === 'pending';
        entry.fork.disabled = message.intermediate === true || message.state !== 'completed' || pending;
        if (pending) entry.fork.setAttribute('aria-busy', 'true');
        else entry.fork.removeAttribute('aria-busy');
        showChatFeedback(entry.forkStatus, feedback?.text, feedback?.kind);
    }

    function setForkFeedback(thread, message, text = '', kind = '') {
        thread.forkFeedback ??= new Map();
        if (text) thread.forkFeedback.set(message.id, { text, kind });
        else thread.forkFeedback.delete(message.id);
        const entry = thread.messageNodes.get(message.id);
        if (entry) syncForkFeedback(thread, entry, message);
    }

    function forkFailure(error) {
        switch (error.code) {
            case 'conversation_archived': return 'Restaure a conversa para ramificá-la.';
            case 'conversation_sync_pending': return 'Aguarde a sincronização com o Codex para ramificar a conversa.';
            case 'conversation_busy': return 'Aguarde a resposta terminar antes de ramificar a conversa.';
            case 'fork_unavailable': return 'Esta resposta ainda não pode ser ramificada.';
            default: return connectionMessage(error);
        }
    }

    async function forkMessage(button) {
        const source = active;
        const messageId = button.closest('[data-chat-message]')?.dataset.chatMessage;
        const message = source?.messages.get(messageId);
        if (!source || !message || message.role !== 'assistant' || message.state !== 'completed') return;
        if (source.forkFeedback?.get(messageId)?.kind === 'pending') return;
        let blocked = '';
        if (source.record.archived) blocked = 'Restaure a conversa para ramificá-la.';
        else if (source.record.sync_pending) blocked = 'Aguarde a sincronização com o Codex para ramificar a conversa.';
        else if (source.mutating || source.sending) blocked = 'Aguarde a operação em andamento para ramificar a conversa.';
        if (blocked) {
            setForkFeedback(source, message, blocked, 'warning');
            return;
        }
        const suggestedTitle = `Fork: ${source.record.title || 'Conversa'}`;
        const title = window.prompt('Nome do novo chat:', suggestedTitle);
        if (title === null) return;
        const forkTitle = title.trim();
        if (!forkTitle) {
            setForkFeedback(source, message, 'Informe um nome para o novo chat.', 'warning');
            return;
        }
        setForkFeedback(source, message, 'Ramificando conversa…', 'pending');
        try {
            const { conversation } = await request(`${conversationEndpoint(source.id)}/fork/${encodeURIComponent(message.id)}`, { title: forkTitle }, 'POST', { timeoutMs: 60000 });
            setForkFeedback(source, message);
            if (source.deleted) return;
            const branch = register(conversation);
            catalogueIds.add(branch.id);
            renderCatalogue();
            if (source === active && chat.isConnected) rememberThread(branch, true);
            void loadConversations({ preserve: true });
        } catch (error) {
            if (!source.deleted) setForkFeedback(source, message, forkFailure(error), 'error');
        }
    }

    async function updateConversation(thread, fields, revision = thread.record.revision) {
        thread.mutating = true;
        thread.pin.disabled = true;
        syncControls();
        try {
            const { conversation } = await request(conversationEndpoint(thread.id), { revision, ...fields }, 'PATCH');
            register(conversation);
        } catch (error) {
            if (error.code === 'revision_conflict' && error.conversation?.id === thread.id) register(error.conversation);
            throw error;
        } finally {
            thread.mutating = false;
            thread.pin.disabled = false;
            syncControls();
            renderCatalogue();
        }
        if (thread.reloadVisible || 'model' in fields || 'reasoning_effort' in fields || 'service_tier' in fields) {
            thread.pollAfter = 0;
            void refreshHistory(thread, { retrying: true });
        }
    }

    async function togglePin(thread) {
        if (!thread || thread.mutating || thread.record.archived) return;
        const restoreFocus = document.activeElement === thread.pin;
        try {
            await updateConversation(thread, { pinned: !thread.record.pinned });
            void loadConversations({ preserve: true });
        } catch (error) {
            const message = error.code === 'revision_conflict'
                ? 'A conversa foi alterada. Confira e tente fixar ou desafixar novamente.'
                : connectionMessage(error);
            notifyChat(thread.pin, { kind: error.code === 'revision_conflict' ? 'warning' : 'error', text: message },
                { key: 'chat-pin' });
        } finally {
            if (restoreFocus && thread.pin.isConnected) thread.pin.focus({ preventScroll: true });
        }
    }

    async function markUnread(thread) {
        if (!thread || thread.mutating || thread.deleted || thread.sending || thread.recoveringDraft) return;
        thread.mutating = true;
        syncControls();
        try {
            await saveReadState(thread, { unread: true });
            if (archivedCatalogue) {
                saveSelection(closedSelection);
                changeCatalogue(false, false);
            }
            openDraft();
            notifyChat(input, { kind: 'success', text: 'Conversa marcada como não lida.' }, { key: 'chat-read-state' });
        } catch (error) {
            const detail = error.status === 404 ? 'A conversa não está mais disponível.' : connectionMessage(error);
            notifyChat(conversationMenu, { kind: 'error', text: detail }, { key: 'chat-read-state' });
        } finally {
            thread.mutating = false;
            syncControls();
        }
    }

    let findingUnread = false;
    async function openOldestUnread() {
        if (findingUnread || sharing.isSelecting()) return;
        findingUnread = true;
        const previous = composerThread();
        try {
            const { conversation } = await request('/api/conversations?oldest_unread=1');
            if (!chat.isConnected || composerThread() !== previous || document.querySelector('dialog:modal')) return;
            if (!conversation) {
                notifyChat(searchOpen, { kind: 'info', text: 'Nenhuma conversa marcada como não lida.' }, { key: 'chat-oldest-unread' });
                return;
            }
            if (archivedCatalogue) changeCatalogue(false, false);
            rememberThread(register(conversation), true);
        } catch (error) {
            notifyChat(searchOpen, { kind: 'error', text: connectionMessage(error) }, { key: 'chat-oldest-unread' });
        } finally {
            findingUnread = false;
        }
    }

    function renameNotice(text = '', kind = 'error') {
        notifyChat(renameInput, { kind, text }, { key: 'chat-rename', dialog: renameDialog });
    }

    async function saveTitle(event) {
        event.preventDefault();
        if (!renameTarget || renameSave.disabled) return;
        const name = renameInput.value.trim();
        if (!name || [...name].length > 100) {
            renameInput.setAttribute('aria-invalid', 'true');
            renameInput.focus();
            renameNotice('Use de 1 a 100 caracteres para o título.');
            return;
        }
        const { thread, revision } = renameTarget;
        renameSave.disabled = true;
        renameCancel.disabled = true;
        renameInput.readOnly = true;
        renameNotice();
        try {
            await updateConversation(thread, { title: name }, revision);
            renameDialog.close();
            void loadConversations({ preserve: true });
        } catch (error) {
            if (renameTarget?.thread === thread) {
                if (error.code === 'revision_conflict') {
                    renameTarget.revision = thread.record.revision;
                    renameNotice(`Título atual: ${thread.title}. Confira antes de salvar de novo.`, 'warning');
                } else renameNotice(connectionMessage(error));
            }
        } finally {
            renameSave.disabled = false;
            renameCancel.disabled = false;
            renameInput.readOnly = false;
        }
    }

    function openRename(thread = active) {
        if (!thread || thread.mutating || thread.deleted || thread.sending || thread.recoveringDraft) return;
        renameTarget = { thread, revision: thread.record.revision };
        renameInput.value = thread.title;
        renameInput.removeAttribute('aria-invalid');
        renameDialog.showModal();
        renameInput.select();
    }

    async function applyLifecycle({ action, thread, revision }) {
        if (action !== 'delete') {
            try {
                await updateConversation(thread, { archived: action === 'archive' }, revision);
                return 'confirmed';
            } catch (error) {
                if (error.status === 404) return 'missing';
                throw error;
            }
        }
        thread.mutating = true;
        thread.pin.disabled = true;
        syncControls();
        try {
            const result = await request(conversationEndpoint(thread.id), { revision }, 'DELETE');
            if (result.deleted !== true) throw new RequestError(0);
            return 'confirmed';
        } catch (error) {
            if (error.status === 404) return 'missing';
            if (error.code === 'revision_conflict' && error.conversation?.id === thread.id) register(error.conversation);
            throw error;
        } finally {
            thread.mutating = false;
            thread.pin.disabled = false;
            syncControls();
        }
    }

    function finishLifecycle({ action, thread }, outcome) {
        if (thread.deleted) return;
        radio.disable(thread);
        const catalogueHadFocus = thread.row.contains(document.activeElement);
        if (filesFromList?.thread === thread) setFilesOpen(false);
        for (const archived of [false, true]) {
            if (readSelection(archived) === thread.id) saveSelection(null, archived);
        }
        if (action === 'archive') {
            openDraft();
        } else if (active === thread) {
            clearSelection();
            showPanel('threads');
            searchOpen.focus({ preventScroll: true });
        }
        if (action === 'delete' || outcome === 'missing') {
            thread.deleted = true;
            writeStorage(`onmyoji.chat.voice.${thread.id}`, null);
            writeStorage(planningKey(thread), null);
            attachments.clearDraft(thread);
            forgetDraftText(thread);
            forgetAttempt(thread);
            clearHistoryWindow(thread);
            writeStorage(anchorKey(thread), null);
            conversations.delete(thread.id);
            thread.row.remove();
        }
        catalogueIds.delete(thread.id);
        catalogueCursor = null;
        renderCatalogue();
        if (action !== 'archive' && catalogueHadFocus && !thread.row.isConnected) searchOpen.focus({ preventScroll: true });
        const messages = { archive: 'Conversa arquivada.', restore: 'Conversa restaurada.', delete: 'Conversa excluída.' };
        notifyChat(searchOpen, { kind: outcome === 'missing' ? 'warning' : 'success',
            text: outcome === 'missing' ? 'A conversa não está mais disponível.' : messages[action] },
            { key: 'chat-lifecycle' });
        void loadConversations({ preserve: true });
    }

    function lifecycleFailure(error) {
        if (error.code === 'conversation_busy') return 'Há um turno em andamento. Aguarde antes de excluir.';
        if (error.code === 'revision_conflict') return 'A conversa foi alterada. Confira antes de confirmar novamente.';
        return connectionMessage(error);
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

    async function messageId(thread, text, files, voiceNoteIds, replyMode, skillIds, planning, destination) {
        let identity = files.length ? JSON.stringify([text, files]) : text;
        if (replyMode !== 'text' || voiceNoteIds.length) identity = JSON.stringify([text, files, voiceNoteIds, replyMode]);
        if (skillIds.length) identity = JSON.stringify([text, files, voiceNoteIds, replyMode, skillIds]);
        if (planning) identity = JSON.stringify([text, files, voiceNoteIds, replyMode, skillIds, true]);
        if (Object.keys(destination).length) identity = JSON.stringify([identity, destination]);
        if (thread.attempt?.identity === identity) return thread.attempt.id;
        let fingerprint = '';
        if (crypto.subtle) {
            const bytes = new TextEncoder().encode(`${chat.dataset.chatCsrf}\0${identity}`);
            const digest = await crypto.subtle.digest('SHA-256', bytes);
            fingerprint = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
        }
        const stored = readStorage(attemptKey(thread));
        const savedId = fingerprint && stored?.startsWith(`${fingerprint}:`) ? stored.slice(fingerprint.length + 1) : '';
        const id = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(savedId)
            ? savedId : newMessageId();
        thread.attempt = { identity, text, id, replyMode };
        const persisted = await attachments.persistDraftAttempt(thread);
        if (persisted) {
            thread.attempt = persisted;
            writeStorage(attemptKey(thread), null);
        } else if (fingerprint) {
            writeStorage(attemptKey(thread), `${fingerprint}:${thread.attempt.id}`);
        }
        return thread.attempt.id;
    }

    function forgetAttempt(thread) {
        thread.attempt = null;
        if (thread.id) writeStorage(attemptKey(thread), null);
    }

    function reconcileAttempt(thread) {
        if (!thread.id || thread.attachmentDraftRestore) return;
        const storedId = readStorage(attemptKey(thread))?.split(':').at(-1);
        const id = thread.attempt?.id ?? storedId;
        if (!id) return;
        const confirmed = [...thread.messages.values()].find((message) => message.client_message_id === id);
        if (!confirmed) return;
        const confirmedDraft = (thread.attempt?.text ?? confirmed.text) === thread.draft.trim();
        forgetAttempt(thread);
        if (confirmedDraft) {
            selectPlanning(thread, false);
            attachments.clearDraft(thread, afterSpecialistSend(thread));
            forgetDraftText(thread);
            skills.reset(thread);
            setSendFeedback(thread);
            if (thread === active) {
                input.value = '';
                syncControls();
            }
        }
    }

    function sendDraftSignature(thread) {
        return JSON.stringify([thread.draft.trim(), skills.selection(thread), planningSelected(thread), specialistFields(thread),
            thread.record.project_id, thread.executionPreferences, thread.shortcutLearningMode ?? thread.learningMode]);
    }

    function sendRetry(thread, payload = null) {
        const signature = sendDraftSignature(thread);
        const files = thread.attachmentDraft.map(({file}) => file);
        return () => {
            if (composerThread() !== thread) return;
            if (sendDraftSignature(thread) !== signature || files.length !== thread.attachmentDraft.length
                || files.some((file, index) => file !== thread.attachmentDraft[index].file)) {
                setSendFeedback(thread, 'O rascunho mudou. Use Enviar para enviar a versão atual.', 'send', 'warning');
                return;
            }
            void submitMessage(null, payload);
        };
    }

    function sendFailure(thread, error, payload) {
        const report = (text, source = 'send', kind = 'error', retryPayload = payload) =>
            setSendFeedback(thread, text, source, kind, sendRetry(thread, retryPayload));
        if (/^(?:invalid_specialist|specialist_|continuation_unavailable)/.test(error.code || '')) {
            void specialists.load(true);
            report(error.detail || 'Especialista ou trabalho indisponível. O rascunho foi preservado.', 'specialist', 'warning');
            return;
        }
        if (/^(?:invalid_project|project_)/.test(error.code || '')) {
            if (error.code === 'project_context_changed') skills.reset(thread);
            report(connectionMessage(error), 'project', 'warning');
            return;
        }
        if (error.code === 'upload_cancelled' || error.name === 'AbortError') {
            setSendFeedback(thread, 'Envio cancelado. Os arquivos continuam no rascunho.');
            return;
        }
        if (error.code === 'conversation_sync_pending' || error.code === 'conversation_archived') {
            thread.recheckLifecycle = true;
            const waiting = error.code === 'conversation_sync_pending';
            report(waiting ? 'A sincronização com o Codex está em andamento. O rascunho foi preservado.'
                : 'Conversa arquivada. Restaure para enviar mensagens.', 'lifecycle', 'warning');
            return;
        }
        if (error.code === 'invalid_attachments') {
            const expired = Boolean(thread.attempt);
            attachments.resetUploads(thread);
            forgetAttempt(thread);
            report(expired ? 'Os arquivos preparados não estão mais disponíveis. Tente novamente para prepará-los.'
                : 'Os anexos foram recusados. Revise os arquivos e tente novamente.', 'send', 'error', null);
            return;
        }
        let failure = 'Envio sem confirmação. Para tentar o mesmo envio, mantenha o rascunho.';
        const executionFailure = executionPreferenceMessage(error);
        if (executionFailure) failure = executionFailure;
        else if (error.code === 'planning_unavailable') {
            planningAvailable = false;
            failure = 'Modo de planejamento indisponível no Codex. O rascunho foi preservado.';
        }
        else if (error.code === 'attachment_too_large' || (error.status === 413 && error.attachmentName)) {
            failure = error.attachmentName ? `“${error.attachmentName}” excede o limite de tamanho.` : 'Os anexos excedem o limite de tamanho.';
        } else if (error.code === 'attachment_quota_exceeded') failure = 'O limite de arquivos preparados foi atingido. Remova anexos ou aguarde antes de tentar novamente.';
        else if (error.code === 'invalid_skills') {
            extensionsExpiry = 0;
            skills.reset(thread);
            failure = 'Uma skill selecionada mudou ou deixou de ficar disponível. Selecione as skills novamente.';
        } else if (error.code === 'skills_unavailable') {
            extensionsExpiry = 0;
            failure = 'O catálogo de skills está indisponível. O rascunho foi preservado.';
        }
        else if (error.attachmentName && error.code === 'idempotency_conflict') failure = `“${error.attachmentName}” mudou desde a seleção. Remova o arquivo e anexe-o novamente.`;
        else if (error.attachmentName && error.status === 400) failure = `Não foi possível preparar “${error.attachmentName}”. Confira o arquivo e tente novamente.`;
        else if (error.code === 'queue_limit') failure = 'A mensagem na fila atingiu o limite de texto ou anexos. Edite a fila ou aguarde o envio.';
        else if (error.status === 400 || error.status === 413) failure = 'A mensagem foi recusada. Revise o conteúdo e tente novamente.';
        else if (error.status === 429) failure = 'A fila está cheia. Aguarde antes de tentar novamente.';
        else if (gatewayUnavailable(error)) failure = 'Gateway de Conversas indisponível. Tente enviar novamente sem editar o rascunho.';
        else if (error.status === 504) failure = 'Envio sem confirmação. Para tentar novamente, mantenha o rascunho.';
        else if (error.status === 401 || error.status === 403) failure = connectionMessage(error);
        report(failure);
    }

    function executionPreferenceMessage(error) {
        switch (error.code) {
            case 'execution_options_loading': return 'Carregando modelos. O rascunho foi preservado. Tente enviar novamente em instantes.';
            case 'execution_options_unavailable': return 'Catálogo de modelos indisponível. Tente novamente ou herde o padrão.';
            case 'invalid_execution_preferences': return 'Revise o modelo e o esforço em Opções da conversa.';
            default: return '';
        }
    }

    function sendBlockReason(thread, text, recording) {
        if (thread.deleted) return 'Esta conversa não está mais disponível.';
        if (thread.record.archived) return 'Conversa arquivada. Restaure para enviar mensagens.';
        if (thread.record.sync_pending) return 'A conversa ainda está sincronizando com o Codex. Tente novamente em instantes.';
        if (thread.id && !thread.loaded) return null;
        if (!text && !thread.attachmentDraft.length && !recording) return 'Digite uma mensagem ou anexe um arquivo.';
        if (text.length > messageTextLimit * 2 || (text.length > messageTextLimit && [...text].length > messageTextLimit)) {
            return 'A mensagem excede o limite de 16.000 caracteres. Reduza o texto ou envie como anexo.';
        }
        if (planningSelected(thread) && !planningAvailable) return 'Modo de planejamento indisponível no Codex. Desative-o para enviar no modo normal.';
        return '';
    }

    async function submitMessage(event, retryPayload = null) {
        event?.preventDefault();
        let thread = composerThread();
        if (thread.sending || thread.finishingRecording || thread.recoveringDraft || thread.attachmentDraftRestore || thread.queueAction) return;
        if (thread.committingDraftFile || attachments.transcribing(thread)) return;
        const composerText = input.value;
        const recording = attachments.recorder.active(thread);
        if (!recording && event && learning.command(composerText, () => {
            if (composerThread() !== thread || input.value !== composerText) return;
            input.value = '';
            input.dispatchEvent(new Event('input', {bubbles:true}));
        })) return;
        if (!recording && event && goals.command(thread, composerText)) return;
        const text = composerText.trim();
        const blocked = sendBlockReason(thread, text, recording);
        if (blocked === null) {
            if (thread.historyFailure) void refreshHistory(thread, { retrying: true });
            return;
        }
        if (blocked) {
            notifyChat(send, { kind: 'warning', text: blocked }, { key: 'chat-send-blocked' });
            return;
        }
        notifyChat(send, null, { key: 'chat-send-blocked' });
        if (recording) {
            thread.finishingRecording = true;
            syncControls();
            try {
                if (!await attachments.recorder.finishForSend(thread)) return;
            } finally {
                thread.finishingRecording = false;
                syncControls();
            }
            retryPayload = null;
        }
        const skillIds = skills.selection(thread);
        const planning = planningSelected(thread);
        if (!thread.id) {
            setDraft(thread, composerText);
            thread.sending = true;
            saveSelection(closedSelection);
            setSendFeedback(thread, 'Criando conversa…', 'send', 'pending');
            syncControls();
            try {
                thread = await createConversation(thread);
            } catch (error) {
                thread.sending = false;
                const message = executionPreferenceMessage(error) || ([401, 403].includes(error.status) ? connectionMessage(error)
                    : 'Não foi possível confirmar a criação da conversa. Tente enviar novamente.');
                setSendFeedback(thread, message, 'send', 'error', sendRetry(thread));
                syncControls();
                return;
            }
        }
        const replyMode = thread.attempt?.replyMode ?? (thread.voiceAvailable === false ? 'text' : thread.replyMode);
        let sent = false;
        let queued = false;
        let payload = retryPayload;
        thread.sending = true;
        if (!payload && thread.attachmentDraft.length) thread.uploadController = new AbortController();
        syncControls();
        try {
            const destination = specialistFields(thread);
            if (!payload) {
                const { attachmentIds, voiceNoteIds } = thread.uploadController
                    ? await attachments.stage(thread, (progress) => setSendFeedback(thread, progress, 'send', 'pending'), thread.uploadController.signal)
                    : { attachmentIds: [], voiceNoteIds: [] };
                thread.uploadController = null;
                syncControls();
                payload = { client_message_id: await messageId(thread, text, attachmentIds, voiceNoteIds, replyMode, skillIds, planning, destination),
                    text, ...destination };
                if (planning) payload.planning = true;
                if (replyMode !== 'text') payload.reply_mode = replyMode;
                if (attachmentIds.length) payload.attachment_ids = attachmentIds;
                if (voiceNoteIds.length) payload.voice_note_ids = voiceNoteIds;
                if (skillIds.length) payload.skill_ids = skillIds;
            }
            setSendFeedback(thread, 'Enviando mensagem…', 'send', 'pending');
            const focusRevision = radio.revision;
            const { message } = await request(endpoint(thread), payload);
            if (!validMessage(message)) throw new RequestError(0);
            radio.sent(thread, message, focusRevision);
            sent = true;
            selectPlanning(thread, false);
            if (!Object.keys(destination).length) learning.suggest(thread, text);
            queued = isQueuedMessage(message);
            thread.historyRequest = null;
            thread.pendingHistoryEdge = null;
            if (!queued) {
                writeStorage(anchorKey(thread), null);
                if (thread.hasNewer) clearHistoryWindow(thread);
            }
            mergeMessage(thread, message);
            if (queued && thread.hasNewer) thread.messages.delete(message.id);
            else boundHistoryWindow(thread, 'newer');
            await attachments.clearDraft(thread, afterSpecialistSend(thread));
            forgetAttempt(thread);
            forgetDraftText(thread);
            skills.reset(thread);
            setSendFeedback(thread);
            if (thread === active) {
                input.value = '';
                renderHistory(thread, queued ? 'preserve' : 'end');
            }
            void loadConversations({ preserve: true });
        } catch (error) {
            sendFailure(thread, error, payload);
        } finally {
            const restoreFocus = document.activeElement === cancelUpload && thread === active;
            thread.uploadController = null;
            thread.sending = false;
            syncControls();
            if (restoreFocus && !form.hidden) send.focus({ preventScroll: true });
            if (thread === active) void refreshHistory(thread, { latest: sent && !queued });
        }
    }

    async function actOnQueue(thread, message, action) {
        const path = `${endpoint(thread)}/${encodeURIComponent(message.id)}`;
        let result;
        try {
            ({ message: result } = await request(`${path}/queue`, { action, revision: message.queue_revision }));
        } catch (error) {
            if (action === 'steer' || (error.status && error.status < 500)) throw error;
            const { message: observed } = await request(path);
            if (observed?.queue_removal !== action) throw error;
            result = observed;
        }
        if (!validMessage(result)) throw new RequestError(0);
        if (action === 'steer') thread.directingMessageId = message.id;
        mergeMessage(thread, result);
        if (thread === active) renderHistory(thread, 'preserve');
    }

    function queueFailure(error) {
        if (error.status === 401 || error.status === 403) return connectionMessage(error);
        if ((error.status === 404 && !error.code) || error.status === 405) {
            return 'O serviço Web não reconhece as ações da fila. Reinicie o serviço Web do portal para carregar a atualização e recarregue esta página.';
        }
        if (error.code === 'steer_unavailable') return 'O turno atual não aceita redirecionamento. A mensagem permanece na fila.';
        if (error.code === 'steer_mode_conflict') return 'O turno atual está em outro modo. A mensagem permanece na fila.';
        if (error.code === 'steer_specialist_conflict') return 'O turno atual tem outro destinatário ou trabalho. A mensagem permanece na fila.';
        if (['revision_conflict', 'conversation_busy', 'not_found'].includes(error.code)) {
            return 'A mensagem mudou ou já saiu da fila. Confira o estado atual.';
        }
        return 'Não foi possível confirmar a ação na fila. Confira o estado atual.';
    }

    async function chooseQueueAction(action) {
        const thread = active;
        const message = turnControls.selected(thread);
        if (!thread || !Number.isFinite(message?.queue_revision) || queueMenu.disabled) return;
        if (action === 'steer' && redirectQueued.disabled) return;
        queuePopover.hidePopover();
        if (action === 'edit') {
            await recoverDraft(thread, message, true);
            return;
        }
        thread.historyRequest = null;
        thread.pendingHistoryEdge = null;
        thread.queueAction = action;
        setSendFeedback(thread, action === 'steer' ? 'Direcionando mensagem…' : 'Descartando mensagem…', 'queue', 'pending');
        syncControls();
        try {
            await actOnQueue(thread, message, action);
            if (thread.sendFeedback?.kind === 'pending') setSendFeedback(thread);
            void loadConversations({ preserve: true });
        } catch (error) {
            setSendFeedback(thread, queueFailure(error), 'queue', 'error');
        } finally {
            thread.queueAction = undefined;
            if (thread === active) {
                syncControls();
                input.focus({ preventScroll: true });
                void refreshHistory(thread, { retrying: true });
            }
        }
    }

    async function recoverDraft(thread, message, queued = false) {
        await attachments.restoreDraft(thread);
        if (thread.deleted || thread.record.archived || thread.sending || thread.recoveringDraft) return;
        if (attachments.transcribing(thread)) return;
        if ((!queued || thread.queuePaused || message.specialist || thread.specialistDraft)
            && (thread.draft.trim() || thread.attachmentDraft.length || attachments.recorder.active(thread))) {
            setSendFeedback(thread, 'Conclua o rascunho atual antes de recuperar a mensagem.', 'send', 'warning');
            input.focus({ preventScroll: true });
            return;
        }
        if (queued && (thread.draft.trim() || thread.attachmentDraft.length) && planningSelected(thread) !== Boolean(message.planning)) {
            setSendFeedback(thread, 'Selecione o modo da mensagem na fila para juntá-la ao rascunho.', 'queue', 'warning');
            return;
        }
        const draftText = queued && thread.draft.trim() ? [message.text, thread.draft].filter(Boolean).join('\n\n') : message.text;
        const draftSkills = queued
            ? [...new Set([...(message.skill_ids ?? []), ...skills.selection(thread)])] : message.skill_ids;
        thread.recoveringDraft = true;
        if (queued) {
            thread.historyRequest = null;
            thread.pendingHistoryEdge = null;
        }
        syncControls();
        try {
            let contextChanged = false;
            if (queued && message.specialist?.specialist_project_id) {
                const {message: latest} = await request(endpoint(thread) + '/' + encodeURIComponent(message.id));
                if (!validMessage(latest) || latest.queue_revision !== message.queue_revision
                    || !sameSpecialist(latest.specialist, message.specialist)) throw new RequestError(409, 'revision_conflict');
                contextChanged = latest.specialist_context_changed;
            }
            if (!await specialists.confirmRecovery(thread, message.specialist, contextChanged)) return;
            if (thread.deleted || thread.record.archived || thread !== active) return;
            if (queued || message.attachments?.length) {
                setSendFeedback(thread, queued ? 'Preparando a edição da mensagem…' : 'Recuperando os anexos da mensagem…',
                    queued ? 'queue' : 'send', 'pending');
            }
            const { files, voiceNotes, recovered } = await attachments.recoverFiles(thread, message.attachments, message.voice_note_ids);
            if (thread.deleted || thread.record.archived) return;
            if (queued) await actOnQueue(thread, message, 'edit');
            const skillsRestored = await skills.recover(thread, draftSkills, draftText);
            if (thread.deleted || (!queued && thread.record.archived)) return;
            thread.specialistDraft = message.specialist ? {target:message.specialist, retained:true}
                : message.specialist_prompt ? {retained:true} : null;
            setDraft(thread, draftText);
            if (thread === active) input.value = thread.draft;
            forgetAttempt(thread);
            if (queued && message.reply_mode !== 'radio' && thread.replyMode !== 'radio') {
                thread.replyMode = message.reply_mode === 'audio' ? 'audio' : 'text';
            }
            const feedback = skillsRestored ? (queued ? '' : 'Mensagem recuperada no rascunho.')
                : 'Mensagem recuperada. Selecione novamente as skills indisponíveis.';
            setSendFeedback(thread, feedback, queued ? 'queue' : 'send', skillsRestored ? 'success' : 'warning');
            attachments.addFiles(thread, files, voiceNotes, { staged: queued ? recovered : [] });
            if (queued) void loadConversations({ preserve: true });
        } catch (error) {
            setSendFeedback(thread, queued ? queueFailure(error) : 'Não foi possível recuperar os anexos. Tente novamente.',
                queued ? 'queue' : 'send', 'error');
        } finally {
            thread.recoveringDraft = false;
            if (thread === active) {
                syncControls();
                input.focus({ preventScroll: true });
                if (queued) void refreshHistory(thread, { retrying: true });
            }
        }
    }

    search.addEventListener('input', () => {
        clearTimeout(searchTimer);
        catalogueRequest++;
        catalogueCursor = null;
        more.hidden = true;
        searchTimer = setTimeout(() => { void loadConversations(); }, 260);
    });
    create.addEventListener('click', () => openDraft());
    chat.querySelector('[data-chat-goal-open]').addEventListener('click', () => {
        if (!active) saveSelection(closedSelection);
    });
    more.addEventListener('click', () => { void loadConversations({ append: true }); });
    older.addEventListener('click', () => { void loadAdjacent('older'); });
    newer.addEventListener('click', () => { void loadAdjacent('newer'); });
    latest.addEventListener('click', loadLatest);
    timeline.addEventListener('scroll', onHistoryScroll, { passive: true });
    timeline.addEventListener('wheel', (event) => {
        if (event.ctrlKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
        // Uma janela curta pode chegar à borda sem produzir um evento de rolagem.
        if (event.deltaY < 0 && timeline.scrollTop < 1) pageAtHistoryEdge('older');
        else if (event.deltaY > 0 && distanceFromEnd() < 1) pageAtHistoryEdge('newer');
    }, { passive: true });
    window.addEventListener('pagehide', saveAnchor);
    function replyAudioUrl(thread, file) {
        return filesEndpoint(thread) + '/' + encodeURIComponent(file.id) + '?view=audio';
    }

    async function readReply(button) {
        const thread = active;
        const row = button.closest('[data-chat-message]');
        const id = row?.dataset.chatMessage;
        const entry = thread?.messageNodes.get(id);
        const player = entry?.replyAudio;
        if (!player || !thread.messages.has(id) || button.disabled) return;
        const reply = thread.messages.get(id);
        radio.cancel(reply.in_reply_to);
        if (player.hasSource) {
            player.toggle();
            return;
        }
        const originalAudio = reply.reply_mode !== 'radio' && row.querySelector('.chat-audio-card audio');
        const existing = originalAudio && thread.messages.get(id).attachments?.find(
            file => originalAudio.getAttribute('src') === replyAudioUrl(thread, file));
        if (existing) {
            originalAudio.pause();
            originalAudio.closest('.chat-audio-card').hidden = true;
            player.setSource(existing, replyAudioUrl(thread, existing));
            player.play();
            return;
        }
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
        player.notice('Preparando áudio…', { loading: true });
        const url = `${endpoint(thread)}/${encodeURIComponent(id)}`;
        try {
            let { message } = await request(endpoint(thread), { read_message_id: id });
            for (let attempt = 0; ; attempt += 1) {
                if (thread.deleted) return;
                if (mergeMessage(thread, message) && thread === active) renderHistory(thread);
                if (thread !== active || !row.isConnected) return;
                if (message.voice_state !== 'pending' || attempt >= 150) break;
                await new Promise(resolve => setTimeout(resolve, 1000));
                if (thread.deleted || thread !== active || !row.isConnected) return;
                ({ message } = await request(url));
            }
            if (message.voice_state === 'ready' && player.hasSource) player.play();
            else {
                player.notice(message.voice_state === 'pending' ? 'O áudio ainda está em preparação.'
                    : 'Não foi possível gerar o áudio.', { retryable: true });
            }
        } catch (error) {
            if (player.hasSource) return;
            if (error.code === 'voice_unavailable') {
                player.notice('A síntese de voz está desabilitada.', { configurable: true });
            } else {
                player.notice('Não foi possível preparar o áudio.', { retryable: true });
            }
        } finally {
            button.disabled = false;
            button.removeAttribute('aria-busy');
        }
    }

    history.addEventListener('click', (event) => {
        const read = event.target.closest('[data-chat-message-action="read"]');
        if (read) {
            void readReply(read);
            return;
        }
        const copy = event.target.closest('[data-chat-message-action="copy"]');
        if (copy) {
            const message = active?.messages.get(copy.closest('[data-chat-message]')?.dataset.chatMessage);
            if (message?.text?.trim()) void copyMessageText(copy, message.text);
            return;
        }
        const fork = event.target.closest('[data-chat-message-action="fork"]');
        if (fork) {
            void forkMessage(fork);
            return;
        }
        const resume = event.target.closest('[data-chat-turn-resume]');
        if (resume) {
            const message = active?.messages.get(resume.closest('[data-chat-message]')?.dataset.chatMessage);
            if (message) void resumeTurn(active, message);
            return;
        }
        const retryMessage = event.target.closest('[data-chat-message-retry]');
        const thread = active;
        const message = retryMessage && thread?.messages.get(retryMessage.dataset.chatMessageRetry);
        if (message && !thread.sending && !thread.recoveringDraft && !thread.record.archived) void recoverDraft(thread, message);
    });
    listRetry.addEventListener('click', async () => {
        await loadConversations({ preserve: true, background: false });
        if (listRetry.hidden && document.activeElement === document.body) searchOpen.focus({ preventScroll: true });
    });
    historyRetry.addEventListener('click', async () => {
        const thread = active;
        if (!thread) await loadConversations({ preserve: true, background: false });
        else if (thread.failedHistoryEdge) await loadAdjacent(thread.failedHistoryEdge);
        else await refreshHistory(thread, { retrying: true });
        if (historyRetry.hidden && document.activeElement === document.body) timeline.focus({ preventScroll: true });
    });
    for (const button of chat.querySelectorAll('[data-chat-show]')) {
        button.addEventListener('click', () => {
            showPanel(button.dataset.chatShow);
            if (button.dataset.chatShow === 'messages') void refreshHistory(active);
        });
    }
    fileClose.addEventListener('click', () => setFilesOpen(false));
    for (const button of chat.querySelectorAll('[data-chat-details-tab]')) {
        button.addEventListener('click', () => {
            if (!active || filesFromList) return;
            if (button.dataset.chatDetailsTab === 'changes') {
                if (telemetrySelection?.view !== 'changes') telemetrySelection = { ...telemetrySelection, view: 'changes' };
            } else {
                telemetrySelection = telemetrySelection?.trigger ? { ...telemetrySelection, view: 'files' } : undefined;
            }
            syncRegions();
        });
    }
    cancelUpload.addEventListener('click', () => {
        active?.uploadController?.abort();
    });
    regions.get('files').addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && !event.defaultPrevented) {
            event.preventDefault();
            setFilesOpen(false);
        }
    });
    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || event.repeat || !active
            || !chat.isConnected || !chat.getClientRects().length || document.querySelector('dialog:modal, #settings-drawer[role="dialog"]')) return;
        event.preventDefault();
        if ((desktopFilesOpen && chat.clientWidth <= 1060) || chat.dataset.chatPanel === 'files') setFilesOpen(false);
        else openDraft(newDraft.record.project_id || '');
    });
    chat.addEventListener('portal:chat-landing', () => {
        closeConversationMenu();
        clearSelection();
    });
    chat.addEventListener('portal:chat-linked', () => {
        closeConversationMenu();
        clearSelection();
        void loadConversations();
    });
    chat.addEventListener('portal:chat-project', ({ detail }) => {
        projects.chooseFilter(detail.project);
        openFromProject = detail.start;
        saveSelection(closedSelection);
        clearSelection();
        changeProjectFilter();
    });
    catalogue.addEventListener('click', (event) => {
        const pin = event.target.closest('[data-chat-live-pin]');
        if (pin) { void togglePin(conversations.get(pin.dataset.chatLivePin)); return; }
        const control = event.target.closest('[data-chat-thread]');
        if (!control) return;
        const thread = conversations.get(control.dataset.chatThread);
        if (sharing.isSelecting()) void sharing.choose(thread);
        else rememberThread(thread, true);
    });
    const openCustomize = bindConversationPreferences(chat, { save: updateConversation, connectionMessage });
    const openModel = bindModelPreferences(chat, {
        load: ({ refresh = false } = {}) => request(refresh ? '/api/conversations/options?refresh=1' : '/api/conversations/options'),
        save(thread, fields, revision) {
            if (thread.id) return updateConversation(thread, fields, revision);
            thread.executionPreferences = fields;
            thread.record = { ...thread.record, ...fields };
        },
        connectionMessage,
        projectDefaults: projects.defaults,
    });
    const learning = bindLearning(chat, composerThread, request, syncControls, selectLearning,
        (text, kind) => notifyChat(input, {text, kind}, {key:'memory-learning'}));
    modelShortcut.addEventListener('click', () => {
        if (!modelShortcut.disabled) openModel(composerThread());
    });
    const syncCatalogueMode = bindCatalogueMode(chat, changeCatalogue);
    const attachments = bindChatAttachments(chat, {
        getThread: composerThread,
        controlsChanged: syncControls,
        request,
        newId: newMessageId,
        legacyDraftText: (thread) => readStorage(legacyDraftKey(thread.id, thread.record.project_id)),
        draftRestored(thread, restored) {
            if (restored) {
                writeStorage(legacyDraftKey(thread.id, thread.record.project_id), null);
                if (thread.id && !restored.migrated) writeStorage(attemptKey(thread), null);
            }
            if (thread === composerThread() && chat.isConnected) input.value = thread.draft;
            reconcileAttempt(thread);
        },
        attachmentTextAdded(thread, caret) {
            writeStorage(legacyDraftKey(thread.id, thread.record.project_id), null);
            if (thread !== composerThread() || !chat.isConnected) return;
            input.value = thread.draft;
            if (caret !== undefined) {
                input.setSelectionRange(caret, caret);
                input.focus({ preventScroll: true });
            } else input.scrollTop = input.scrollHeight;
            if (!thread.id) saveSelection(closedSelection);
            skills.update(thread);
        },
        draftChanged(thread) {
            forgetAttempt(thread);
            if (thread.sendFeedback?.source === 'attachments' && thread.sendFeedback.kind !== 'pending') setSendFeedback(thread);
            if (thread === composerThread()) {
                if (!thread.id && thread.attachmentDraft.length) saveSelection(closedSelection);
                syncControls();
            }
        },
        draftFeedback: (thread, message, kind = 'error') => setSendFeedback(thread, message, 'attachments', kind),
        storageFeedback(thread, message) {
            if (message || thread.sendFeedback?.source === 'draft-storage') {
                setSendFeedback(thread, message, 'draft-storage', 'warning');
            }
        },
    });
    const sharedDrafts = typeof BroadcastChannel === 'function'
        ? new BroadcastChannel(`onmyoji.chat.share.${chat.dataset.chatDraftScope}`) : null;
    sharedDrafts?.addEventListener('message', ({ data: { conversation, project } }) => {
        const thread = conversation ? conversations.get(conversation) : drafts.get(project || '');
        if (!chat.isConnected || !thread || thread.sending || thread.recoveringDraft || thread.queueAction
            || attachments.busy(thread)) return;
        void attachments.restoreDraft(thread, true)?.then(sharing.sync);
        syncControls();
    });
    const sharing = bindChatSharePicker(chat, {
        draftFor,
        draftReady: attachments.restoreDraft,
        async projectChoices() {
            await projects.load();
            return { options: projects.choices(), selected: projects.defaultProject() };
        },
        showList() {
            changeCatalogue(false, false);
            showPanel('threads', false);
            catalogue.scrollTop = 0;
        },
        openDraft(thread) {
            if (thread.id) {
                rememberThread(thread, true);
                input.focus({ preventScroll: true });
            } else openDraft(thread.record.project_id || '');
            status.textContent = 'Compartilhamento adicionado ao rascunho.';
        },
        addShare: addShareToDraft,
    });
    if (call) {
        function syncCall() {
            call.hidden = !nativeAvailable('voiceCall');
            call.title = nativeState().call ? 'Voltar à ligação' : 'Ligar';
            call.setAttribute('aria-label', call.title);
        }
        void nativeReady().then(syncCall);
        const detach = onNativeEvent('state', syncCall);
        chat.closest('[data-portal-chat]')?.addEventListener('portal:chat-discard', detach, { once: true });
        call.addEventListener('click', async () => {
            const thread = composerThread();
            if (attachments.busy(thread) || call.disabled) return;
            const draft = {
                conversation_id: thread.id || '',
                title: thread.title || 'Nova conversa',
                project_id: thread.record.project_id || '',
                ...thread.executionPreferences,
                learning_mode: thread.shortcutLearningMode ?? thread.learningMode,
                skill_ids: skills.selection(thread),
                planning: planningSelected(thread),
                ...specialistFields(thread),
            };
            call.disabled = true;
            try { await nativeCall('voice.start', draft); }
            catch (error) { showChatFeedback(composerFeedback, error.message, 'warning'); }
            finally { if (chat.isConnected) syncControls(); }
        });
    }
    const openLifecycle = bindConversationLifecycle(chat, { apply: applyLifecycle, completed: finishLifecycle, failure: lifecycleFailure });
    function chooseLifecycle(action, thread = active) {
        if (!thread || thread.deleted || thread.mutating || thread.sending || thread.recoveringDraft) return;
        openLifecycle(action, thread, thread.title, thread.record.revision);
    }
    bindChatShortcuts(chat, input, {
        archive: () => { if (!active?.record.archived) chooseLifecycle('archive'); },
        model: () => modelShortcut.click(),
        'oldest-unread': openOldestUnread,
        'new-conversation': () => openDraft(),
        'new-conversation-learning-off': () => openDraft(undefined, 'off'),
    });
    const exportConversation = bindConversationExport(chat, () => active && readConversationForExport(endpoint(active), request));
    function selectReplyMode(mode) {
        if (!active?.voiceAvailable || active.sending || active.record.archived) return;
        active.replyMode = mode;
        if (mode !== 'radio') radio.disable(active);
        writeStorage(`onmyoji.chat.voice.${active.id}`, mode === 'text' ? null : mode);
        const text = mode === 'radio' ? 'Modo rádio ativo. As próximas respostas tocarão com a conversa em foco.'
            : mode === 'audio' ? 'Respostas em texto e áudio, com reprodução manual.' : 'Respostas em texto.';
        notifyChat(conversationMenu, { kind: 'info', text }, { key: 'chat-voice' });
        syncControls();
    }
    const closeConversationMenu = bindConversationMenu(chat, {
        export: exportConversation,
        learning: () => learning.open(),
        rename: openRename,
        files: () => setFilesOpen(true),
        model: () => { if (active && !active.mutating) openModel(active); },
        customize: () => { if (active && !active.mutating) openCustomize(active); },
        text: () => selectReplyMode('text'),
        voice: () => selectReplyMode('audio'),
        radio: () => selectReplyMode('radio'),
        unread: () => void markUnread(active),
        archive: () => chooseLifecycle('archive'),
        restore: () => chooseLifecycle('restore'),
        delete: () => chooseLifecycle('delete'),
    });
    const { close: closeThreadContextMenu, sync: syncThreadContextMenu } = bindThreadContextMenu(chat, {
        findThread: (id) => conversations.get(id),
        isArchived: (thread) => thread.record.archived,
        isBusy: (thread) => Boolean(thread.mutating || thread.sending || thread.recoveringDraft),
        actions: {
            rename: openRename,
            files: (thread, button) => setFilesOpen(true, thread, button),
            unread: (thread) => void markUnread(thread),
            archive: (thread) => chooseLifecycle('archive', thread),
            restore: (thread) => chooseLifecycle('restore', thread),
            delete: (thread) => chooseLifecycle('delete', thread),
        },
    });
    bindThreadSwipe(chat, { findThread: (id) => conversations.get(id), chooseAction: chooseLifecycle });
    restoreArchived.addEventListener('click', () => chooseLifecycle('restore'));
    renameInput.addEventListener('input', () => {
        if (renameInput.hasAttribute('aria-invalid')) notifyChat(renameInput, null, { key: 'chat-rename', dialog: renameDialog });
    });
    renameCancel.addEventListener('click', () => renameDialog.close());
    renameDialog.addEventListener('close', () => {
        if (!renameDialog.open) renameTarget = undefined;
    });
    renameDialog.addEventListener('cancel', (event) => {
        if (renameSave.disabled) event.preventDefault();
    });
    renameForm.addEventListener('submit', saveTitle);
    input.addEventListener('input', () => {
        const draft = composerThread();
        setDraft(draft, input.value);
        if (!draft.id && draft.draft) saveSelection(closedSelection);
        if (draft.attempt && input.value.trim() !== draft.attempt.text) forgetAttempt(draft);
        skills.update(draft);
        syncControls();
    });
    input.addEventListener('keydown', (event) => {
        if (skills.keydown(event)) return;
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            form.requestSubmit(send);
        }
    }, true);
    form.addEventListener('submit', submitMessage);
    planningToggle.addEventListener('click', () => {
        if (planningToggle.getAttribute('aria-disabled') === 'true') return;
        const draft = composerThread();
        selectPlanning(draft, !planningSelected(draft));
        if (!draft.id && planningSelected(draft)) saveSelection(closedSelection);
        syncControls();
    });
    queuePopover.addEventListener('click', (event) => {
        const action = event.target.closest('[data-chat-queue-action]')?.dataset.chatQueueAction;
        if (action) void chooseQueueAction(action);
    });
    document.addEventListener('keydown', (event) => {
        if (!chat.isConnected || event.key !== 'Escape' || event.defaultPrevented || event.isComposing
            || !queuePopover.matches(':popover-open')) return;
        event.preventDefault();
        queuePopover.hidePopover();
        queueMenu.focus({ preventScroll: true });
    }, true);
    media.addEventListener('change', () => {
        syncThreadSelection();
        const panel = chat.dataset.chatPanel;
        if (!media.matches && panel === 'files') {
            desktopFilesOpen = true;
            showPanel('messages', false);
        } else if (media.matches && desktopFilesOpen && telemetrySelection) {
            desktopFilesOpen = false;
            showPanel('files', false);
        } else {
            navigatePanel(panel);
            syncRegions();
        }
    });
    if (typeof ResizeObserver === 'function') new ResizeObserver(syncRegions).observe(chat);
    const refreshVisibleHistory = (event) => {
        if (!chat.isConnected || !chat.getClientRects().length) {
            browser.setVisible(false);
            attachments.recorder.leave();
            telemetry.dismissDiff(false);
            goals.close();
            projects.close();
            specialists.close();
            skills.hide();
            extensionsExpiry = 0;
            return;
        }
        if (document.hidden) return;
        browser.setVisible(!regions.get('messages').inert);
        void specialists.load(Boolean(event));
        markVisibleReplyRead();
        if (connected && !catalogueLoading && (event || Date.now() >= cataloguePollAfter)) {
            void loadConversations({ preserve: true });
        }
        if (!connected && !catalogueLoading && Number.isFinite(catalogueReconnectAt)
            && (event || Date.now() >= catalogueReconnectAt)) void loadConversations({ preserve: true });
        if (media.matches && chat.dataset.chatPanel !== 'messages' && !telemetrySelection) return;
        if (event || !active?.pollAfter || Date.now() >= active.pollAfter) void refreshHistory(active, { background: true });
    };
    document.addEventListener('visibilitychange', refreshVisibleHistory);
    document.addEventListener('portal:section', refreshVisibleHistory);
    window.addEventListener('online', refreshVisibleHistory);
    setInterval(refreshVisibleHistory, 2200);
    syncCatalogueMode(archivedCatalogue);
    void specialists.load();
    input.value = newDraft.draft;
    void attachments.restoreDraft(newDraft);
    syncControls();
    showPanel(chat.dataset.chatPanel, false);
    void loadConversations();
    void sharing.show();
}
