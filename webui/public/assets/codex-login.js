import { showPortalNotification } from './portal-notifications.js';

const loginUrl = '/api/codex/login';
const activeStates = new Set(['starting', 'awaiting_authorization', 'validating', 'cancelling', 'signing_out']);
const terminalStates = new Set(['idle', 'connected', 'failed', 'cancelled', 'expired', 'signed_out']);
const progressMessages = {
    starting: 'Solicitando o código de autorização…',
    awaiting_authorization: 'Aguardando autorização na OpenAI…',
    validating: 'Verificando a conta do Codex…',
    cancelling: 'Cancelando a autorização…',
    signing_out: 'Desconectando a conta do Codex…',
};

function responseError(response, result) {
    if (response.status === 401) return 'A sessão do painel expirou. Entre novamente.';
    if (response.status === 403) return 'O painel recusou o acesso ao login do Codex. Entre novamente.';
    const message = result?.error?.message;
    if (typeof message === 'string' && message.trim()) return message;
    if (response.status === 404) {
        return result?.error?.code === 'not_found'
            ? 'O Gateway em execução ainda não oferece a operação de login do Codex.'
            : 'A rota de login do Codex ainda não está disponível no painel em execução.';
    }
    if ([502, 503, 504].includes(response.status)) {
        return 'O serviço de login do Codex está indisponível. Aguarde alguns instantes e consulte o andamento.';
    }
    if (response.ok) {
        return 'O painel recebeu uma resposta inválida do serviço de login do Codex. Consulte o andamento novamente.';
    }
    return 'O painel não conseguiu consultar o login do Codex. Consulte o andamento novamente.';
}

function deviceChallenge(state) {
    const { url, code } = state;
    if (typeof url !== 'string' || url.length > 2048 || /[\x00-\x20\x7f\\]/.test(url)
        || typeof code !== 'string' || !/^[A-Za-z0-9-]{4,32}$/.test(code)) return null;
    try {
        const address = new URL(url);
        if (address.origin === 'https://auth.openai.com' && !address.username && !address.password
            && !address.search && !address.hash) return { url: address.href, code };
    } catch {
        // Um desafio sem endereço válido não fornece um link.
    }
    return null;
}

function mountLogout(view, request, refreshAccount) {
    const action = view.querySelector('[data-codex-account-disconnect]');
    const dialog = view.querySelector('#codex-account-logout');
    const form = dialog.querySelector('form');
    const confirm = form.querySelector('[data-codex-logout-confirm]');
    const cancel = form.querySelector('[data-codex-logout-cancel]');
    const check = form.querySelector('[data-codex-logout-check]');
    const status = dialog.querySelector('[data-codex-logout-status]');
    const error = dialog.querySelector('[data-codex-logout-error]');
    const heading = view.querySelector('#details-title');
    let pending;
    let previousJob;
    let logoutJob;

    async function observe(start) {
        if (pending) return;
        const controller = new AbortController();
        const { signal } = controller;
        pending = controller;
        confirm.disabled = cancel.disabled = true;
        confirm.toggleAttribute('data-portal-busy', true);
        confirm.setAttribute('aria-busy', 'true');
        check.hidden = error.hidden = true;
        status.textContent = start ? progressMessages.signing_out : 'Consultando a desconexão da conta…';
        try {
            let state = await request(signal);
            if (start && state.status !== 'signing_out') {
                previousJob = state.job;
                state = await request(signal, { action: 'logout', confirm: true });
            } else if (!start && !logoutJob && state.job === previousJob && state.status !== 'signing_out') {
                state = { status: 'idle' };
            }
            while (state.status === 'signing_out') {
                logoutJob = state.job;
                status.textContent = state.message || progressMessages.signing_out;
                await new Promise((resolve) => setTimeout(resolve, 1200));
                signal.throwIfAborted();
                state = await request(signal);
            }
            if (state.status === 'signed_out') {
                dialog.close();
                refreshAccount();
                showPortalNotification({ kind: 'success', text: state.message || 'Conta do Codex desconectada.' }, { toFocus: heading });
                return;
            }
            error.textContent = state.status === 'failed' && state.message ? state.message : 'Não foi possível confirmar a desconexão. Confira a conta atual no painel.';
            error.hidden = false;
            refreshAccount();
        } catch (cause) {
            if (!signal.aborted) {
                error.textContent = cause instanceof TypeError || cause.name === 'TimeoutError'
                    ? 'O Codex não respondeu. Consulte o andamento da desconexão.' : cause.message;
                error.hidden = false;
                check.hidden = false;
                check.focus({ preventScroll: true });
            }
        } finally {
            pending = undefined;
            cancel.disabled = false;
            cancel.textContent = 'Fechar';
            status.textContent = '';
            confirm.removeAttribute('data-portal-busy');
            confirm.removeAttribute('aria-busy');
        }
    }

    action.addEventListener('click', () => {
        previousJob = logoutJob = undefined;
        confirm.disabled = check.disabled = false;
        check.hidden = error.hidden = true;
        cancel.textContent = 'Cancelar';
        dialog.showModal();
    });
    form.addEventListener('submit', (event) => {
        if (event.submitter !== confirm) return;
        event.preventDefault();
        if (!confirm.disabled) void observe(true);
    });
    check.addEventListener('click', () => { void observe(false); });
    dialog.addEventListener('cancel', (event) => {
        if (pending) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        (action.disabled || action.hidden ? heading : action).focus({ preventScroll: true });
    });
    return () => pending?.abort();
}

