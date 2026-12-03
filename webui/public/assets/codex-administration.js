import { showPortalNotification } from './portal-notifications.js';

const permissionLabels = new Map([
    ['read-only', 'Somente leitura'],
    ['workspace-write', 'Escrita no workspace'],
    ['danger-full-access', 'Acesso total'],
    ['on-request', 'Quando solicitado'],
    ['never', 'Nunca solicitar'],
]);
const diagnosticLabels = new Map([
    ['ok', 'OK'],
    ['warning', 'Atenção'],
    ['error', 'Erro'],
    ['unknown', 'Indisponível'],
]);

function renderChecks(list, checks) {
    const rows = checks.map(({ label, status, detail }) => {
        const row = document.createElement('div');
        row.className = 'detail-row';
        const term = document.createElement('dt');
        term.textContent = label;
        const definition = document.createElement('dd');
        const result = document.createElement('strong');
        const description = document.createElement('span');
        result.dataset.codexDiagnosticsState = diagnosticLabels.has(status) ? status : 'unknown';
        result.textContent = diagnosticLabels.get(status) || diagnosticLabels.get('unknown');
        description.textContent = detail;
        definition.append(result, description);
        row.append(term, definition);
        return row;
    });
    list.replaceChildren(...rows);
}

function mountDiagnostics(view, lifetime) {
    const button = view.querySelector('[data-codex-run-diagnostics]');
    const dialog = view.querySelector('#codex-diagnostics');
    const progress = dialog.querySelector('[data-codex-diagnostics-progress]');
    const list = dialog.querySelector('[data-codex-diagnostics-list]');
    const error = dialog.querySelector('[data-codex-diagnostics-error]');
    const retry = dialog.querySelector('[data-codex-diagnostics-retry]');
    let request;

    async function read() {
        if (request) return;
        const controller = new AbortController();
        request = controller;
        const signal = AbortSignal.any([lifetime, controller.signal, AbortSignal.timeout(35000)]);
        progress.textContent = 'Executando diagnóstico…';
        progress.hidden = false;
        error.hidden = true;
        retry.hidden = true;
        list.replaceChildren();
        try {
            const response = await fetch('/api/codex/settings?diagnostics=1', {
                signal, cache: 'no-store', mode: 'same-origin', redirect: 'error',
                headers: { Accept: 'application/json' },
            });
            const result = await response.json().catch(() => null);
            signal.throwIfAborted();
            if (response.status === 401) throw new Error('Sessão expirada. Entre novamente no portal.');
            if (!response.ok || result?.ok !== true || !Array.isArray(result.checks) || !result.checks.length) {
                throw new Error(result?.error?.message || 'Não foi possível consultar o diagnóstico do Codex.');
            }
            renderChecks(list, result.checks);
        } catch (cause) {
            if (!controller.signal.aborted && !lifetime.aborted && dialog.open) {
                error.textContent = cause instanceof TypeError || cause.name === 'TimeoutError'
                    ? 'O diagnóstico do Codex não respondeu. Tente novamente.' : cause.message;
                error.hidden = false;
                retry.hidden = false;
            }
        } finally {
            if (request === controller) {
                request = undefined;
                progress.hidden = true;
            }
        }
    }

    button.addEventListener('click', () => {
        dialog.showModal();
        void read();
    });
    retry.addEventListener('click', () => { void read(); });
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        request?.abort();
        request = undefined;
        button.focus({ preventScroll: true });
    });
}

export function mountCodexAdministration(view, { request, run, onPermissions, signal }) {
    mountDiagnostics(view, signal);
    const form = view.querySelector('[data-codex-permissions]');
    const sandbox = form.elements.namedItem('sandbox_mode');
    const approval = form.elements.namedItem('approval_policy');
    const directories = form.elements.namedItem('additional_writable_directories');
    const status = form.querySelector('[data-codex-permissions-status]');
    const save = form.querySelector('button[type="submit"]');
    let current;
    let busy = false;
    let writing = false;

    function values() {
        return {
            sandbox_mode: sandbox.value,
            approval_policy: approval.value,
            additional_writable_directories: directories.value.split(/\r?\n/).map((path) => path.trim()).filter(Boolean),
        };
    }

    function refresh() {
        const disabled = busy || writing || !current;
        sandbox.disabled = approval.disabled = directories.disabled = disabled;
        const draft = values();
        save.disabled = disabled || !draft.sandbox_mode || !draft.approval_policy
            || (draft.sandbox_mode === current.sandbox_mode && draft.approval_policy === current.approval_policy
                && JSON.stringify(draft.additional_writable_directories) === JSON.stringify(current.additional_writable_directories));
        save.toggleAttribute('data-portal-busy', writing);
        save.setAttribute('aria-busy', String(writing));
    }

    function addOptions(select, choices, value) {
        select.replaceChildren(...choices.map((option) => new Option(permissionLabels.get(option) || option, option)));
        select.value = value;
    }

    function render(next) {
        if (writing || JSON.stringify(next) !== JSON.stringify(current)) {
            if (next) {
                addOptions(sandbox, next.allowed_sandbox_modes, next.sandbox_mode);
                addOptions(approval, next.allowed_approval_policies, next.approval_policy);
                directories.value = next.additional_writable_directories.join('\n');
            }
            current = next;
        }
        status.textContent = next ? '' : 'Permissões de execução indisponíveis.';
        refresh();
    }

    form.addEventListener('input', refresh);
    form.addEventListener('change', refresh);
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (save.disabled) return;
        const draft = values();
        writing = true;
        refresh();
        void run(status, 'Salvando permissões…', async (requestSignal) => {
            const result = await request('save_permissions', draft, requestSignal);
            onPermissions(result.settings);
            showPortalNotification({ kind: 'success', text: 'Permissões de execução salvas.' }, { toFocus: save });
        }, {
            onError(message) {
                status.textContent = message;
            },
        }).finally(() => {
            writing = false;
            refresh();
        });
    });
    return {
        render,
        setBusy(value) {
            busy = value;
            refresh();
        },
    };
}
