import { nativeAvailable, nativeCall, nativeState, onNativeEvent } from './native-bridge.js';

function deviceName() {
    if (nativeAvailable('notifications')) return 'Onmyōji · Android';
    const ua = navigator.userAgent;
    const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox|FxiOS/.test(ua) ? 'Firefox'
        : /Chrome|CriOS/.test(ua) ? 'Chrome' : /Safari/.test(ua) ? 'Safari' : 'Navegador';
    const platform = /Android/.test(ua) ? 'Android' : /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad'
        : /Windows/.test(ua) ? 'Windows' : /Macintosh/.test(ua) ? 'Mac' : /Linux/.test(ua) ? 'Linux' : '';
    return [browser, platform].filter(Boolean).join(' · ');
}

function applicationKey(key) {
    const base64 = key.replaceAll('-', '+').replaceAll('_', '/') + '='.repeat((4 - key.length % 4) % 4);
    return Uint8Array.from(atob(base64), c => c.charCodeAt(0));
}

function canPush() {
    if (nativeAvailable('notifications')) return false;
    return window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

function hint(publicKey, local) {
    if (!window.isSecureContext) return 'Abra o portal por HTTPS para receber notificações em segundo plano.';
    if (!canPush()) return 'Este navegador permite apenas avisos no portal. No iPhone ou iPad, adicione o aplicativo à Tela de Início e abra-o pelo ícone.';
    if (Notification.permission === 'denied') return 'O navegador bloqueou os avisos do sistema. Você pode usar só o portal ou liberar a permissão nas configurações do navegador.';
    if (!publicKey) return 'O Web Push está indisponível. Confira as dependências do daemon e o endereço do portal.';
    if (local?.push_status === 'expired') return 'A inscrição expirou. Ative novamente para receber avisos em segundo plano.';
    if (local?.push_status === 'failed') return 'O último envio falhou. Confira a permissão e teste novamente.';
    if (local?.push_status === 'retry') return 'O serviço de push está indisponível. O Gateway tentará novamente.';
    if (local?.push) return 'Com o portal em uso, o aviso aparece aqui. Em segundo plano, ele chega pelo sistema.';
    return 'Ative para receber notificações mesmo com o portal fechado. O navegador poderá solicitar sua permissão.';
}

function compatible(subscription, key) {
    const previous = subscription?.options?.applicationServerKey;
    return subscription && (!previous || String(new Uint8Array(previous)) === String(key));
}

async function subscribe(registration, key, expired) {
    if (Notification.permission !== 'granted' && await Notification.requestPermission() !== 'granted') {
        throw new Error('A permissão não foi concedida. Você pode usar os avisos só no portal.');
    }
    const applicationServerKey = applicationKey(key);
    let subscription = await registration.pushManager.getSubscription();
    if (subscription && (expired || !compatible(subscription, applicationServerKey))) {
        await subscription.unsubscribe();
        subscription = null;
    }
    subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey });
    const { endpoint, keys } = subscription.toJSON();
    return { endpoint, keys };
}

