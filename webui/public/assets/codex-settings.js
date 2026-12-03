import { showPortalNotification } from './portal-notifications.js';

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
    const defaults = view.querySelector('[data-codex-defaults]');
    const model = defaults.elements.namedItem('model');
    const effort = defaults.elements.namedItem('reasoning_effort');
    const saveDefaults = defaults.querySelector('button[type="submit"]');
    const retry = defaults.querySelector('[data-codex-retry]');
    const defaultsStatus = defaults.querySelector('[data-codex-defaults-status]');
    let settings;
    let candidate;
    let discovery;
    let pending = false;
    const verifiedPaths = new Set();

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
            options.body = JSON.stringify({ action, revision: settings.revision, ...data });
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

    function refreshControls() {
        const searching = Boolean(discovery);
        discover.disabled = pending || searching || !settings?.revision;
        discover.toggleAttribute('data-portal-busy', searching);
        discover.setAttribute('aria-busy', String(searching));
        executables.disabled = pending || executables.options.length < 2;
        review.disabled = pending || !candidate || candidate.path === settings?.executable;
        model.disabled = pending || model.options.length < 2;
        effort.disabled = pending || effort.options.length < 2;
        retry.disabled = pending;
        saveDefaults.disabled = model.disabled
            || (model.value === (settings?.model || '') && effort.value === (settings?.reasoning_effort || ''));
        for (const button of dialogForm.querySelectorAll('button')) button.disabled = pending;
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

    function renderSettings(next) {
        if (settings && settings.revision !== next.revision) {
            resetDiscovery();
            if (dialog.open) dialog.close();
        }
        if (executables.value === '') {
            executableStatus.textContent = next.executable_error || '';
        }
        settings = next;
        activePath.textContent = settings.executable || 'Não configurado';
        activeVersion.textContent = settings.version || (settings.executable ? 'Indisponível' : '—');
        const recommended = settings.models.find(({ id }) => id === settings.default_model);
        const label = recommended ? `Padrão do Codex CLI (${recommended.label || recommended.id})` : 'Padrão do Codex CLI';
        addOptions(model, label, settings.models, settings.model);
        renderEfforts(settings.reasoning_effort);
        defaultsStatus.textContent = settings.catalog_error
            || (!settings.models.length ? 'O Codex CLI não retornou modelos disponíveis.' : '');
        retry.hidden = !defaultsStatus.textContent;
    }

    function clearCandidates(placeholder) {
        verifiedPaths.clear();
        candidate = undefined;
        addOptions(executables, placeholder, []);
    }

    function resetDiscovery() {
        discovery?.abort();
        discovery = undefined;
        discoveryStatus.textContent = '';
        clearCandidates('Procure os executáveis primeiro');
        refreshControls();
    }

    function showDiscoveryResult(result) {
        for (const { path, version } of result.candidates) {
            if (verifiedPaths.has(path)) continue;
            const active = path === settings.executable ? ' · Configurado' : '';
            verifiedPaths.add(path);
            executables.add(new Option(`${version}${active} · ${path}`, path));
        }
        const count = verifiedPaths.size;
        const verified = count === 1 ? '1 executável verificado.' : `${count} executáveis verificados.`;
        const placeholder = executables.options[0];
        if (count && placeholder.textContent !== 'Selecione um executável') placeholder.textContent = 'Selecione um executável';
        if (!count && !result.job) placeholder.textContent = 'Nenhum executável encontrado';

        let message = count ? verified : 'Nenhum executável do Codex CLI foi localizado.';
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
                executables.value = '';
            }
            if (error.code === 'revision_conflict') {
                resetDiscovery();
                try {
                    renderSettings((await request(null, null, signal)).settings);
                } catch {
                    settings = undefined;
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
            renderSettings((await request(null, null, requestSignal)).settings);
        }, {
            onError(message) {
                defaultsStatus.textContent = message;
                retry.hidden = false;
            },
        });
    }

    async function discoverExecutables() {
        if (discovery || pending || !settings?.revision) return;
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
            if (!verifiedPaths.size) executables.options[0].textContent = 'Procure os executáveis primeiro';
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

    executables.addEventListener('change', () => {
        candidate = undefined;
        if (!executables.value) {
            executableStatus.textContent = '';
            refreshControls();
            return;
        }
        void run(executableStatus, 'Verificando a versão do executável…', async (requestSignal) => {
            const result = await request('validate', { path: executables.value }, requestSignal);
            candidate = result.candidate;
            executableStatus.textContent = candidate.path === settings.executable
                ? `Versão ${candidate.version} já configurada.`
                : `Versão ${candidate.version} confirmada.`;
        }, {
            onError(message) {
                executables.value = '';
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
        refreshControls();
    });
    effort.addEventListener('change', refreshControls);
    defaults.addEventListener('submit', (event) => {
        event.preventDefault();
        if (saveDefaults.disabled) return;
        void run(defaultsStatus, 'Salvando padrões das novas conversas…', async (requestSignal) => {
            const result = await request('save_defaults', { model: model.value, reasoning_effort: effort.value }, requestSignal);
            renderSettings(result.settings);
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