export function mountCodexLogin(view, refreshAccount) {
    const action = view.querySelector('[data-codex-account-action]');
    const dialog = view.querySelector('#codex-account-login');
    const title = dialog.querySelector('#codex-account-login-title');
    const status = dialog.querySelector('[data-codex-login-status]');
    const error = dialog.querySelector('[data-codex-login-error]');
    const device = dialog.querySelector('[data-codex-login-device]');
    const code = dialog.querySelector('[data-codex-login-code]');
    const link = dialog.querySelector('[data-codex-login-link]');
    const copy = dialog.querySelector('[data-codex-login-copy]');
    const copyStatus = dialog.querySelector('[data-codex-login-copy-status]');
    const dismiss = dialog.querySelector('[data-codex-login-dismiss]');
    const cancel = dialog.querySelector('[data-codex-login-cancel]');
    const retry = dialog.querySelector('[data-codex-login-retry]');
    const csrf = dialog.querySelector('[data-codex-login-csrf]').value;
    let monitoring;
    let job;
    let entryAction;
    let retryPoll = false;
    let previousJob;
    let requestedStart = false;

    async function request(signal, body) {
        const options = {
            signal: AbortSignal.any([signal, AbortSignal.timeout(12000)]),
            cache: 'no-store', mode: 'same-origin', redirect: 'error', headers: { Accept: 'application/json' },
        };
        if (body) {
            options.method = 'POST';
            options.headers['Content-Type'] = 'application/json';
            options.headers['X-CSRF-Token'] = csrf;
            options.body = JSON.stringify(body);
        }
        const response = await fetch(loginUrl, options);
        const result = await response.json().catch(() => null);
        options.signal.throwIfAborted();
        if (!response.ok || (!activeStates.has(result?.status) && !terminalStates.has(result?.status))) {
            throw new Error(responseError(response, result));
        }
        return result;
    }

    const closeLogout = mountLogout(view, request, refreshAccount);

    function writeStatus(message) {
        if (status.textContent !== message) status.textContent = message;
    }

    function showDevice(challenge) {
        device.hidden = !challenge;
        const nextCode = challenge?.code || '';
        if (code.value !== nextCode) {
            code.value = nextCode;
            copyStatus.textContent = '';
        }
        if (challenge) link.href = challenge.url;
        else link.removeAttribute('href');
    }

    function showCancel(visible, disabled = false) {
        cancel.hidden = !visible;
        cancel.disabled = disabled;
    }

    function report(message, tryPolling) {
        writeStatus('');
        error.hidden = false;
        error.textContent = message;
        retryPoll = tryPolling;
        retry.textContent = tryPolling ? 'Consultar andamento' : 'Gerar novo código';
        retry.hidden = false;
        showCancel(Boolean(job));
        if (dialog.open) retry.focus({ preventScroll: true });
        else showPortalNotification({ kind: 'error', text: message }, { toFocus: action });
    }

    async function monitor(first, cancelling = false) {
        monitoring?.abort();
        const controller = new AbortController();
        const { signal } = controller;
        monitoring = controller;
        error.hidden = true;
        error.textContent = '';
        retry.hidden = true;
        try {
            let state = await first(signal);
            while (activeStates.has(state.status)) {
                job = state.job || job;
                const challenge = state.status === 'awaiting_authorization' ? deviceChallenge(state) : null;
                showDevice(challenge);
                if (state.status === 'awaiting_authorization' && !challenge) {
                    report('O Codex retornou um endereço ou código de autorização inválido. Consulte o andamento ou cancele a autorização.', true);
                    return;
                }
                showCancel(Boolean(job) && state.status !== 'signing_out', cancelling || state.status === 'validating' || state.status === 'cancelling');
                writeStatus(state.status === 'awaiting_authorization'
                    ? progressMessages.awaiting_authorization : state.message || progressMessages[state.status]);
                await new Promise((resolve) => setTimeout(resolve, 1200));
                signal.throwIfAborted();
                state = await request(signal);
            }
            showDevice(null);
            job = undefined;
            showCancel(false);
            if (state.status === 'connected') {
                if (dialog.open) dialog.close();
                refreshAccount();
                showPortalNotification({ kind: 'success', text: state.message || 'Conta conectada ao Codex.' }, { toFocus: action });
                return;
            }
            if (state.status === 'cancelled' && cancelling) {
                if (dialog.open) dialog.close();
                refreshAccount();
                return;
            }
            report(state.message || 'A autorização terminou. Gere um novo código para continuar.', false);
            if (['failed', 'cancelled', 'expired', 'signed_out'].includes(state.status)) refreshAccount();
        } catch (cause) {
            if (!signal.aborted) {
                const message = cause.name === 'TimeoutError' || cause instanceof TypeError
                    ? 'O Codex não respondeu. Consulte o andamento ou tente novamente.' : cause.message;
                report(message, true);
            }
        } finally {
            if (monitoring === controller) monitoring = undefined;
        }
    }

    function begin() {
        job = undefined;
        previousJob = undefined;
        requestedStart = false;
        showDevice(null);
        writeStatus('Iniciando a autorização do Codex…');
        showCancel(false);
        void monitor(async (signal) => {
            const current = await request(signal);
            if (activeStates.has(current.status)) return current;
            previousJob = current.job;
            requestedStart = true;
            return request(signal, { action: entryAction });
        });
    }

    async function checkAfterError(signal) {
        const current = await request(signal);
        if (!job && !activeStates.has(current.status) && (!requestedStart || current.job === previousJob)) {
            return { status: 'idle', message: 'Nenhuma nova autorização foi encontrada. Gere um novo código para continuar.' };
        }
        return current;
    }

    function cancelLogin() {
        if (!job || cancel.disabled) return;
        const activeJob = job;
        showCancel(true, true);
        showDevice(null);
        writeStatus(progressMessages.cancelling);
        void monitor((signal) => request(signal, { action: 'cancel', job: activeJob }), true);
    }

    action.addEventListener('click', () => {
        entryAction = action.dataset.codexAccountAction;
        title.textContent = entryAction === 'replace' ? 'Alterar conta do Codex' : 'Fazer login no Codex';
        dialog.showModal();
        title.focus({ preventScroll: true });
        if (!monitoring && !job && (retry.hidden || !retryPoll)) begin();
    });
    copy.addEventListener('click', async () => {
        const value = code.value;
        if (!value) return;
        try {
            await navigator.clipboard.writeText(value);
            if (!dialog.open || !dialog.isConnected || code.value !== value) return;
            copyStatus.textContent = '';
            showPortalNotification({ kind: 'success', text: 'Código copiado.' },
                { dialog, key: 'codex-login-copy', toFocus: copy });
        } catch {
            if (code.value !== value) return;
            code.focus();
            code.select();
            copyStatus.textContent = 'Use a opção Copiar do navegador no código selecionado.';
        }
    });
    retry.addEventListener('click', () => {
        if (retryPoll) {
            writeStatus('Consultando a autorização do Codex…');
            void monitor(checkAfterError);
        } else {
            begin();
        }
    });
    dismiss.addEventListener('click', () => dialog.close());
    cancel.addEventListener('click', cancelLogin);
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        (action.disabled ? view.querySelector('#details-title') : action).focus({ preventScroll: true });
    });
    return () => {
        monitoring?.abort();
        closeLogout();
        showDevice(null);
    };
}
