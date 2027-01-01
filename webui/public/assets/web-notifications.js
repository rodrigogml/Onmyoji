import { showPortalNotification } from './portal-notifications.js';
import { noticeContent } from './notice-content.js';
import { mountNoticeSettings } from './notice-settings.js';
import { nativeAvailable, nativeCall, nativeReady, nativeState, onNativeEvent } from './native-bridge.js';

const shell = document.querySelector('[data-notice-scope]');
if (shell) start(shell);

function start(shell) {
    const storageKey = 'onmyoji.web-notifications.' + shell.dataset.noticeScope;
    let timer, running = false, failures = 0, stopped = false;
    let settings;
    const logout = document.querySelector('.admin-logout');

    // O identificador local não autentica o usuário. Toda operação exige a mesma sessão do chat.
    function read() {
        try {
            const saved = JSON.parse(localStorage.getItem(storageKey));
            return /^[a-f0-9]{32}$/.test(saved?.device ?? '') ? saved : null;
        } catch { return null; }
    }

    function save(value) {
        if (value) localStorage.setItem(storageKey, JSON.stringify(value));
        else localStorage.removeItem(storageKey);
        syncNativeDevice();
        schedule();
    }

    function syncNativeDevice() {
        if (!nativeAvailable('notifications')) return;
        const current = read();
        const device = current?.enabled && current.native ? current.device : '';
        void nativeCall('notice.device', { device }).catch(() => {});
    }

    async function request(fields) {
        let response, reply;
        try {
            response = await fetch('/api/conversations/notifications', {
                method: 'POST', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
                signal: AbortSignal.timeout(10000),
                headers: { 'Content-Type': 'application/json', Accept: 'application/json',
                    'X-CSRF-Token': shell.dataset.noticeCsrf },
                body: JSON.stringify(fields),
            });
            reply = await response.json();
        } catch {
            throw new Error('Não foi possível acessar as notificações. Verifique a conexão e tente novamente.');
        }
        if (response.status === 401 || response.status === 403) {
            stopped = true;
            throw new Error('Entre novamente no portal para gerenciar as notificações.');
        }
        if (!response.ok) throw new Error(reply?.error?.message || 'Não foi possível consultar o Gateway. Confira o serviço de conversas Web.');
        return reply;
    }

    function visible() {
        if (read()?.native && nativeState().notices && nativeState().call) return false;
        return !stopped && !document.hidden && document.hasFocus()
            && !document.querySelector('dialog:modal, #settings-drawer[role="dialog"], #portal-view[aria-busy="true"]');
    }

    function schedule(delay = 0) {
        clearTimeout(timer);
        if (!running && !stopped && !document.hidden && document.hasFocus() && read()?.enabled) {
            timer = setTimeout(poll, delay);
        }
    }

    async function poll() {
        const local = read();
        if (running || stopped || !local?.enabled) return;
        if (!visible()) { schedule(1500); return; }
        running = true;
        try {
            const { device } = local;
            const page = await request({ action: 'claim', device });
            const current = read();
            if (!current?.enabled || current.device !== device) return;
            if (!page.registered) {
                save(null);
                settings?.reload();
                return;
            }
            if (current.push !== page.push) {
                save({ ...local, push: page.push });
                settings?.reload();
            }
            if (!visible()) return;
            for (const item of page.items) {
                const message = noticeContent(item);
                if (!message) continue;
                if (local.native && nativeAvailable('notifications')) {
                    await nativeCall('notice.post', { id: item.id, conversation: item.conversation }).catch(() => {});
                }
                showPortalNotification({ kind: 'info', text: message.text }, {
                    key: 'notice-' + item.id, passive: true,
                    conversationLink: item.kind === 'email.received' ? message.href : null,
                });
            }
            if (page.ticket) await request({ action: 'ack', device, ticket: page.ticket });
            failures = 0;
        } catch {
            failures = Math.min(failures + 1, 4);
        } finally {
            running = false;
            schedule(2000 * 2 ** failures);
        }
    }

    function mount() {
        const root = document.querySelector('[data-notice-settings]');
        if (settings?.root === root) return;
        settings?.dispose();
        settings = root ? mountNoticeSettings(root, { read, save, request, schedule }) : null;
    }

    // formdata também cobre o submit() ao confirmar a saída de um editor com alterações.
    logout?.addEventListener('formdata', event => {
        const current = read();
        if (!current?.enabled) return;
        event.formData.set('notice_device', current.device);
        stopped = true;
        if (current.push) navigator.serviceWorker?.controller?.postMessage({ type: 'onmyoji:logout' });
        save(null);
    });
    window.addEventListener('storage', event => {
        if (event.key === storageKey || event.key === null) {
            schedule();
            settings?.reload();
        }
    });
    document.addEventListener('portal:section', mount);
    for (const type of ['focus', 'blur', 'pageshow']) window.addEventListener(type, () => schedule());
    document.addEventListener('visibilitychange', () => schedule());
    window.addEventListener('pagehide', () => clearTimeout(timer));
    void nativeReady().then(() => {
        syncNativeDevice();
        if (nativeAvailable('notifications')) settings?.reload();
    });
    onNativeEvent('state', () => schedule());
    mount();
    schedule();
}