export function mountNoticeSettings(root, { read, save, request, schedule }) {
    const field = name => root.querySelector('[data-notice-' + name + ']');
    const state = field('state'), status = field('status'), permission = field('permission');
    const label = field('label'), email = field('email'), push = field('push'), portal = field('portal');
    const channels = root.querySelector('[data-native-channels]');
    const test = field('test'), retry = field('retry'), list = field('devices'), confirm = field('confirm');
    let snapshot, registration, device, pending, closed, removing, testTimer, needsRenewal;
    const local = () => snapshot?.devices.find(item => item.id === snapshot.current);
    const permissionLabels = { default: 'Permissão ainda não solicitada', denied: 'Permissão bloqueada', granted: 'Permissão concedida' };

    function feedback(text, error = false) {
        status.textContent = text;
        status.toggleAttribute('data-error', error);
    }

    function renderDevices() {
        list.replaceChildren();
        field('empty').hidden = Boolean(snapshot.devices.length);
        for (const item of snapshot.devices) {
            const row = document.createElement('li');
            const info = document.createElement('div');
            const name = document.createElement('strong');
            name.textContent = item.label + (item.id === snapshot.current ? ' (este dispositivo)' : '');
            const description = document.createElement('small');
            const app = item.id === snapshot.current && read()?.native && nativeAvailable('notifications');
            description.textContent = (app ? 'Aplicativo e sistema' : item.push ? 'Portal e sistema' : 'Só no portal') + ' · '
                + (item.email ? 'Conversas por e-mail' : 'Avisos de e-mail desativados');
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'primary-button secondary-button';
            remove.textContent = 'Remover';
            remove.setAttribute('aria-label', 'Remover ' + name.textContent);
            remove.addEventListener('click', () => {
                removing = item;
                field('remove-text').textContent = 'Você deixará de receber notificações em ' + item.label + '.';
                confirm.returnValue = '';
                confirm.showModal();
            });
            info.append(name, description);
            row.append(info, remove);
            list.append(row);
        }
    }

    function render() {
        if (closed || !snapshot) return;
        const current = local();
        const allowed = canPush() && Notification.permission !== 'denied' && snapshot.public_key && registration;
        field('prepare').hidden = Boolean(snapshot.public_key);
        const activePush = current?.push && allowed && !needsRenewal && Notification.permission === 'granted';
        state.textContent = !current ? 'Desativadas' : activePush ? 'Portal e sistema' : 'Só no portal';
        state.toggleAttribute('data-active', Boolean(current));
        permission.textContent = canPush() ? permissionLabels[Notification.permission] : 'Sem suporte a Web Push';
        field('hint').textContent = canPush() && !registration && Notification.permission !== 'denied'
            ? 'O aplicativo ainda não está pronto. Recarregue o portal para habilitar o Web Push.' : hint(snapshot.public_key, current);
        if (allowed && current?.push && !activePush) {
            field('hint').textContent = 'Ative novamente o envio em segundo plano para renovar a inscrição deste navegador.';
        }
        field('label-field').hidden = Boolean(current);
        if (current) label.value = current.label;
        push.hidden = Boolean(activePush) || !allowed;
        push.textContent = current ? 'Ativar em segundo plano' : 'Ativar neste dispositivo';
        portal.hidden = Boolean(current && !current.push);
        portal.classList.toggle('secondary-button', !push.hidden || Boolean(current));
        test.hidden = !current;
        test.disabled = Boolean(current?.push && !activePush);
        if (channels && nativeAvailable('notifications')) {
            const enabled = current && read()?.native && nativeState().notices;
            channels.hidden = false;
            field('prepare').hidden = true;
            permission.textContent = nativeState().notices ? 'Avisos permitidos no Android' : 'Sem permissão no Android';
            field('hint').textContent = 'O Android pode exibir avisos enquanto o aplicativo estiver em uso ou durante uma ligação. Ajuste o som e a vibração por canal.';
            state.textContent = !current ? 'Desativadas' : enabled ? 'Aplicativo e sistema' : 'Só no aplicativo';
            push.hidden = Boolean(enabled);
            push.textContent = 'Ativar no Android';
            portal.hidden = Boolean(current && !read()?.native);
            portal.textContent = 'Usar só no aplicativo';
            test.disabled = false;
        }
        email.checked = Boolean(current?.email);
        email.disabled = !current;
        retry.hidden = true;
        renderDevices();
    }

    async function run(operation) {
        if (pending || closed) return;
        pending = true;
        const controls = Array.from(root.querySelectorAll('button:enabled, input:enabled'));
        controls.forEach(control => { control.disabled = true; });
        root.setAttribute('aria-busy', 'true');
        feedback('');
        let failure;
        try {
            await operation();
        } catch (error) {
            failure = error instanceof DOMException ? 'Não foi possível ativar as notificações. Confira a permissão do navegador e tente novamente.' : error.message;
        } finally {
            pending = false;
            root.removeAttribute('aria-busy');
            controls.forEach(control => { control.disabled = false; });
            render();
            if (failure) {
                feedback(failure, true);
                retry.hidden = false;
                if (!snapshot) state.textContent = 'Indisponíveis';
            }
        }
    }

    async function load() {
        const saved = read();
        device = saved?.device ?? Array.from(crypto.getRandomValues(new Uint8Array(16)),
            byte => byte.toString(16).padStart(2, '0')).join('');
        if (!saved) {
            try { save({ device, enabled: false }); }
            catch { throw new Error('Permita o armazenamento local para identificar este navegador.'); }
        }
        const ready = canPush() ? Promise.race([navigator.serviceWorker.ready,
            new Promise(resolve => setTimeout(() => resolve(null), 3500))]) : null;
        const result = await request({ action: 'settings', device });
        registration = await ready;
        if (closed || read()?.device !== device) return;
        snapshot = result;
        const current = local();
        needsRenewal = false;
        if (current?.push && registration && result.public_key && Notification.permission === 'granted') {
            try {
                const subscription = await registration.pushManager.getSubscription();
                needsRenewal = !compatible(subscription, applicationKey(result.public_key));
            } catch { needsRenewal = true; }
            if (closed || read()?.device !== device) return;
        }
        if (!current && !label.value) label.value = deviceName();
        if (saved?.enabled !== Boolean(current) || saved?.push !== Boolean(current?.push)) {
            save({ device, enabled: Boolean(current), push: Boolean(current?.push), native: Boolean(saved?.native && current) });
        }
    }

    function reload() { return run(load); }

    async function activate(background) {
        if (!label.value.trim()) throw new Error('Informe um nome para este dispositivo.');
        const native = nativeAvailable('notifications');
        if (native && background) {
            const permission = await nativeCall('notice.permission');
            if (!permission.notices) throw new Error('Libere as notificações para o Onmyōji nos ajustes do Android.');
        }
        const subscription = background && !native ? await subscribe(registration, snapshot.public_key, local()?.push_status === 'expired') : null;
        const result = await request({ action: 'register', device, label: label.value.trim(), subscription });
        Object.assign(snapshot, result);
        needsRenewal = false;
        save({ device, enabled: true, push: background && !native, native: background && native });
        if (!background) await unsubscribe();
        feedback(background ? 'Notificações ativadas neste dispositivo.' : native ? 'Avisos só no aplicativo.' : 'Avisos ativados só no portal.');
    }

    async function unsubscribe() {
        if (!registration) return;
        try { await (await registration.pushManager.getSubscription())?.unsubscribe(); }
        catch { /* O servidor já retirou a inscrição. */ }
    }

    push.addEventListener('click', () => run(() => activate(true)));
    portal.addEventListener('click', () => run(() => activate(false)));
    retry.addEventListener('click', reload);
    email.addEventListener('change', () => run(async () => {
        Object.assign(snapshot, await request({ action: 'email', device, enabled: email.checked }));
        feedback('Preferência salva neste dispositivo.');
    }));
    confirm.addEventListener('close', () => {
        if (confirm.returnValue !== 'remove' || !removing) return;
        const { id } = removing;
        removing = undefined;
        void run(async () => {
            Object.assign(snapshot, await request({ action: 'remove', id }));
            if (id === snapshot.current) {
                save({ device, enabled: false, push: false });
                await unsubscribe();
            }
            feedback('Dispositivo removido.');
        });
    });

    async function checkPush(id, remaining) {
        if (closed || !local()?.push) return;
        try {
            const result = await request({ action: 'settings', device, test: id });
            if (closed || !local()?.push || pending) return;
            snapshot = result;
            const delivery = result.test_status;
            if (delivery === 'queued' && remaining > 0) {
                testTimer = setTimeout(() => checkPush(id, remaining - 1), 1500);
                return;
            }
            if (!delivery || delivery === 'queued') feedback('O envio ainda não foi confirmado. Confira o dispositivo em instantes.');
            if (delivery === 'sent') feedback('O serviço de push aceitou o teste. Confira as notificações do sistema.');
            if (delivery === 'expired' || delivery === 'failed') feedback('O serviço não aceitou o teste. Revise a inscrição.', true);
            if (delivery === 'retry') feedback('O envio será repetido automaticamente.');
            render();
        } catch { feedback('Não foi possível confirmar o teste. Consulte novamente.', true); }
    }

    test.addEventListener('click', () => run(async () => {
        const result = await request({ action: 'test', device });
        if (result.channel === 'portal') {
            feedback('Confira o aviso no portal.');
            schedule();
        } else {
            feedback('Enviando o teste pelo serviço de push…');
            clearTimeout(testTimer);
            testTimer = setTimeout(() => checkPush(result.id, 6), 1200);
        }
    }));

    const repaint = () => { if (!pending) render(); };
    const detach = onNativeEvent('state', repaint);
    channels?.addEventListener('click', event => {
        const channel = event.target.closest('[data-channel]')?.dataset.channel;
        if (channel) void run(() => nativeCall('notice.settings', { channel }));
    });
    window.addEventListener('focus', repaint);
    void reload();
    return { root, reload, dispose() {
        closed = true;
        detach();
        clearTimeout(testTimer);
        window.removeEventListener('focus', repaint);
    } };
}
