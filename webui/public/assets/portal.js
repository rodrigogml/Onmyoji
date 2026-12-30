import { clearPortalNotifications, showPortalNotification as notify, showRenderedNotifications } from './portal-notifications.js';
import { openChatList, portalSection } from './chat-navigation.js';
import { createUpdateProgress } from './update-progress.js';
import { createKeepassLifecycle } from './keepass-lifecycle.js';
import { initializeDaemon } from './daemon-controls.js';
import './portal-media.js';

(() => {
    if (typeof fetch !== 'function') return;

    const formSelector = 'form[data-portal-form]';
    const cloudflareCatalogDialogSelector = 'dialog:is([data-cloudflare-account-dialog], [data-cloudflare-zone-dialog], [data-cloudflare-tunnel-dialog])';
    const dirty = new WeakSet();
    const dialogTriggers = new WeakMap();
    const dialogValues = new WeakMap();
    const replacedUpdateDialogs = new WeakSet();
    const pollFailures = new Map();
    const reportedActions = new Set();
    const main = document.getElementById('main-content');
    const shell = document.querySelector('[data-settings-shell]');
    if (!main || !shell) return;
    const discardDialog = document.getElementById('portal-discard-changes');
    let discardTarget;

    function editableValues(form) {
        return JSON.stringify([...form.querySelectorAll('input:not([type="hidden"]), select, textarea')].map((field) =>
            field.matches('input[type="checkbox"], input[type="radio"]') ? field.checked : field.value));
    }

    function rememberDialogValues(form) {
        if (form?.hasAttribute('data-portal-guard-unsaved')) dialogValues.set(form, editableValues(form));
    }

    function canCloseDialog(dialog) {
        const form = dialog?.querySelector('form[data-portal-guard-unsaved]');
        if (!form) return true;
        if (form.hasAttribute('data-portal-form-busy')) return false;
        if (!dialogValues.has(form) || dialogValues.get(form) === editableValues(form)) return true;
        if (!discardDialog.open) {
            discardTarget = dialog;
            discardDialog.returnValue = '';
            discardDialog.showModal();
        }
        return false;
    }

    // Resolva a escolha no envio. Um segundo Escape pode reabrir o diálogo antes do evento close.
    discardDialog.addEventListener('submit', (event) => {
        event.preventDefault();
        const dialog = discardTarget;
        const choice = event.submitter?.value || 'keep';
        discardTarget = undefined;
        discardDialog.close(choice);
        if (choice === 'discard' && dialog?.open) dialog.close();
    });
    discardDialog.addEventListener('close', () => {
        if (!discardDialog.open) discardTarget = undefined;
    });
    document.addEventListener('portal:form-ready', ({ target }) => rememberDialogValues(target));
    const fittedDialogSelector = 'dialog[data-portal-fit-viewport][open]';
    const visualViewport = window.visualViewport;
    let dialogFitFrame;

    function fitOpenDialog() {
        if (!visualViewport || dialogFitFrame || !main.querySelector(fittedDialogSelector)) return;
        dialogFitFrame = requestAnimationFrame(() => {
            dialogFitFrame = null;
            const dialog = main.querySelector(fittedDialogSelector);
            if (!dialog || Math.abs(visualViewport.scale - 1) > 0.01) return;
            const { height, offsetTop } = visualViewport;
            dialog.style.setProperty('--portal-viewport-top', `${offsetTop}px`);
            dialog.style.setProperty('--portal-viewport-center', `${offsetTop + height / 2}px`);
            dialog.style.setProperty('--portal-viewport-height', `${height}px`);
            const field = document.activeElement;
            const body = field instanceof HTMLInputElement && dialog.contains(field) ? field.closest('.portal-dialog-body') : null;
            if (!body) return;
            const visible = body.getBoundingClientRect();
            const control = field.getBoundingClientRect();
            if (control.top < visible.top + 4) body.scrollBy({ top: control.top - visible.top - 4, behavior: 'instant' });
            else if (control.bottom > visible.bottom - 4) body.scrollBy({ top: control.bottom - visible.bottom + 4, behavior: 'instant' });
        });
    }

    visualViewport?.addEventListener('resize', fitOpenDialog);
    visualViewport?.addEventListener('scroll', fitOpenDialog);
    document.addEventListener('toggle', (event) => {
        if (event.newState === 'open' && event.target.matches?.(fittedDialogSelector)) fitOpenDialog();
    }, true);
    document.addEventListener('focusin', (event) => {
        if (event.target.closest(fittedDialogSelector)) fitOpenDialog();
    });

    const updateProgress = createUpdateProgress(main, (message) =>
        notify({ kind: 'error', text: message }, { key: 'update:status', passive: true }));
    const sectionLoading = document.createElement('div');
    sectionLoading.setAttribute('data-portal-section-loading', '');
    sectionLoading.setAttribute('role', 'status');
    main.prepend(sectionLoading);
    let chatView = null;
    let navigation;
    let navigationSection;
    let running = false;
    let pollTimer;
    let updateCheck;
    let deferredUpdatePanel;
    let continueUpdateGuide = false;
    let preservingLocalChanges = false;
    let busyButtonId = null;
    let ignoredUpdateResult = '';
    const keepass = createKeepassLifecycle((view) => {
        if (!navigation && view.isConnected) void navigate(new URL(location.href), false);
    });

    function setButtonBusy(button, busy) {
        button.disabled = busy;
        button.toggleAttribute('data-portal-busy', busy);
        if (busy) button.form?.setAttribute('aria-busy', 'true');
        else button.form?.removeAttribute('aria-busy');
    }

    function clearUpdateResult() {
        const jobId = main.querySelector('[data-update-progress]')?.dataset.jobId;
        if (jobId) {
            ignoredUpdateResult = `update:job:${jobId}`;
            notify(null, { key: ignoredUpdateResult });
        }
        notify(null, { key: 'update:status' });
    }

    function closeUpdateDialogForReplacement(dialog) {
        replacedUpdateDialogs.add(dialog);
        dialog.close();
    }

    function reopenUpdateGuide() {
        if (!continueUpdateGuide || navigation || currentSection() !== 'git' || main.querySelector('dialog[open]')) return;
        const dialog = main.querySelector('dialog[data-update-guide-dialog]');
        if (!dialog) return;
        if (preservingLocalChanges && dialog.dataset.updateGuideStage === 'merge') return;
        const trigger = document.getElementById('update-guide-trigger');
        if (!trigger || trigger.disabled || trigger.dataset.portalShowDialog !== dialog.id) {
            continueUpdateGuide = false;
            return;
        }
        dialogTriggers.set(dialog, trigger);
        dialog.showModal();
    }

    function showFormProgress(form, trigger, dialog) {
        const triggerFooter = trigger?.closest('.form-footer');
        const container = dialog?.open && (!dialog.contains(form) || dialog.hasAttribute('data-cloudflare-remote-delete-dialog'))
            ? dialog.querySelector('.portal-dialog-body') ?? dialog
            : (triggerFooter && !triggerFooter.closest('dialog:not([open])') ? triggerFooter
                : form.querySelector('.form-footer') ?? (form.hidden ? form.parentElement : form));
        const status = document.createElement('span');
        status.className = 'portal-progress';
        status.setAttribute('data-portal-form-loading', '');
        status.setAttribute('role', 'status');
        status.textContent = trigger?.dataset.portalPending || form.dataset.portalPending || 'Processando…';
        container.prepend(status);
        return status;
    }

    function fetchPortal(url, options = {}) {
        const headers = new Headers(options.headers);
        headers.set('Accept', 'application/json');
        return fetch(url, { ...options, mode: 'same-origin', credentials: 'same-origin', redirect: 'error',
            headers, cache: 'no-store',
        }).then(response => response.status === 401
            ? response.json().then(reply => ({ ...reply, expiredSession: true }))
            : response.json());
    }

    const tunnelHealthSelector = '[data-cloudflare-tunnel-live-status]';
    async function refreshTunnelHealth() {
        const page = document.querySelector('#portal-view[data-portal-view="cloudflare"]');
        const panel = page?.querySelector('#cloudflare-panel-tuneis:not([hidden])');
        const records = panel?.querySelector('#cloudflare-tunnels');
        if (document.hidden || !panel || page.hidden || panel.querySelector('dialog[open]')
            || !records?.querySelector(tunnelHealthSelector)) return;
        try {
            const reply = await fetchPortal('?section=cloudflare&tab=tuneis&tunnel-health=1', { signal: AbortSignal.timeout(8000) });
            if (!reply.ok || !reply.markup || !records.isConnected || page.hidden || panel.hidden || panel.querySelector('dialog[open]')) return;
            const next = new DOMParser().parseFromString(reply.markup, 'text/html');
            for (const current of records.querySelectorAll(tunnelHealthSelector)) {
                const row = current.closest('tr[id]');
                const health = row && next.getElementById(row.id)?.querySelector(tunnelHealthSelector);
                if (!health) continue;
                current.dataset.tunnelHealth = health.dataset.tunnelHealth;
                if (health.hasAttribute('title')) current.title = health.title;
                else current.removeAttribute('title');
                if (current.innerHTML !== health.innerHTML) current.replaceChildren(...health.childNodes);
            }
        } catch {
            // A próxima consulta atualiza o indicador de saúde.
        }
    }
    window.setInterval(refreshTunnelHealth, 20000);

    function fieldKey(element) {
        if (!element.name || element.type === 'hidden' || !element.form) return '';
        const form = element.form;
        const key = form.id || [...form.querySelectorAll('input[type="hidden"]')]
            .filter((field) => !['csrf', 'revision', 'confirm'].includes(field.name))
            .map((field) => `${field.name}=${field.value}`).join('&');
        return key ? `${key}::${element.name}::${['radio', 'checkbox'].includes(element.type) ? element.value : ''}` : '';
    }

    function replacePart(current, next, submittedForm) {
        const controls = 'input:not([type="hidden"]),select,textarea,button';
        const fields = new Map([...next.querySelectorAll(controls)].map((field) => [fieldKey(field), field]));
        const active = document.activeElement;
        let focusTarget = null;
        for (const previous of current.querySelectorAll(controls)) {
            const key = fieldKey(previous);
            const replacement = previous.id ? [...next.querySelectorAll('[id]')].find((field) => field.id === previous.id) : fields.get(key);
            if (replacement && !previous.matches('input[type="password"], input[type="file"], [data-portal-secret]')
                && previous.form !== submittedForm && dirty.has(previous)) {
                if (['radio', 'checkbox'].includes(previous.type)) replacement.checked = previous.checked;
                else if (!(replacement instanceof HTMLSelectElement) || [...replacement.options].some((option) => option.value === previous.value)) {
                    replacement.value = previous.value;
                }
                dirty.add(replacement);
            }
            if (previous === active) focusTarget = replacement ?? null;
        }
        const disclosures = new Map([...current.querySelectorAll('details[id]')].map((item) => [item.id, item.open]));
        for (const item of next.querySelectorAll('details[id]')) {
            if (disclosures.has(item.id)) item.open = disclosures.get(item.id);
        }
        current.replaceWith(next);
        if (active && current.contains(active) && !next.closest('[hidden]')) {
            focusTarget ??= next.querySelector('button:not([disabled]), a[href], input:not([type="hidden"]):not([disabled])');
            focusTarget?.focus({ preventScroll: true });
        }
    }

    function syncSystemUpdateLabel() {
        const indicator = document.querySelector('[data-update-indicator][data-update-state="available"]');
        const link = main.querySelector('[data-system-update="available"]');
        if (indicator && link) {
            link.title = indicator.title;
            link.setAttribute('aria-label', indicator.title + '. Abrir atualização do sistema');
        }
    }

    function applyFragments(reply, form, action, passive = false) {
        if (!reply.markup || !Array.isArray(reply.fragments)) return;
        const next = new DOMParser().parseFromString(reply.markup, 'text/html');
        for (const name of reply.fragments) {
            if (typeof name !== 'string' || !/^[a-z][a-z0-9-]*$/.test(name)) continue;
            const current = document.getElementById(name);
            const replacement = next.getElementById(name);
            if (current?.dataset.portalFragment === name && replacement?.dataset.portalFragment === name) {
                if (name === 'portal-view' && !keepass.canPresent(replacement)) continue;
                if (name === 'portal-update') {
                    if (currentSection() === 'git') replacement.querySelector('[data-update-indicator]')?.setAttribute('aria-current', 'page');
                    else replacement.querySelector('[data-update-indicator]')?.removeAttribute('aria-current');
                }
                if (name === 'portal-settings-panel' && next.querySelector('[data-portal-view]')?.dataset.portalView !== currentSection()) continue;
                if (name === 'portal-settings-panel' && currentSection() === 'git' && !action) {
                    for (const key of ['update:refresh', 'update:status']) {
                        if (!replacement.querySelector(`[data-portal-notification-key="${key}"]`)) notify(null, { key });
                    }
                }
                if (name === 'portal-settings-panel' && currentSection() === 'git') {
                    deferredUpdatePanel = null;
                    const guide = current.querySelector('dialog[data-update-guide-dialog][open]');
                    if (guide) closeUpdateDialogForReplacement(guide);
                }
                replacePart(current, replacement, form);
                if (name === 'portal-view') {
                    if (form?.id === 'mcp-nfse-form' && replacement.dataset.portalNfseVault) {
                        const locationUrl = new URL(location.href);
                        locationUrl.searchParams.set('vault_profile', replacement.dataset.portalNfseVault);
                        if (locationUrl.href !== location.href) history.replaceState(history.state, '', locationUrl);
                    }
                    keepass.observe(replacement);
                    localizeScheduleTimes(replacement);
                    const followup = !passive && action && replacement.querySelector('dialog[data-portal-open-on-refresh]');
                    if (followup instanceof HTMLDialogElement && !main.querySelector('dialog[open]')) {
                        const trigger = replacement.querySelector(`#${CSS.escape(followup.dataset.portalOpenOnRefresh)}`);
                        if (trigger) dialogTriggers.set(followup, trigger);
                        followup.showModal();
                    }
                }
            }
        }
        syncSystemUpdateLabel();
        syncTabs(action, passive);
        updateProgress.sync();
        reopenUpdateGuide();
    }

    function currentSection() {
        return document.getElementById('portal-view')?.dataset.portalView;
    }

    const scheduleTimeFormat = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'medium' });
    function localizeScheduleTimes(view) {
        for (const time of view?.querySelectorAll('time[data-schedule-time]') ?? []) {
            const instant = new Date(time.dateTime);
            if (Number.isFinite(instant.getTime())) time.textContent = scheduleTimeFormat.format(instant);
        }
    }

    function currentDestination() {
        const section = currentSection();
        const instructionFile = document.querySelector('[data-developer-instructions]')?.dataset.file;
        if (section === 'developer-instructions' && instructionFile) return `${section}:${instructionFile}`;
        const notes = document.querySelector('#portal-view [data-notes-location]')?.dataset.notesLocation;
        if (section === 'notas' && notes) return `${section}:${notes}`;
        const schedules = document.getElementById('portal-view')?.dataset.schedulesLocation;
        if (section === 'agendamentos' && schedules) return `${section}:${schedules}`;
        if (section === 'conversas' && document.querySelector('#portal-view [data-chat-landing]')) return '/';
        const skill = document.getElementById('portal-view')?.dataset.portalSkill;
        if (section === 'skills' && skill) return 'skills:' + skill;
        const vault = document.getElementById('portal-view')?.dataset.portalNfseVault;
        if (section === 'mcp-nfse' && vault) return `${section}:${vault}`;
        if (section === 'eccovox') return section + ':' + document.getElementById('portal-view').dataset.portalEccovoxChannel;
        const profile = document.getElementById('keepass-profiles')?.dataset.keepassProfile;
        return section === 'keepass' && profile ? section + ':' + profile : section;
    }

    function urlDestination(url) {
        if (!url.searchParams.has('section')) return '/';
        const section = portalSection(url);
        if (section === 'eccovox') return section + ':' + (url.searchParams.get('channel') === 'telegram' ? 'telegram' : 'web');
        if (section === 'agendamentos') {
            const tab = url.searchParams.get('schedules_tab');
            return tab === 'service' ? `${section}:service`
                : `${section}:${url.searchParams.get('schedules_page') || '1'}:${url.searchParams.get('schedule') || ''}`;
        }
        const identifier = section === 'keepass' ? url.searchParams.get('profile')
            : section === 'developer-instructions' ? url.searchParams.get('file')
            : section === 'skills' ? url.searchParams.get('skill')
            : section === 'notas' ? (url.searchParams.get('notas_view') === 'lixeira' ? 'lixeira'
                : /^[0-9a-f]{32}$/.test(url.searchParams.get('nota') ?? '') ? url.searchParams.get('nota') : null)
            : section === 'mcp-nfse' ? url.searchParams.get('vault_profile') : null;
        return identifier ? section + ':' + identifier : section;
    }

    let skillsView;
    let skillsEditor;
    let skillsHistoryIndex;
    let stopSkillPublications;
    let stopSkillCatalog;
    let notesView;
    let notesEditor;
    let notesHistoryIndex;
    let notesLocation;
    let instructionsView;
    let instructionsEditor;
    let instructionsLocation;
    let instructionsHistoryIndex;

    async function initializeInstructions(view) {
        if (instructionsView === view) return;
        instructionsEditor?.destroy();
        instructionsEditor = undefined;
        instructionsView = view;
        const workspace = view?.querySelector('[data-developer-instructions]');
        if (!workspace) return;
        instructionsLocation = location.href;
        instructionsHistoryIndex = window.navigation?.currentEntry?.index;
        try {
            const { mountDeveloperInstructions } = await import(workspace.dataset.module);
            if (instructionsView !== view || !workspace.isConnected) return;
            instructionsEditor = mountDeveloperInstructions(workspace, document.querySelector('script[type="importmap"]')?.nonce || '');
        } catch {
            if (workspace.isConnected) workspace.querySelector('[data-instructions-status]').textContent = 'Não foi possível carregar Developer Instructions. Recarregue a página.';
        }
    }

    async function initializeNotes(view) {
        if (notesView === view) return;
        notesEditor?.destroy();
        notesEditor = undefined;
        notesView = view;
        const workspace = view?.querySelector('[data-notes-workspace]');
        if (!workspace) return;
        notesHistoryIndex = window.navigation?.currentEntry?.index;
        notesLocation = location.href;
        try {
            const { mountNotes } = await import('/assets/notes.js');
            if (notesView !== view || !view.isConnected) return;
            notesEditor = mountNotes(workspace, {
                nonce: document.querySelector('script[type="importmap"]')?.nonce || '',
                open: (url) => navigate(new URL(url, location.href), true),
            });
        } catch {
            if (notesView === view && view.isConnected) {
                workspace.querySelector('[data-notes-status]').textContent = 'Não foi possível carregar Notas. Recarregue a página.';
            }
        }
    }

    function rememberSkillsLocation() {
        skillsHistoryIndex = window.navigation?.currentEntry?.index;
    }

    function restoreSkillsLocation(editor) {
        const index = window.navigation?.currentEntry?.index;
        if (index >= 0 && skillsHistoryIndex >= 0 && index !== skillsHistoryIndex) {
            history.go(skillsHistoryIndex - index);
        } else {
            editor.restoreLocation();
        }
    }

    async function navigateSkillsFile(editor, url, push) {
        const accepted = await editor.focusLocation(url);
        if (skillsEditor !== editor) return;
        if (!accepted) {
            if (!push) restoreSkillsLocation(editor);
            return;
        }
        if (push && location.href !== url.href) history.pushState(history.state, '', url);
        rememberSkillsLocation();
    }

    async function initializeSkills(view) {
        if (skillsView === view) return;
        skillsView = view;
        skillsEditor?.destroy();
        skillsEditor = null;
        skillsHistoryIndex = undefined;
        stopSkillPublications?.();
        stopSkillPublications = null;
        stopSkillCatalog?.();
        stopSkillCatalog = null;
        const catalog = view?.querySelector('[data-skills-list]');
        const editor = view?.querySelector('[data-skills-editor]');
        if (!catalog && !editor) return;
        try {
            if (catalog) {
                const { mountSkillsPublication } = await import('/assets/skills-publication.js');
                if (skillsView !== view || !view.isConnected) return;
                stopSkillPublications = mountSkillsPublication(catalog);
                const create = view.querySelector('[data-skills-create]');
                if (create || catalog.querySelector('[data-skills-metadata]')) {
                    const { mountSkillsCatalog } = await import('/assets/skills-catalog.js');
                    if (skillsView !== view || !view.isConnected) return;
                    stopSkillCatalog = mountSkillsCatalog(catalog, {
                        create,
                        onCreated: async (id) => {
                            await navigate(new URL('?section=skills', location.href), false);
                            document.querySelector(`[data-skill-publication="${CSS.escape(id)}"] .skills-card-actions a`)?.focus();
                        },
                    });
                }
            }
            if (editor) {
                const { mountSkills } = await import('/assets/skills-editor.js');
                if (skillsView !== view || !view.isConnected) return;
                editor.dataset.editorNonce = document.querySelector('script[type="importmap"]')?.nonce || '';
                const controller = await mountSkills(editor, { onLocationChange: rememberSkillsLocation });
                if (skillsView === view && view.isConnected) {
                    skillsEditor = controller;
                    rememberSkillsLocation();
                } else {
                    controller.destroy();
                }
            }
        } catch {
            if (skillsView === view && view.isConnected) {
                const workspace = view.querySelector('[data-skills-workspace]');
                if (workspace) workspace.textContent = 'O editor não carregou. Recarregue a página para tentar novamente.';
                notify({ kind: 'error', text: 'Não foi possível carregar os controles de Skills.' });
            }
        }
    }

    async function initializeChat(view) {
        if (!view?.dataset.portalChat || view.dataset.portalChatStarted || view.dataset.portalChatLoading) return;
        const chat = view.querySelector('[data-chat]');
        if (!chat) return;
        const wasInert = chat.inert;
        view.dataset.portalChatLoading = 'true';
        chat.inert = true;
        try {
            const module = await import(view.dataset.portalChatModule
                || (view.dataset.portalChat === 'live' ? '/assets/chat-live.js' : '/assets/chat.js'));
            chat.inert = wasInert;
            module.initializeChat(chat);
            view.dataset.portalChatStarted = 'true';
        } catch {
            chat.inert = wasInert;
            if (view.isConnected) notify({ kind: 'error', text: 'Falha ao carregar as conversas. Recarregue a página para tentar novamente.' });
        } finally {
            delete view.dataset.portalChatLoading;
        }
    }

    async function initializeProjects(view) {
        const workspace = view?.querySelector('[data-projects-workspace]');
        if (!workspace || workspace.dataset.started) return;
        workspace.dataset.started = 'true';
        try {
            const { initializeProjectsPage } = await import(workspace.dataset.module);
            if (workspace.isConnected) initializeProjectsPage(workspace);
        } catch {
            delete workspace.dataset.started;
            if (workspace.isConnected) notify({ kind: 'error', text: 'Falha ao carregar Projetos.' });
        }
    }

    async function initializeTasks(view) {
        const workspace = view?.querySelector('[data-tasks-workspace]');
        if (!workspace || workspace.dataset.started) return;
        workspace.dataset.started = 'true';
        try {
            const { initializeTasksPage } = await import(workspace.dataset.module);
            if (workspace.isConnected) initializeTasksPage(workspace);
        } catch {
            delete workspace.dataset.started;
            if (workspace.isConnected) notify({ kind: 'error', text: 'Falha ao carregar Tarefas.' });
        }
    }

    function finishNavigation(controller) {
        if (navigation !== controller) return;
        navigation = null;
        navigationSection = null;
        sectionLoading.textContent = '';
        const view = document.getElementById('portal-view');
        if (view) {
            if (keepass.canPresent(view)) view.hidden = false;
            view.removeAttribute('aria-busy');
        }
        schedulePoll();
    }

    async function navigate(url, push) {
        const view = document.getElementById('portal-view');
        const previousDestination = currentDestination();
        const editor = skillsEditor ?? notesEditor ?? instructionsEditor;
        const destination = urlDestination(url);
        if (push && notesEditor && destination === previousDestination) return;
        if ((destination !== previousDestination || editor === instructionsEditor) && editor?.isDirty() && !await editor.confirmLeave()) {
            if (!push && skillsEditor === editor) restoreSkillsLocation(editor);
            if (!push && notesEditor === editor) {
                const index = window.navigation?.currentEntry?.index;
                if (index >= 0 && notesHistoryIndex >= 0 && index !== notesHistoryIndex) history.go(notesHistoryIndex - index);
                else history.pushState(history.state, '', notesLocation);
            }
            if (!push && instructionsEditor === editor) {
                const index = window.navigation?.currentEntry?.index;
                if (index >= 0 && instructionsHistoryIndex >= 0 && index !== instructionsHistoryIndex) history.go(instructionsHistoryIndex - index);
                else history.pushState(history.state, '', instructionsLocation);
            }
            return;
        }
        navigation?.abort();
        const navigationFeedback = { key: 'navigation', retry: () => navigate(url, push) };
        notify(null, navigationFeedback);
        const controller = new AbortController();
        navigation = controller;
        navigationSection = portalSection(url);
        const headers = keepass.leaving(view, navigationSection);
        view.setAttribute('aria-busy', 'true');
        clearTimeout(pollTimer);
        const loading = setTimeout(() => {
            if (navigation !== controller) return;
            view.hidden = true;
            sectionLoading.textContent = 'Carregando seção…';
        }, 180);
        try {
            const requestUrl = new URL(url);
            if (['mcp-nfse', 'mcp-vintem'].includes(navigationSection)
                && document.documentElement.dataset.keepassEntryPathReady === '1') {
                requestUrl.searchParams.set('keepass_entry_path', '1');
            }
            const reply = await fetchPortal(requestUrl, { signal: controller.signal, headers });
            if (navigation !== controller) return;
            if (reply.expiredSession && url.origin === location.origin && navigationSection === 'conversas'
                && /^[A-Za-z0-9_-]{16,64}$/.test(url.searchParams.get('conversation') ?? '')) {
                location.assign('/?section=conversas&conversation=' + url.searchParams.get('conversation'));
                return;
            }
            if (!reply.ok || !reply.navigation || !reply.markup) {
                notify({ kind: 'error', text: reply.message?.text || 'Não foi possível carregar esta seção.' }, navigationFeedback);
                return;
            }
            const parsed = new DOMParser().parseFromString(reply.markup, 'text/html');
            const cachedChat = view.dataset.portalChat ? view : chatView;
            const existingChat = reply.chat && cachedChat?.dataset.portalChat === reply.chat ? cachedChat : null;
            const next = existingChat || parsed.getElementById('portal-view');
            if (!next || next.dataset.portalView !== reply.section) throw new Error('invalid_portal_view');
            if (!keepass.canPresent(next)) {
                if (!await keepass.retryLock(next)) throw new Error('stale_keepass_grant');
                if (navigation === controller) void navigate(url, push);
                return;
            }
            if (view.dataset.portalChat) {
                chatView = view;
                view.hidden = false;
                if (next !== view) openChatList(view.querySelector('[data-chat]'));
            }
            if (next !== view) {
                view.replaceWith(next);
                view.hidden = false;
                view.removeAttribute('aria-busy');
            }
            keepass.observe(next);
            const busyButton = busyButtonId && document.getElementById(busyButtonId);
            if (busyButton) setButtonBusy(busyButton, true);
            if (next.dataset.portalChat) {
                if (cachedChat && cachedChat !== next) cachedChat.dispatchEvent(new Event('portal:chat-discard'));
                chatView = next;
            }
            if (push && location.href !== url.href) history.pushState(null, '', url);
            if (next.dataset.portalChat) {
                const chat = next.querySelector('[data-chat]');
                const landing = !url.searchParams.has('section');
                chat.toggleAttribute('data-chat-landing', landing);
                if (landing) chat.dispatchEvent(new Event('portal:chat-landing'));
                openChatList(chat, { mobileOnly: !landing });
                if (existingChat && /^[A-Za-z0-9_-]{16,64}$/.test(url.searchParams.get('conversation') ?? '')) {
                    chat.dispatchEvent(new Event('portal:chat-linked'));
                }
                const project = url.searchParams.get('project');
                if (project && /^[A-Za-z0-9_-]{16,64}$/.test(project)) {
                    chat.dispatchEvent(new CustomEvent('portal:chat-project', {
                        detail: { project, start: url.searchParams.get('new') === '1' },
                    }));
                }
            }
            document.title = reply.title;
            shell.classList.toggle('chat-shell', Boolean(reply.chat));
            main.classList.toggle('chat-content', Boolean(reply.chat));
            for (const link of document.querySelectorAll('.section-link, [data-update-indicator]')) {
                if (new URL(link.href).searchParams.get('section') === reply.section) link.setAttribute('aria-current', 'page');
                else link.removeAttribute('aria-current');
            }
            notify(null, navigationFeedback);
            if (previousDestination !== currentDestination()) {
                deferredUpdatePanel = null;
                continueUpdateGuide = false;
                updateProgress.reset();
                clearPortalNotifications();
                reportedActions.clear();
            }
            document.dispatchEvent(new Event('portal:section'));
            syncSystemUpdateLabel();
            syncTabs();
            updateProgress.sync();
            initializeChat(next);
            void initializeProjects(next);
            void initializeTasks(next);
            initializeDaemon(next);
            localizeScheduleTimes(next);
            void initializeSkills(next);
            void initializeNotes(next);
            void initializeInstructions(next);
            const historyHeading = next.querySelector('#schedule-history-title');
            if (historyHeading) {
                historyHeading.focus({ preventScroll: true });
                historyHeading.scrollIntoView({ block: 'start' });
            } else {
                main.focus({ preventScroll: true });
                const target = document.getElementById(url.hash.slice(1));
                if (target && next.contains(target)) target.scrollIntoView({ block: 'nearest' });
                else window.scrollTo(0, 0);
            }
            if (reply.section === 'git') checkForUpdates('screen');
        } catch (error) {
            if (error.name !== 'AbortError' && navigation === controller) {
                notify({ kind: 'error', text: 'Não foi possível carregar esta seção. Tente novamente.' }, navigationFeedback);
            }
        } finally {
            clearTimeout(loading);
            finishNavigation(controller);
        }
    }

    async function checkForUpdates(mode = 'header') {
        const indicator = document.querySelector('[data-update-indicator]');
        if (busyButtonId || !indicator || (mode === 'header' && indicator.hasAttribute('data-update-checked'))
            || (updateCheck && mode !== 'screen')) return;
        const pendingJob = updateProgress.hasPendingJob();
        const refreshUpstream = mode === 'screen' && !pendingJob;
        const refreshButton = document.querySelector('#update-refresh-button:enabled');
        if (refreshButton) setButtonBusy(refreshButton, true);
        if (updateCheck) {
            // Aguarde a consulta atual liberar o lock do upstream antes de forçar outra.
            updateCheck.refreshAfter ||= refreshUpstream && !updateCheck.refreshUpstream;
            updateCheck.button = refreshButton ?? updateCheck.button;
            return;
        }
        const controller = new AbortController();
        const check = { controller, refreshUpstream, button: refreshButton, refreshAfter: false };
        updateCheck = check;
        indicator.setAttribute('data-update-loading', '');
        const timeout = pendingJob ? setTimeout(() => controller.abort(), 8000) : null;
        try {
            const url = '?section=git&check-update=1' + (refreshUpstream ? '&refresh-upstream=1' : '');
            const reply = await fetchPortal(url, { signal: controller.signal });
            if (!reply.ok) throw new Error();
            if (updateCheck === check) {
                if (check.refreshAfter && currentSection() === 'git') {
                    applyFragments({ ...reply, fragments: ['portal-update'] }, null);
                } else if (main.querySelector('dialog[data-update-local-dialog][open]')) {
                    deferredUpdatePanel = reply;
                    applyFragments({ ...reply, fragments: ['portal-update'] }, null);
                } else {
                    applyFragments(reply, null);
                }
            }
        } catch {
            if (updateCheck === check && !check.refreshAfter && currentSection() === 'git' && !updateProgress.transportFailure()) {
                notify({ kind: 'error', text: 'Não foi possível consultar o upstream.' },
                    { key: 'update:refresh', retry: retryUpdateCheck, passive: true });
            }
        } finally {
            clearTimeout(timeout);
            const queuedRefresh = updateCheck === check && check.refreshAfter;
            if (updateCheck === check) updateCheck = null;
            indicator.removeAttribute('data-update-loading');
            if (check.button?.isConnected && busyButtonId !== check.button.id) setButtonBusy(check.button, false);
            if (currentSection() === 'git') {
                if (queuedRefresh) void checkForUpdates('screen');
                else schedulePoll();
            }
        }
    }

    function retryUpdateCheck() {
        const button = document.querySelector('#update-refresh-button:enabled');
        if (button) button.form.requestSubmit(button);
    }

    function syncTabs(action, passive = false) {
        for (const group of document.querySelectorAll('[data-portal-tabs]')) {
            const tabs = [...group.querySelectorAll('[data-portal-tab]')];
            if (tabs.length === 0) continue;
            const requested = new URL(location.href).searchParams.get('tab');
            const selected = tabs.find((tab) => tab.dataset.portalTab === requested) ?? tabs[0];
            for (const tab of tabs) {
                tab.setAttribute('aria-selected', String(tab === selected));
                tab.tabIndex = tab === selected ? 0 : -1;
            }
            for (const panel of group.querySelectorAll('[data-portal-panel]')) {
                const hidden = panel.dataset.portalPanel !== selected.dataset.portalTab;
                if (hidden) {
                    for (const dialog of panel.querySelectorAll('dialog[open]')) dialog.close();
                }
                panel.hidden = hidden;
            }
        }
        const updateNotice = main.querySelector('[data-portal-notification-key^="update:job:"]');
        if (updateNotice?.dataset.portalNotificationKey === ignoredUpdateResult) updateNotice.remove();
        else if (updateNotice) {
            try {
                const key = updateNotice.dataset.portalNotificationKey;
                const storageKey = 'onmyoji.update-result';
                if (window.sessionStorage.getItem(storageKey) === key) updateNotice.remove();
                else window.sessionStorage.setItem(storageKey, key);
            } catch {
                // A notificação continua disponível quando o navegador bloqueia o armazenamento.
            }
        }
        showRenderedNotifications(main, action, passive);
    }

    function pollIdentifier(form) {
        return form.elements.namedItem('operation_id')?.value ?? '';
    }

    function retryPoll(identifier) {
        const pending = [...main.querySelectorAll('form[data-portal-poll]')]
            .find((form) => pollIdentifier(form) === identifier);
        if (pending) void submit(pending, null);
    }

    function cloudflareCatalogDialogOpen() {
        return main.querySelector(`${cloudflareCatalogDialogSelector}[open]`) !== null;
    }

    function schedulePoll() {
        clearTimeout(pollTimer);
        if (document.hidden || running || navigation || cloudflareCatalogDialogOpen()) return;
        if (currentSection() === 'git' && (updateProgress.hasPendingJob()
            || main.querySelector('[data-update-job="queued"], [data-update-job="running"]'))) {
            pollTimer = setTimeout(() => checkForUpdates('job'), 2500);
            return;
        }
        const form = [...document.querySelectorAll(`${formSelector}[data-portal-poll]`)]
            .find((candidate) => !candidate.parentElement.closest('[hidden]') && (pollFailures.get(pollIdentifier(candidate)) ?? 0) < 3);
        if (form) pollTimer = setTimeout(() => submit(form, null, true), 1600);
    }

    async function submit(form, submitter, automatic = false) {
        if (!form.isConnected || (automatic && cloudflareCatalogDialogOpen())) return;
        if (running) return;
        const url = new URL(form.getAttribute('action') || location.href, location.href);
        if (url.origin !== location.origin) return;
        const uploads = [];
        for (const input of form.querySelectorAll('input[data-portal-json-file]:enabled')) {
            const file = input.files[0];
            if (!file && !input.required) continue;
            if (!file || file.size === 0 || file.size > Number(input.dataset.maxBytes)) {
                input.setCustomValidity('Selecione um arquivo dentro do limite indicado.');
                input.reportValidity();
                input.setCustomValidity('');
                return;
            }
            uploads.push([input, file]);
        }
        const section = currentSection();
        const destination = currentDestination();
        if (url.searchParams.get('section') === 'git') {
            updateCheck?.controller.abort();
            updateCheck = null;
        }
        running = true;
        clearTimeout(pollTimer);
        const openId = submitter?.dataset.portalOpenDialog || form.dataset.portalOpenDialog;
        const dialog = (openId ? document.getElementById(openId) : form.closest('dialog'));
        const remoteDeleteDialog = dialog?.hasAttribute('data-cloudflare-remote-delete-dialog');
        const remoteDetailsDialog = dialog?.hasAttribute('data-cloudflare-remote-tunnel-details-dialog');
        if (dialog instanceof HTMLDialogElement && !dialog.open && (!automatic || (!remoteDeleteDialog && !remoteDetailsDialog))) {
            dialogTriggers.set(dialog, submitter);
            dialog.showModal();
        }
        const body = new URLSearchParams(new FormData(form, submitter || undefined));
        for (const field of form.querySelectorAll('input[data-portal-secret]')) {
            if (submitter?.hasAttribute('data-portal-omit-secrets')) {
                body.delete(field.dataset.portalSecret);
                continue;
            }
            body.set(field.dataset.portalSecret, field.value);
            if (!submitter?.hasAttribute('data-portal-retain-secret')) field.value = '';
        }
        const action = body.get('action');
        const updateGuide = dialog?.hasAttribute('data-update-guide-dialog');
        const worktreeUpdate = dialog && form.hasAttribute('data-update-worktree-form');
        const closeForProgress = worktreeUpdate && dialog.open
            && ['update:preserve-local', 'update:publish-local', 'update:retry-push'].includes(action);
        if (action === 'update:refresh') {
            clearUpdateResult();
            updateProgress.reset();
        }
        const updateProgressMode = updateGuide ? 'guide' : closeForProgress ? 'preservation' : null;
        const updateRequest = updateProgress.begin(action, body.get('preservation'), updateProgressMode);
        const trigger = submitter ?? form.querySelector('button[type="submit"]:not([disabled])');
        const busyButton = !automatic && trigger?.hasAttribute('data-portal-busy-button') ? trigger : null;
        const priorTunnelDiagnostic = action === 'cloudflare:test_registered_tunnel'
            ? dialog?.querySelector('[data-cloudflare-registered-tunnel-test-result]') : null;
        const restoreTunnelDiagnostic = priorTunnelDiagnostic && !priorTunnelDiagnostic.hidden
            && priorTunnelDiagnostic.dataset.cloudflareRegisteredTunnelTestResult === body.get('alias');
        if (priorTunnelDiagnostic) priorTunnelDiagnostic.hidden = true;
        if (action === 'cloudflare:inspect_remote_tunnel') {
            const details = dialog?.querySelector('[data-cloudflare-remote-tunnel-details-result]');
            if (details) details.hidden = true;
        }
        if (remoteDeleteDialog && !automatic) {
            for (const result of dialog.querySelectorAll('[data-cloudflare-remote-delete-result]')) {
                result.hidden = true;
            }
            dialog.querySelector('[data-portal-close-dialog]').textContent = 'Fechar';
        }
        const submittedView = form.closest('[data-portal-view]');
        const accountRegistration = dialog && form.hasAttribute('data-cloudflare-account-form');
        const accountDialogForm = accountRegistration || (dialog && form.hasAttribute('data-cloudflare-account-dialog-action'));
        const zoneDialogForm = dialog?.hasAttribute('data-cloudflare-zone-dialog');
        const tunnelDialogForm = dialog?.hasAttribute('data-cloudflare-tunnel-dialog');
        const cloudflareCatalogForm = accountDialogForm || zoneDialogForm || tunnelDialogForm;
        const catalogMutation = (accountDialogForm && ['cloudflare:save_account', 'cloudflare:delete_account'].includes(action))
            || (zoneDialogForm && ['cloudflare:save_zone', 'cloudflare:delete_zone'].includes(action))
            || (tunnelDialogForm && ['cloudflare:register_tunnel', 'cloudflare:update_tunnel',
                'cloudflare:set_tunnel_active', 'cloudflare:delete_registered_tunnel'].includes(action));
        const startsUpdateJob = worktreeUpdate && ['update:apply', 'update:resume'].includes(action);
        const feedback = {
            dialog, toFocus: trigger, passive: automatic,
            key: form.dataset.portalNotificationKey || action,
        };
        if (!automatic) reportedActions.add(feedback.key);
        // Consultas retomadas ao abrir a página atualizam os dados silenciosamente.
        const report = reportedActions.has(feedback.key);
        const identifier = pollIdentifier(form);
        let progress = null;
        let restoreButtonFocus = false;
        if (busyButton) {
            notify(null, feedback);
            restoreButtonFocus = document.activeElement === busyButton;
            busyButtonId = busyButton.id;
            setButtonBusy(busyButton, true);
            if (priorTunnelDiagnostic) progress = showFormProgress(form, trigger, dialog);
        } else {
            form.setAttribute('data-portal-form-busy', '');
            trigger?.setAttribute('aria-busy', 'true');
            trigger?.setAttribute('aria-disabled', 'true');
            if (!automatic) {
                notify(null, feedback);
                if (!identifier) progress = showFormProgress(form, trigger, dialog);
            }
        }
        const retry = identifier ? () => retryPoll(identifier) : action === 'update:refresh' ? retryUpdateCheck : null;
        try {
            if (closeForProgress) {
                preservingLocalChanges = true;
                closeUpdateDialogForReplacement(dialog);
                main.querySelector('[data-update-progress]:not([hidden])')?.focus();
            }
            const request = { method: 'POST', body };
            if (uploads.length) {
                const upload = Object.fromEntries(body);
                for (const [input, file] of uploads) {
                    const bytes = new Uint8Array(await file.arrayBuffer());
                    upload[input.dataset.portalJsonFile] = btoa(Array.from(bytes, byte => String.fromCharCode(byte)).join(''));
                    if (!input.hasAttribute('data-portal-retain-upload')) input.value = '';
                }
                request.body = JSON.stringify(upload);
                request.headers = { 'Content-Type': 'application/json' };
            }
            const reply = await fetchPortal(url, request);
            if (reply.ok && reply.markup && ['keepass-settings:unlock', 'keepass-access:unlock'].includes(action)
                && (navigationSection ?? currentSection()) !== section) {
                const abandonedView = new DOMParser().parseFromString(reply.markup, 'text/html').getElementById('portal-view');
                keepass.discard(abandonedView);
                reportedActions.delete(feedback.key);
                return;
            }
            const staysInSection = currentDestination() === destination && keepass.canPresent(submittedView);
            if (staysInSection && updateRequest) {
                updateProgress.finish(updateRequest, reply);
                if (!reply.ok || reply.message?.kind === 'cancelled') continueUpdateGuide = false;
            }
            if (automatic && reply.fragments?.some((name) =>
                document.getElementById(name)?.querySelector(`${cloudflareCatalogDialogSelector}[open]`))) return;
            if (accountRegistration && dialog.open && staysInSection) {
                if (action === 'cloudflare:validate_account_keepass' && reply.accountKeepass) {
                    const accepted = form.dispatchEvent(new CustomEvent('cloudflare:account-keepass-validated', {
                        detail: reply.accountKeepass, cancelable: true,
                    }));
                    if (!accepted) {
                        notify(null, feedback);
                        reportedActions.delete(feedback.key);
                        return;
                    }
                } else if (reply.errorCode) {
                    form.dispatchEvent(new CustomEvent('cloudflare:account-keepass-rejected', { detail: reply.errorCode }));
                }
            }
            if (accountRegistration && action === 'cloudflare:save_account' && dialog.open && staysInSection && reply.accountConfirmation) {
                notify(null, feedback);
                form.dispatchEvent(new CustomEvent('cloudflare:account-pretest-failed', { detail: reply.accountConfirmation }));
                reportedActions.delete(feedback.key);
                return;
            }
            const catalogUpdated = catalogMutation && reply.ok;
            const closeSettingsDialog = dialog && form.hasAttribute('data-portal-refresh-dialog') && reply.markup;
            const replaceWorktreeDialog = worktreeUpdate && reply.markup && reply.fragments?.includes('portal-settings-panel');
            const reopenLocalReview = replaceWorktreeDialog && !updateGuide && !reply.ok && staysInSection
                && (dialog.open || closeForProgress);
            const repairDiagnostic = dialog?.hasAttribute('data-cloudflare-repair-confirmation')
                ? dialog.parentElement?.closest('dialog') : null;
            const closeRepairConfirmation = repairDiagnostic?.open && reply.fragments?.includes('cloudflare-registered-tunnel-diagnostic');
            const closeReview = catalogUpdated || closeSettingsDialog || replaceWorktreeDialog || closeRepairConfirmation;
            const openerId = catalogUpdated && dialog.open && staysInSection
                ? main.querySelector(`[data-cloudflare-open-dialog="${CSS.escape(dialog.id)}"]`)?.id : null;
            if (closeReview && dialog.open) {
                if (startsUpdateJob && reply.ok) continueUpdateGuide = false;
                notify(null, feedback);
                if (replaceWorktreeDialog) closeUpdateDialogForReplacement(dialog);
                else dialog.close();
            }
            if (reply.markup && staysInSection) {
                if (cloudflareCatalogForm && !closeReview && dialog.open) {
                    // Renova a revisão sem remontar o formulário aberto nem perder o rascunho.
                    const next = new DOMParser().parseFromString(reply.markup, 'text/html').getElementById(form.id);
                    const revision = next?.elements?.namedItem('revision')?.value;
                    if (revision) form.elements.namedItem('revision').value = revision;
                } else {
                    applyFragments(reply, automatic || !reply.ok ? null : form, report ? feedback.key : undefined, automatic);
                }
            }
            const remoteDeleteFragment = remoteDeleteDialog && reply.markup
                && reply.fragments?.includes('cloudflare-remote-delete-confirmation');
            if (remoteDeleteDialog && dialog.open && staysInSection
                && (dialog.querySelector('[data-cloudflare-remote-delete-completed]')
                    || (!reply.ok && (!remoteDeleteFragment || reply.conflict)))) {
                dialog.close();
            }
            let nextLocalReview = null;
            if (reopenLocalReview) {
                const next = document.getElementById(dialog.id);
                const opener = main.querySelector(`[data-portal-show-dialog="${CSS.escape(dialog.id)}"]:enabled`);
                if (next instanceof HTMLDialogElement && opener) {
                    dialogTriggers.set(next, opener);
                    next.showModal();
                    nextLocalReview = next;
                }
            }
            if (openerId) {
                const fallback = tunnelDialogForm ? 'cloudflare-include-tunnel'
                    : zoneDialogForm ? 'cloudflare-include-zone' : 'cloudflare-include-account';
                const focus = document.getElementById(openerId) ?? document.getElementById(fallback);
                focus?.focus({ preventScroll: true });
                if (focus) feedback.toFocus = focus;
            }
            if (closeSettingsDialog && staysInSection && dialog.dataset.portalFallbackFocus) {
                const trigger = dialogTriggers.get(dialog);
                const focus = document.getElementById(trigger?.id) ?? document.getElementById(dialog.dataset.portalFallbackFocus);
                focus?.focus({ preventScroll: true });
                if (focus) feedback.toFocus = focus;
            }
            if (closeRepairConfirmation) {
                feedback.toFocus = repairDiagnostic.querySelector(':scope > .form-footer [data-portal-close-dialog]');
                feedback.toFocus?.focus({ preventScroll: true });
            }
            if (identifier) {
                if (reply.ok) pollFailures.delete(identifier);
                else pollFailures.set(identifier, (pollFailures.get(identifier) ?? 0) + 1);
            }
            const showFeedback = remoteDeleteDialog ? !dialog.open : !dialog || dialog.open || closeReview || closeForProgress;
            if (report && staysInSection && showFeedback) {
                const result = reply.message?.kind === 'pending' ? null : reply.message;
                const nextGuide = updateGuide
                    ? main.querySelector('dialog[data-update-guide-dialog][open]') : null;
                notify(result, { ...feedback, dialog: nextLocalReview ?? nextGuide ?? (remoteDeleteDialog ? null : closeReview ? repairDiagnostic : dialog),
                    retry: !reply.ok && (!reply.markup || reply.message?.retry) ? retry : null });
            }
            if (reply.message?.kind !== 'pending' && (!identifier || reply.markup)) reportedActions.delete(feedback.key);
        } catch {
            if (identifier) pollFailures.set(identifier, (pollFailures.get(identifier) ?? 0) + 1);
            if (currentDestination() === destination && keepass.canPresent(submittedView)) {
                const message = { kind: 'error', text: 'Não foi possível confirmar o resultado. Consulte o estado antes de tentar novamente.' };
                const waitingForUpdate = updateRequest && updateProgress.transportFailure(updateRequest);
                if (waitingForUpdate && dialog?.open) {
                    continueUpdateGuide = false;
                    closeUpdateDialogForReplacement(dialog);
                } else if (!waitingForUpdate) {
                    if (closeForProgress) continueUpdateGuide = false;
                    updateProgress.finish(updateRequest, { ok: false, message });
                    if (remoteDeleteDialog) dialog.close();
                    if (report && (remoteDeleteDialog || !dialog || dialog.open || closeForProgress)) {
                        notify(message, { ...feedback, dialog: remoteDeleteDialog ? null : dialog, retry });
                    }
                }
            }
            if (!identifier) reportedActions.delete(feedback.key);
        } finally {
            progress?.remove();
            if (restoreTunnelDiagnostic && priorTunnelDiagnostic.isConnected) priorTunnelDiagnostic.hidden = false;
            if (form.hasAttribute('data-portal-refresh-dialog')
                && !submitter?.matches('[data-portal-omit-secrets], [data-portal-retain-secret]')) {
                for (const input of form.querySelectorAll('input[type="password"]')) input.value = '';
            }
            if (busyButton) {
                const currentButton = document.getElementById(busyButtonId);
                setButtonBusy(currentButton ?? busyButton, false);
                busyButtonId = null;
                if (restoreButtonFocus && submittedView?.isConnected && document.activeElement === document.body) {
                    currentButton?.focus({ preventScroll: true });
                }
            }
            form.removeAttribute('data-portal-form-busy');
            if (!busyButton) {
                trigger?.removeAttribute('aria-busy');
                trigger?.removeAttribute('aria-disabled');
            }
            preservingLocalChanges = false;
            running = false;
            if (closeForProgress && updateGuide && continueUpdateGuide && !navigation && currentDestination() === destination) {
                const merge = main.querySelector('dialog[data-update-guide-stage="merge"] #update-guide-submit:enabled');
                if (merge?.form) {
                    continueUpdateGuide = false;
                    void submit(merge.form, merge);
                }
            }
            schedulePoll();
        }
    }

    document.addEventListener('input', (event) => {
        if (event.target.closest(formSelector)) dirty.add(event.target);
    });
    document.addEventListener('submit', (event) => {
        const form = event.target;
        const editor = skillsEditor ?? notesEditor ?? instructionsEditor;
        if (form.matches('.admin-logout') && editor?.isDirty()) {
            event.preventDefault();
            void editor.confirmLeave().then((accepted) => {
                if (accepted && (skillsEditor ?? notesEditor ?? instructionsEditor) === editor && form.isConnected) form.submit();
            });
            return;
        }
        if (!event.target.matches(formSelector)) return;
        event.preventDefault();
        submit(event.target, event.submitter);
    });
    document.addEventListener('click', (event) => {
        const dialogButton = event.target.closest('[data-portal-show-dialog]');
        if (dialogButton) {
            const dialog = document.getElementById(dialogButton.dataset.portalShowDialog);
            if (dialog instanceof HTMLDialogElement && !dialog.open) {
                if (dialog.hasAttribute('data-update-local-dialog')) {
                    if (preservingLocalChanges) return;
                    continueUpdateGuide = dialog.hasAttribute('data-update-guide-dialog');
                }
                if (dialog.hasAttribute('data-update-guide-dialog')) {
                    clearUpdateResult();
                    updateProgress.openGuide();
                }
                dialogTriggers.set(dialog, dialogButton);
                rememberDialogValues(dialog.querySelector('form[data-portal-guard-unsaved]'));
                dialog.showModal();
            }
            return;
        }
        const closer = event.target.closest('[data-portal-close-dialog]');
        if (closer) {
            event.preventDefault();
            const dialog = closer.closest('dialog');
            if (!canCloseDialog(dialog)) return;
            if (dialog?.hasAttribute('data-update-guide-dialog')) continueUpdateGuide = false;
            dialog?.close();
            return;
        }
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        const tab = event.target.closest('a[data-portal-tab]');
        if (tab) {
            event.preventDefault();
            if (location.href !== tab.href) history.pushState(null, '', tab.href);
            syncTabs();
            schedulePoll();
            return;
        }
        const link = event.target.closest('a[href^="?section="]:not([target]):not([download])');
        if (link) {
            event.preventDefault();
            const url = new URL(link.href);
            if (skillsEditor && currentSection() === 'skills' && urlDestination(url) === currentDestination()) {
                void navigateSkillsFile(skillsEditor, url, true);
            } else {
                void navigate(url, true);
            }
        }
    });
    document.addEventListener('keydown', (event) => {
        const current = event.target.closest('[data-portal-tab]');
        if (!current) return;
        if (event.key === ' ') {
            event.preventDefault();
            current.click();
            return;
        }
        const tabs = [...current.closest('[data-portal-tabs]').querySelectorAll('[data-portal-tab]')];
        const index = tabs.indexOf(current);
        const next = {
            ArrowRight: (index + 1) % tabs.length,
            ArrowLeft: (index + tabs.length - 1) % tabs.length,
            Home: 0,
            End: tabs.length - 1,
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        tabs[next].focus();
    });
    // Em uma sequência rápida, o navegador pode emitir cancel não cancelável.
    // Intercepte Escape ainda no editor para proteger o rascunho antes do fechamento nativo.
    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
        if (discardDialog.open) {
            if (event.repeat) event.preventDefault();
            return;
        }
        const dialog = event.target.closest('dialog[data-portal-dialog][open]');
        if (dialog && !canCloseDialog(dialog)) event.preventDefault();
    });
    document.addEventListener('cancel', (event) => {
        if (event.target.open && !canCloseDialog(event.target)) event.preventDefault();
        if (event.target.hasAttribute('data-update-guide-dialog')) continueUpdateGuide = false;
    }, true);
    document.addEventListener('close', (event) => {
        if (replacedUpdateDialogs.delete(event.target)) return;
        const form = event.target.querySelector('form[data-portal-refresh-dialog]');
        if (form?.hasAttribute('data-portal-guard-unsaved') && event.target.open) return;
        if (form) {
            dialogValues.delete(form);
            form.reset();
        }
        const updateGuide = event.target.hasAttribute('data-update-guide-dialog');
        if (updateGuide) continueUpdateGuide = false;
        const trigger = dialogTriggers.get(event.target);
        if (event.target.hasAttribute('data-update-local-dialog') && deferredUpdatePanel && !running
            && !navigation && currentSection() === 'git') {
            applyFragments({ ...deferredUpdatePanel, fragments: ['portal-settings-panel'] }, null);
        }
        const restoredTrigger = trigger?.isConnected || !trigger?.id ? trigger : document.getElementById(trigger.id);
        const focusTarget = updateGuide && restoredTrigger?.disabled
            ? document.querySelector('#update-refresh-button:enabled') : restoredTrigger;
        if (focusTarget?.isConnected) focusTarget.focus({ preventScroll: true });
        if (event.target.matches(cloudflareCatalogDialogSelector)) schedulePoll();
    }, true);
    window.addEventListener('popstate', () => {
        const url = new URL(location.href);
        const destination = urlDestination(url);
        if (destination !== currentDestination()) void navigate(url, false);
        else {
            if (navigation) {
                navigation.abort();
                finishNavigation(navigation);
            }
            if (skillsEditor) void navigateSkillsFile(skillsEditor, url, false);
            syncTabs();
            schedulePoll();
        }
    });
    window.addEventListener('pageshow', (event) => {
        if (!event.persisted) return;
        if (currentSection() === 'git') {
            void checkForUpdates('screen');
        } else if (['keepass-access', 'keepass'].includes(currentSection())) {
            const view = document.getElementById('portal-view');
            if (keepass.canPresent(view)) location.reload();
            else void navigate(new URL(location.href), false);
        }
    });
    window.addEventListener('pagehide', () => {
        for (const field of document.querySelectorAll('input[data-portal-secret]')) field.value = '';
    });
    document.addEventListener('visibilitychange', schedulePoll);
    syncTabs();
    updateProgress.sync();
    schedulePoll();
    const initialView = document.getElementById('portal-view');
    keepass.observe(initialView);
    initializeChat(initialView);
    void initializeProjects(initialView);
    void initializeTasks(initialView);
    initializeDaemon(initialView);
    localizeScheduleTimes(initialView);
    void initializeSkills(initialView);
    void initializeNotes(initialView);
    void initializeInstructions(initialView);
    const afterPaint = () => requestAnimationFrame(() => requestAnimationFrame(() =>
        checkForUpdates(currentSection() === 'git' ? 'screen' : 'header')));
    if (document.readyState === 'complete') afterPaint();
    else window.addEventListener('load', afterPaint, { once: true });
})();
