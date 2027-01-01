import { nativeAvailable, nativeCall, nativeReady, nativeState, onNativeEvent } from './native-bridge.js';
import { receiveShare } from './chat-shared-content.js';
import { showPortalNotification } from './portal-notifications.js';

let sharing = false;

async function importShare() {
    if (sharing || !nativeAvailable('sharing')) return;
    sharing = true;
    try {
        const form = new FormData();
        let name, type, chunks;
        while (true) {
            const part = await nativeCall('share.read');
            if (part.done) {
                form.append('text', part.text);
                break;
            }
            if (part.name) {
                name = part.name;
                type = part.type;
                chunks = [];
            }
            if (part.data) chunks.push(Uint8Array.from(atob(part.data), value => value.charCodeAt(0)));
            if (part.end) form.append('files', new File(chunks, name, { type }));
        }
        // A mesma fila de rascunhos do compartilhamento PWA, sem enviar nada ao agente.
        const request = { headers: new Headers(), formData: async () => form };
        const redirect = await receiveShare(request, location.origin);
        const target = new URL(redirect.headers.get('Location'));
        await nativeCall('share.done');
        if (target.origin === location.origin && target.searchParams.has('share')) location.assign(target);
    } catch {
        await nativeCall('share.done').catch(() => {});
        showPortalNotification({ kind: 'error', text: 'Não foi possível importar o compartilhamento. Confira o tamanho e o acesso aos arquivos.' });
    } finally {
        sharing = false;
    }
}

async function mountVoiceSettings() {
    const form = document.querySelector('[data-native-voice]');
    if (!form || form.dataset.bound || !nativeAvailable('voiceCall')) return;
    form.dataset.bound = '1';
    const status = form.querySelector('[data-native-feedback]');
    const save = form.querySelector('button');
    const inputs = Array.from(form.querySelectorAll('input'));
    function sync() {
        form.elements.silence_seconds.disabled = !form.elements.silence_send.checked;
        form.elements.resume_on_cancel.disabled = !form.elements.interrupt_playback.checked;
    }
    function fill(values) {
        for (const input of inputs) {
            if (input.type === 'checkbox') input.checked = values[input.name] === true;
            else input.value = values[input.name];
        }
        sync();
    }
    try { fill(await nativeCall('voice.get')); }
    catch {
        delete form.dataset.bound;
        showPortalNotification({ kind: 'error', text: 'Não foi possível carregar as opções de voz.' });
        return;
    }
    form.addEventListener('change', sync);
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (save.disabled) return;
        const data = {};
        for (const input of inputs) {
            data[input.name] = input.type === 'checkbox' ? input.checked :
                input.type === 'number' ? input.valueAsNumber : input.value.trim();
        }
        save.disabled = true;
        status.textContent = '';
        try {
            fill(await nativeCall('voice.save', data));
            status.textContent = 'Opções salvas para a próxima ligação.';
        } catch (error) {
            status.textContent = error.message;
        } finally { save.disabled = false; }
    });
    form.hidden = false;
}

function syncCall({ call }) {
    document.documentElement.toggleAttribute('data-native-call', Boolean(call));
    if (call) {
        for (const player of document.querySelectorAll('audio, video')) player.pause();
    }
}

if (await nativeReady()) {
    syncCall(nativeState());
    onNativeEvent('state', syncCall);
    onNativeEvent('share', importShare);
    document.querySelector('.admin-logout')?.addEventListener('formdata', () => { void nativeCall('logout').catch(() => {}); });
    document.addEventListener('portal:section', mountVoiceSettings);
    void mountVoiceSettings();
    if (nativeState().share) void importShare();
}
