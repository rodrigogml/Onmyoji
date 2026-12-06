import { shareStore, transact } from './chat-draft-storage.js';

// O limite de texto e a quantidade máxima seguem o contrato das mensagens Web.
export const messageTextLimit = 16000;
const fileCountLimit = 10;
const shareLifetime = 24 * 60 * 60 * 1000;

export async function receiveShare(request, origin) {
    const site = request.headers.get('Sec-Fetch-Site');
    const sender = request.headers.get('Origin');
    const crossOrigin = ['cross-site', 'same-site'].includes(site) || (sender && sender !== origin && sender !== 'null');
    const response = (token) => Response.redirect(new URL(`/?share=${token}`, origin), 303);
    if (crossOrigin) return new Response(null, { status: 403 });

    try {
        const data = await request.formData();
        const files = data.getAll('files').filter((file) => file instanceof File);
        const parts = ['title', 'text', 'url'].map((name) => data.get(name))
            .filter((value) => typeof value === 'string' && value.trim())
            .map((value) => value.trim());
        const text = [...new Set(parts)].join('\n');
        if (!text && !files.length) return response('empty');
        if (files.length > fileCountLimit || [...text].length > messageTextLimit) return response('limit');

        const token = crypto.randomUUID();
        const now = Date.now();
        await transact('readwrite', (store) => {
            const expired = store.index('expiresAt').openKeyCursor(IDBKeyRange.upperBound(now));
            expired.onsuccess = () => {
                const cursor = expired.result;
                if (!cursor) return;
                store.delete(cursor.primaryKey);
                cursor.continue();
            };
            store.add({ text, files, expiresAt: now + shareLifetime }, token);
        }, [shareStore]);
        return response(token);
    } catch {
        return response('unavailable');
    }
}

export function loadShare(token) {
    return transact('readwrite', (store, read, complete) => {
        read(token, (share) => {
            if (share?.expiresAt > Date.now()) complete(share);
            else if (share) store.delete(token);
        });
    }, [shareStore]);
}

export function discardShare(token) {
    return transact('readwrite', (store) => store.delete(token), [shareStore]);
}
