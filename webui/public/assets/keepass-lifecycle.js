const sections = { access: 'keepass-access', settings: 'keepass' };
const activityInterval = 12_000;

function readGrant(view) {
    if (!view) return null;
    const { keepassScope: scope, keepassGrant: token, keepassCsrf: csrf,
        keepassExpires, keepassServerTime } = view.dataset;
    if (!Object.hasOwn(sections, scope) || !/^[a-f0-9]{64}$/.test(token) || !csrf) return null;
    return { scope, token, csrf, expiresAt: Number(keepassExpires), serverTime: Number(keepassServerTime), view };
}

function screenAction(grant, action, options = {}) {
    const body = new URLSearchParams({
        csrf: grant.csrf, revision: '', action: 'keepass-screen:' + action, grant: grant.token,
    });
    return fetch('?section=' + sections[grant.scope], {
        ...options, method: 'POST', body, credentials: 'same-origin', mode: 'same-origin',
        redirect: 'error', cache: 'no-store', headers: { Accept: 'application/json' },
    });
}

function hideView(view) {
    view.hidden = true;
    for (const dialog of view.querySelectorAll('dialog[open]')) dialog.close();
    for (const field of view.querySelectorAll('input[type="password"], input[data-portal-secret]')) field.value = '';
}

export function createKeepassLifecycle(refresh) {
    const retired = new Set();
    let active = null;
    let timeout;

    const canPresent = (view) => !view || !retired.has(view.dataset.keepassGrant);

    function retire(grant) {
        retired.add(grant.token);
        hideView(grant.view);
        if (active?.token === grant.token) {
            active = null;
            clearTimeout(timeout);
        }
    }

    function sendLock(grant, duringPageHide = false) {
        const options = duringPageHide ? { keepalive: true } : { signal: AbortSignal.timeout(5000) };
        return screenAction(grant, 'lock', options).then((response) => response.ok, () => false);
    }

    async function expire(grant) {
        if (active !== grant) return;
        retire(grant);
        await sendLock(grant);
        if (grant.view.isConnected) refresh(grant.view);
    }

    function timeLeft(grant) {
        return Math.min(grant.monotonicDeadline - performance.now(), grant.deadline - Date.now());
    }

    function watch(grant) {
        if (active !== grant) return;
        clearTimeout(timeout);
        const delay = timeLeft(grant);
        if (delay <= 0) void expire(grant);
        else timeout = setTimeout(() => watch(grant), delay);
    }

    function setDeadline(grant, expiresAt, serverTime) {
        if (!Number.isSafeInteger(expiresAt) || !Number.isSafeInteger(serverTime) || expiresAt <= serverTime) {
            void expire(grant);
            return;
        }
        if (serverTime > grant.observedAt || (serverTime === grant.observedAt && expiresAt > grant.observedExpiry)) {
            const duration = Math.min((expiresAt - serverTime) * 1000, 2_147_483_647);
            grant.monotonicDeadline = performance.now() + duration;
            grant.deadline = Date.now() + duration;
            grant.observedAt = serverTime;
            grant.observedExpiry = expiresAt;
        }
        watch(grant);
    }

    function observe(view) {
        const grant = readGrant(view);
        if (!grant) {
            active = null;
            clearTimeout(timeout);
            return;
        }
        if (!canPresent(view)) {
            hideView(view);
            return;
        }
        if (active?.token !== grant.token) {
            active = { ...grant, observedAt: -Infinity, observedExpiry: 0, lastActivity: -Infinity, pending: false };
        } else {
            active.view = view;
        }
        setDeadline(active, grant.expiresAt, grant.serverTime);
    }

    function leaving(view, destination) {
        const grant = readGrant(view);
        if (!grant || sections[grant.scope] === destination || (grant.scope === 'settings' && destination === 'mcp-nfse')) return undefined;
        retire(grant);
        return { 'X-Onmyoji-KeePass-Leaving': grant.scope + ':' + grant.token };
    }

    function discard(view) {
        const grant = readGrant(view);
        if (!grant) return;
        retire(grant);
        void sendLock(grant, true);
    }

    async function activity(event) {
        const grant = active;
        if (!event.isTrusted || !grant || grant.view.hidden || document.hidden) return;
        if (timeLeft(grant) <= 0) {
            void expire(grant);
            return;
        }
        const now = performance.now();
        if (grant.pending || now - grant.lastActivity < activityInterval) return;
        grant.pending = true;
        grant.lastActivity = now;
        try {
            const response = await screenAction(grant, 'activity', { signal: AbortSignal.timeout(8000) });
            if (active !== grant) return;
            if (response.status === 403) {
                void expire(grant);
                return;
            }
            if (!response.ok) return;
            const result = await response.json();
            if (active === grant && result.ok) setDeadline(grant, result.expiresAt, result.serverTime);
        } catch {
            // A tela continua válida somente até o prazo já confirmado pelo servidor.
        } finally {
            grant.pending = false;
        }
    }

    for (const type of ['pointerdown', 'keydown', 'input', 'wheel']) {
        document.addEventListener(type, activity, { capture: true, passive: true });
    }
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && active) watch(active);
    });
    window.addEventListener('pagehide', () => {
        const grant = active ?? readGrant(document.getElementById('portal-view'));
        if (!grant) return;
        retire(grant);
        void sendLock(grant, true);
    });

    return {
        observe, leaving, discard, canPresent,
        retryLock: (view) => {
            const grant = readGrant(view);
            return grant ? sendLock(grant) : Promise.resolve(false);
        },
    };
}
