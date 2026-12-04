import { showPortalNotification } from './portal-notifications.js';
import { mountCodexAdministration } from './codex-administration.js';

const settingsUrl = '/api/codex/settings';
let currentView;
let viewLifetime;

function mountSettings(view, { signal }) {
    const executable = view.querySelector('#codex-executable');
    const csrf = executable.querySelector('[data-codex-csrf]').value;
    const activePath = executable.querySelector('[data-codex-active-path]');
    const activeVersion = executable.querySelector('[data-codex-active-version]');
    const executables = executable.querySelector('[data-codex-executables]');
    const discover = executable.querySelector('[data-codex-discover]');
    const review = executable.querySelector('[data-codex-review]');
    const discoveryStatus = executable.querySelector('[data-codex-discovery-status]');
    const executableStatus = executable.querySelector('[data-codex-executable-status]');
    const dialog = executable.querySelector('#codex-executable-confirmation');
    const dialogForm = dialog.querySelector('form');
    const dialogStatus = dialog.querySelector('[data-codex-confirm-status]');
    const update = executable.querySelector('[data-codex-update]');
    const install = executable.querySelector('[data-codex-install]');
    const updateProgress = executable.querySelector('[data-codex-update-progress]');
    const updateDialog = executable.querySelector('#codex-update-confirmation');
    const updateForm = updateDialog.querySelector('form');
    const updateDetails = updateDialog.querySelector('[data-codex-update-plan]');
    const updateStatus = updateDialog.querySelector('[data-codex-update-status]');
    const updateConfirm = updateForm.querySelector('[data-codex-update-submit]');
    const updateDismiss = updateForm.querySelector('button[value="cancel"]');
    const defaults = view.querySelector('[data-codex-defaults]');
    const model = defaults.elements.namedItem('model');
    const effort = defaults.elements.namedItem('reasoning_effort');
    const speed = defaults.elements.namedItem('service_tier');
    const comments = defaults.elements.namedItem('show_comments');
    const summary = defaults.elements.namedItem('reasoning_summary');
    const execution = defaults.elements.namedItem('show_execution');
    const speedNote = defaults.querySelector('[data-codex-speed-note]');
    const saveDefaults = defaults.querySelector('button[type="submit"]');
    const retry = defaults.querySelector('[data-codex-retry]');
    const defaultsStatus = defaults.querySelector('[data-codex-defaults-status]');
    let settings;
    let candidate;
    let discovery;
    let updateCheck;
    let updatePlan;
    let updating = false;
    let pending = false;
    let catalogAvailable = false;
    const verifiedPaths = new Set();
    const administration = mountCodexAdministration(view, {
        request, run, signal,
        onPermissions(next) {
            settings = { ...settings, ...next };
            administration.render(settings.permissions);
        },
    });

    async function request(action, data, requestSignal) {
        const options = {
            signal: AbortSignal.any([requestSignal, AbortSignal.timeout(90000)]),
            cache: 'no-store',
            mode: 'same-origin',
            redirect: 'error',
            headers: { Accept: 'application/json' },
        };
        if (action) {
            options.method = 'POST';
            options.headers['Content-Type'] = 'application/json';
            options.headers['X-CSRF-Token'] = csrf;
            options.body = JSON.stringify(action === 'snapshot' ? { action } : { action, revision: settings.revision, ...data });
        }
        const response = await fetch(settingsUrl, options).catch((error) => {
            if (error instanceof TypeError) throw new Error('Não foi possível acessar o serviço do Codex CLI.');
            throw error;
        });
        const body = await response.json().catch(() => null);
        options.signal.throwIfAborted();
        if (response.status === 401) throw new Error('Sessão expirada. Entre novamente no portal.');
        if (!response.ok || !body?.ok) {
            const error = new Error(body?.error?.message || 'Não foi possível consultar as configurações do Codex CLI.');
            error.code = body?.error?.code;
            throw error;
        }
        return body;
    }

    function showButtonBusy(button, busy) {
        button.toggleAttribute('data-portal-busy', busy);
        button.setAttribute('aria-busy', String(busy));
    }

    function configuredPath(current = settings) {
        if (!current?.version || current.executable_error) return '';
        return current.resolved_executable || current.executable || '';
    }

    function executionDefaultsChanged() {
        return catalogAvailable && (model.value !== (settings?.model || '')
            || effort.value !== (settings?.reasoning_effort || '') || speed.value !== (settings?.service_tier || ''));
    }

    function changedActivityDefaults() {
        const showComments = comments.value === 'true';
        const showExecution = execution.value === 'true';
        const fields = {};
        if (showComments !== (settings?.show_comments === true)) fields.show_comments = showComments;
        if (summary.value !== (settings?.reasoning_summary ?? 'none')) fields.reasoning_summary = summary.value;
        if (showExecution !== (settings?.show_execution === true)) fields.show_execution = showExecution;
        return fields;
    }

    function refreshControls() {
        const searching = Boolean(discovery);
        const busy = pending || updating;
        discover.disabled = busy || searching || !settings?.revision;
        showButtonBusy(discover, searching);
        update.disabled = busy || Boolean(updateCheck) || !settings?.revision || !settings.executable;
        install.disabled = busy || Boolean(updateCheck) || !settings?.revision;
        showButtonBusy(update, Boolean(updateCheck) || updating);
        updateConfirm.disabled = busy || Boolean(updateCheck) || !updatePlan?.can_update || !updatePlan.id;
        showButtonBusy(updateConfirm, updating);
        const configured = configuredPath();
        executables.disabled = busy || (!configured && !verifiedPaths.size);
        review.disabled = busy || !candidate || candidate.path === configured;
        model.disabled = busy || !catalogAvailable;
        effort.disabled = model.disabled || effort.options.length < 2;
        speed.disabled = model.disabled || speed.options.length < 2;
        comments.disabled = summary.disabled = execution.disabled = busy || !settings?.revision;
        speedNote.hidden = !speed.value;
        administration.setBusy(busy);
        retry.disabled = busy;
        saveDefaults.disabled = busy || !settings?.revision
            || (!executionDefaultsChanged() && !Object.keys(changedActivityDefaults()).length);
        for (const button of dialogForm.querySelectorAll('button')) button.disabled = busy;
    }

    function addOptions(select, placeholder, options, selected = '') {
        select.replaceChildren(new Option(placeholder, ''), ...options.map(({ id, label }) => new Option(label || id, id)));
        select.value = options.some(({ id }) => id === selected) ? selected : '';
    }

    function renderEfforts(selected = '') {
        const active = settings?.models.find(({ id }) => id === (model.value || settings.default_model));
        const options = active?.efforts ?? [];
        const preferred = options.find(({ id }) => id === active?.default_effort);
        const label = preferred ? `Padrão do modelo (${preferred.label || preferred.id})` : 'Padrão do modelo';
        addOptions(effort, label, options, selected);
    }

    function renderSpeed(selected) {
        const active = settings?.models.find(({ id }) => id === (model.value || settings.default_model));
        addOptions(speed, 'Padrão', active?.service_tiers ?? [], selected);
    }

    function renderSettings(next, { preserveActivityDraft = false } = {}) {
        const changed = !settings || settings.revision !== next.revision
            || (settings.version && (configuredPath(settings) !== configuredPath(next) || settings.version !== next.version));
        const draft = preserveActivityDraft && !changed ? changedActivityDefaults() : {};
        catalogAvailable = !next.update_job && !next.catalog_error && next.models.length > 0;
        const catalog = !changed && !next.models.length ? settings : next;
        settings = { ...next, models: catalog.models, default_model: catalog.default_model };
        administration.render(settings.permissions);
        if (changed) {
            resetDiscovery();
            if (dialog.open) dialog.close();
        }
        if (executables.value === configuredPath()) {
            executableStatus.textContent = next.executable_error || '';
        }
        activePath.textContent = settings.executable || 'Não configurado';
        activeVersion.textContent = settings.version || (settings.executable ? 'Indisponível' : '—');
        const recommended = settings.models.find(({ id }) => id === settings.default_model);
        const label = recommended ? `Padrão do Codex CLI (${recommended.label || recommended.id})` : 'Padrão do Codex CLI';
        addOptions(model, label, settings.models, settings.model);
        renderEfforts(settings.reasoning_effort);
        renderSpeed(settings.service_tier);
        comments.value = String(draft.show_comments ?? (settings.show_comments === true));
        summary.value = draft.reasoning_summary ?? settings.reasoning_summary ?? 'none';
        execution.value = String(draft.show_execution ?? (settings.show_execution === true));
        defaultsStatus.textContent = settings.update_job ? '' : settings.catalog_error
            || (!catalogAvailable ? 'O Codex CLI não retornou modelos disponíveis.' : '');
        retry.hidden = !defaultsStatus.textContent;
    }

    function clearCandidates(placeholder) {
        verifiedPaths.clear();
        candidate = undefined;
        const path = configuredPath();
        const option = path ? new Option(`${settings.version} · Configurado · ${path}`, path) : new Option(placeholder, '');
        executables.replaceChildren(option);
        executables.value = option.value;
    }

    function resetDiscovery() {
        discovery?.abort();
        discovery = undefined;
        discoveryStatus.textContent = '';
        clearCandidates('Procure os executáveis primeiro');
        refreshControls();
    }

    function showDiscoveryResult(result) {
        const configured = configuredPath();
        for (const { path, version } of result.candidates) {
            if (path === configured || verifiedPaths.has(path)) continue;
            verifiedPaths.add(path);
            executables.add(new Option(`${version} · ${path}`, path));
        }
        const count = verifiedPaths.size;
        const verified = count === 1 ? '1 executável verificado.' : `${count} executáveis verificados.`;
        if (!configured) {
            const placeholder = executables.options[0];
            if (count && placeholder.textContent !== 'Selecione um executável') placeholder.textContent = 'Selecione um executável';
            if (!count && !result.job) placeholder.textContent = 'Nenhum executável encontrado';
        }

        const empty = configured ? 'Nenhum executável adicional do Codex CLI foi localizado.' : 'Nenhum executável do Codex CLI foi localizado.';
        let message = count ? verified : empty;
        if (result.job) {
            message = count ? `Procurando executáveis… ${verified}` : 'Procurando e verificando executáveis do Codex CLI…';
        }
        if (discoveryStatus.textContent !== message) discoveryStatus.textContent = message;
        refreshControls();
    }

    function failureMessage(error) {
        return ['TimeoutError', 'AbortError'].includes(error.name)
            ? 'O Codex CLI demorou para responder. Tente novamente.'
            : error.message;
    }

    async function run(status, progress, work, { onError } = {}) {
        if (pending) return;
        pending = true;
        refreshControls();
        status.textContent = progress;
        try {
            await work(signal);
        } catch (error) {
            if (signal.aborted) return;
            if (['revision_conflict', 'discovery_required'].includes(error.code)) {
                if (dialog.open) dialog.close();
                candidate = undefined;
                executables.value = configuredPath();
            }
            if (error.code === 'revision_conflict') {
                resetDiscovery();
                try {
                    renderSettings((await request(null, null, signal)).settings);
                } catch {
                    settings = undefined;
                    catalogAvailable = false;
                    clearCandidates('Procure os executáveis primeiro');
                    addOptions(model, 'Padrão do Codex CLI', []);
                    renderEfforts();
                    retry.hidden = false;
                    defaultsStatus.textContent = 'Não foi possível recarregar as configurações do Codex CLI.';
                }
            }
            if (signal.aborted) return;
            if (onError) onError(failureMessage(error));
            else showPortalNotification({ kind: 'error', text: failureMessage(error) }, { dialog });
        } finally {
            pending = false;
            if (status.textContent === progress) status.textContent = '';
            refreshControls();
        }
    }

    function loadSettings() {
        void run(defaultsStatus, 'Consultando modelos e esforços…', async (requestSignal) => {
            const result = await request('snapshot', {}, requestSignal);
            renderSettings(result.settings);
            if (result.settings.update_job?.state === 'running') {
                void trackUpdate(() => result.settings.update_job);
            } else {
                // O inventário e a instalação não dependem da resposta do catálogo.
                void loadCatalog(requestSignal, result.settings.revision);
            }
        }, {
            onError(message) {
                if (!settings && !executables.value) clearCandidates('Procure os executáveis primeiro');
                catalogAvailable = false;
                defaultsStatus.textContent = message;
                retry.hidden = false;
            },
        });
    }

    async function loadCatalog(requestSignal, revision) {
        defaultsStatus.textContent = 'Consultando modelos e esforços…';
        try {
            const result = await request(null, null, requestSignal);
            if (settings?.revision !== revision || updating || updateCheck || candidate) return;
            renderSettings(result.settings, { preserveActivityDraft: true });
        } catch (error) {
            if (requestSignal.aborted) return;
            defaultsStatus.textContent = failureMessage(error);
            retry.hidden = false;
        } finally {
            if (!requestSignal.aborted) refreshControls();
        }
    }

    async function discoverExecutables() {
        if (discover.disabled) return;
        discovery = new AbortController();
        const current = discovery;
        const discoverySignal = AbortSignal.any([signal, current.signal]);
        clearCandidates('Procurando executáveis…');
        discoveryStatus.textContent = 'Procurando e verificando executáveis do Codex CLI…';
        executableStatus.textContent = settings.executable_error || '';
        refreshControls();
        try {
            let result = await request('discover', {}, discoverySignal);
            showDiscoveryResult(result);
            while (result.job) {
                await new Promise((resolve) => setTimeout(resolve, 900));
                discoverySignal.throwIfAborted();
                result = await request('discover', { job: result.job }, discoverySignal);
                showDiscoveryResult(result);
            }
        } catch (error) {
            if (discoverySignal.aborted) return;
            if (!configuredPath() && !verifiedPaths.size) executables.options[0].textContent = 'Procure os executáveis primeiro';
            discoveryStatus.textContent = failureMessage(error);
            if (error.code === 'revision_conflict') loadSettings();
        } finally {
            if (discovery === current) {
                discovery = undefined;
                refreshControls();
            }
        }
    }

    discover.addEventListener('click', () => { void discoverExecutables(); });

    function renderUpdatePlan(plan) {
        updatePlan = plan;
        const installing = plan?.managed_install;
        updateDialog.querySelector('h2').textContent = installing ? 'Instalar cópia gerenciada do Codex CLI' : 'Atualizar Codex CLI';
        updateConfirm.lastChild.textContent = installing ? 'Confirmar instalação' : 'Confirmar atualização';
        updateDetails.hidden = !plan;
        for (const row of updateDetails.querySelectorAll('[data-codex-update-row]')) {
            const field = row.dataset.codexUpdateRow;
            const value = plan?.[field] || '';
            row.hidden = !value;
            row.querySelector('dd').textContent = value;
        }
    }

    function showUpdateProgress(text) {
        const status = updateDialog.open ? updateStatus : updateProgress;
        if (status.textContent !== text) status.textContent = text;
    }

    function reportUpdateError(text) {
        if (updateDialog.open) {
            updateDismiss.textContent = 'Fechar';
            updateStatus.textContent = text;
        } else {
            updateProgress.textContent = '';
            showPortalNotification({ kind: 'error', text }, { toFocus: update });
        }
    }

    function showCatalogRetry() {
        catalogAvailable = false;
        defaultsStatus.textContent = 'Não foi possível recarregar os modelos. Consulte novamente.';
        retry.hidden = false;
    }

    async function trackUpdate(start) {
        if (updating) return;
        updating = true;
        resetDiscovery();
        updateDismiss.textContent = 'Fechar';
        refreshControls();
        showUpdateProgress('Atualizando Codex CLI…');
        try {
            let result = await start();
            while (result.state === 'running') {
                showUpdateProgress(result.message || 'Atualizando Codex CLI…');
                await new Promise((resolve) => setTimeout(resolve, 900));
                signal.throwIfAborted();
                result = await request('update_status', { job: result.job }, signal);
            }
            if (result.state !== 'succeeded') {
                reportUpdateError(result.message || 'Não foi possível atualizar o Codex CLI.');
                try {
                    renderSettings((await request(null, null, signal)).settings);
                } catch {
                    showCatalogRetry();
                }
                return;
            }
            renderSettings(result.settings ?? (await request(null, null, signal)).settings);
            if (updateDialog.open) updateDialog.close();
            updateProgress.textContent = '';
            showPortalNotification({ kind: 'success', text: result.message || 'Codex CLI atualizado.' }, { toFocus: update });
        } catch (error) {
            if (signal.aborted) return;
            reportUpdateError(failureMessage(error));
            if (error.code === 'revision_conflict') loadSettings();
            else showCatalogRetry();
        } finally {
            updating = false;
            refreshControls();
        }
    }

    function checkUpdate(managedInstall) {
        if ((managedInstall ? install : update).disabled) return;
        renderUpdatePlan(null);
        updateDismiss.textContent = 'Cancelar';
        updateDialog.showModal();
        const check = new AbortController();
        updateCheck = check;
        void run(updateStatus, 'Consultando a atualização do Codex CLI…', async (requestSignal) => {
            const result = await request(managedInstall ? 'install_plan' : 'update_plan', {}, AbortSignal.any([requestSignal, check.signal]));
            renderUpdatePlan(result.plan);
            updateStatus.textContent = result.plan.message || '';
            if (!result.plan.can_update) updateDismiss.textContent = 'Fechar';
        }, {
            onError(message) {
                if (!check.signal.aborted) reportUpdateError(message);
            },
        }).finally(() => {
            updateCheck = undefined;
            refreshControls();
            if (!updateDialog.open && !signal.aborted) update.focus({ preventScroll: true });
        });
    }
    update.addEventListener('click', () => checkUpdate(false));
    install.addEventListener('click', () => checkUpdate(true));
    updateDialog.addEventListener('close', () => {
        // Um close enfileirado não pode cancelar uma consulta de um diálogo já reaberto.
        if (updateDialog.open) return;
        updateCheck?.abort();
        if (updating) updateProgress.textContent = updateStatus.textContent;
        updateStatus.textContent = '';
        if (!update.disabled) update.focus({ preventScroll: true });
    });
    updateForm.addEventListener('submit', (event) => {
        if (event.submitter !== updateConfirm) return;
        event.preventDefault();
        if (updateConfirm.disabled) return;
        const plan = updatePlan.id;
        updatePlan = undefined;
        void trackUpdate(() => request('update_start', { plan }, signal));
    });

    executables.addEventListener('change', () => {
        candidate = undefined;
        if (!executables.value || executables.value === configuredPath()) {
            executableStatus.textContent = settings.executable_error || '';
            refreshControls();
            return;
        }
        void run(executableStatus, 'Verificando a versão do executável…', async (requestSignal) => {
            const result = await request('validate', { path: executables.value }, requestSignal);
            candidate = result.candidate;
            executableStatus.textContent = `Versão ${candidate.version} confirmada.`;
        }, {
            onError(message) {
                executables.value = configuredPath();
                executableStatus.textContent = message;
            },
        });
    });

    review.addEventListener('click', () => {
        dialog.querySelector('[data-codex-confirm-path]').textContent = candidate.path;
        dialog.querySelector('[data-codex-confirm-version]').textContent = candidate.version;
        dialog.showModal();
    });

    dialog.addEventListener('cancel', (event) => {
        if (pending) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        dialogStatus.textContent = '';
        (review.disabled ? discover : review).focus({ preventScroll: true });
    });
    dialogForm.addEventListener('submit', (event) => {
        if (event.submitter?.value !== 'save') return;
        event.preventDefault();
        void run(dialogStatus, 'Salvando o executável…', async (requestSignal) => {
            const result = await request('save_executable', { path: candidate.path, version: candidate.version }, requestSignal);
            renderSettings(result.settings);
            if (dialog.open) dialog.close();
            showPortalNotification(result.message ?? { kind: 'success', text: 'Executável do Codex CLI salvo.' });
        });
    });

    model.addEventListener('change', () => {
        renderEfforts();
        renderSpeed(speed.value);
        refreshControls();
    });
    effort.addEventListener('change', refreshControls);
    speed.addEventListener('change', refreshControls);
    for (const field of [comments, summary, execution]) field.addEventListener('change', refreshControls);
    defaults.addEventListener('submit', (event) => {
        event.preventDefault();
        if (saveDefaults.disabled) return;
        const fields = changedActivityDefaults();
        if (executionDefaultsChanged()) Object.assign(fields, {
            model: model.value, reasoning_effort: effort.value, service_tier: speed.value,
        });
        void run(defaultsStatus, 'Salvando padrões das novas conversas…', async (requestSignal) => {
            const result = await request('save_defaults', fields, requestSignal);
            renderSettings({ ...settings, ...result.settings });
            showPortalNotification(result.message ?? { kind: 'success', text: 'Padrões das novas conversas salvos.' });
        });
    });
    retry.addEventListener('click', loadSettings);
    loadSettings();
}

function openCodexSettings() {
    const view = document.querySelector('[data-portal-view="codex"]');
    if (view === currentView) return;
    viewLifetime?.abort();
    currentView = view;
    if (view) {
        viewLifetime = new AbortController();
        mountSettings(view, viewLifetime);
    }
}

document.addEventListener('portal:section', openCodexSettings);
openCodexSettings();
