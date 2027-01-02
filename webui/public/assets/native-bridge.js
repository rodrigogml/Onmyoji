// Contrato da página principal com o aplicativo. A versão é negociada antes do uso.
const transport = globalThis.OnmyojiNative;
const listeners = new Map();
const pending = new Map();
let sequence = 0;
let state = {};
let capabilities = {};
let handshake;

function dispatch(message) {
    if (message.event) {
        if (message.event === 'state') state = message.data;
        for (const fn of listeners.get(message.event) ?? []) fn(message.data);
        return;
    }
    const request = pending.get(message.id);
    if (!request) return;
    pending.delete(message.id);
    clearTimeout(request.timer);
    if (message.error) request.reject(new Error(message.error));
    else request.resolve(message.result);
}

function post(method, params) {
    return new Promise((resolve, reject) => {
        const id = ++sequence;
        const timer = setTimeout(() => {
            pending.delete(id);
            reject(new Error('O aplicativo não respondeu a tempo.'));
        }, method === 'voice.start' || method === 'notice.permission' ? 120000 : 15000);
        pending.set(id, { resolve, reject, timer });
        try { transport.postMessage(JSON.stringify({ v: 1, id, method, params })); }
        catch {
            clearTimeout(timer);
            pending.delete(id);
            reject(new Error('Ponte nativa indisponível.'));
        }
    });
}

export function nativeAvailable(name) { return capabilities[name] === true; }
export function nativeState() { return state; }

export function nativeReady() {
    if (!transport?.postMessage) return Promise.resolve(false);
    if (!handshake) {
        transport.onmessage = event => {
            if (typeof event.data !== 'string') return;
            let item;
            try { item = JSON.parse(event.data); } catch { return; }
            if (item && typeof item === 'object') dispatch(item);
        };
        handshake = post('hello', {}).then(({ version, capabilities: advertised, ...initial }) => {
            if (version !== 1 || !advertised) return false;
            capabilities = advertised;
            state = initial;
            return true;
        }).catch(() => false);
    }
    return handshake;
}

export function onNativeEvent(name, fn) {
    if (!listeners.has(name)) listeners.set(name, new Set());
    const items = listeners.get(name);
    items.add(fn);
    return () => items.delete(fn);
}

export async function nativeCall(method, params = {}) {
    if (!await nativeReady()) throw new Error('Recurso nativo indisponível.');
    return post(method, params);
}

let exporting = false;
export async function exportBlob(name, blob, mime) {
    if (exporting) throw new Error('Uma exportação já está em andamento.');
    exporting = true;
    let detach;
    let timeout;
    try {
        await new Promise((resolve, reject) => {
            timeout = setTimeout(() => reject(new Error('Tempo de salvamento esgotado.')), 180000);
            detach = onNativeEvent('download', data => resolve(data));
            nativeCall('download.blob', { name, mime }).catch(reject);
        }).then(async result => {
            if (result?.cancelled) return;
            if (result?.failed) throw new Error('Falha ao salvar o arquivo.');
            const step = 48 * 1024;
            for (let start = 0; start < blob.size; start += step) {
                const bytes = new Uint8Array(await blob.slice(start, start + step).arrayBuffer());
                const data = btoa(String.fromCharCode(...bytes));
                await nativeCall('download.write', { data, last: start + step >= blob.size });
            }
        });
    } finally {
        clearTimeout(timeout);
        detach?.();
        exporting = false;
    }
}

export { exportBlob as exportMarkdown };
