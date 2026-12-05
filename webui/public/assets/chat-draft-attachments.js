const databaseName = 'onmyoji.chat.attachment-drafts';
const storeName = 'drafts';
const tabKey = 'onmyoji.chat.attachment-drafts.tab';
let connection;
let pending = Promise.resolve();

function tabIdentifier() {
    const id = sessionStorage.getItem(tabKey);
    if (/^[a-f0-9]{32}$/.test(id ?? '')) return id;
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const next = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    sessionStorage.setItem(tabKey, next);
    return next;
}

function openDatabase() {
    if (connection) return connection;
    const opening = new Promise((resolve, reject) => {
        const request = indexedDB.open(databaseName, 1);
        let blocked = false;
        request.onupgradeneeded = () => request.result.createObjectStore(storeName);
        request.onerror = () => reject(request.error);
        request.onblocked = () => {
            blocked = true;
            reject(new Error('O armazenamento do rascunho está ocupado.'));
        };
        request.onsuccess = () => {
            const database = request.result;
            if (blocked) {
                database.close();
                return;
            }
            database.onclose = forget;
            database.onversionchange = () => {
                forget();
                database.close();
            };
            resolve(database);
        };
    });
    const forget = () => {
        if (connection === opening) connection = undefined;
    };
    connection = opening;
    opening.catch(forget);
    return opening;
}

function transact(mode, action) {
    const operation = pending.then(async () => {
        const database = await openDatabase();
        return new Promise((resolve, reject) => {
            const options = mode === 'readwrite' ? { durability: 'strict' } : undefined;
            const transaction = database.transaction(storeName, mode, options);
            let request;
            transaction.oncomplete = () => resolve(request?.result);
            transaction.onabort = () => reject(transaction.error ?? new Error('A gravação do rascunho foi interrompida.'));
            try {
                request = action(transaction.objectStore(storeName));
            } catch (error) {
                reject(error);
                transaction.abort();
            }
        });
    });
    pending = operation.catch(() => {});
    return operation;
}

function snapshot(entries) {
    return entries.map(({ file, voiceNote, uploadId, stored }) => ({
        blob: file.slice(0, file.size, file.type),
        name: file.name,
        type: file.type,
        lastModified: file.lastModified,
        voiceNote,
        uploadId,
        stored: stored == null ? null : structuredClone(stored),
    }));
}

function write(store, id, entries) {
    if (entries.length) store.put(entries, id);
    else store.delete(id);
}

export function openAttachmentDrafts(sessionScope) {
    let tab;
    function key(draftId) {
        if (typeof sessionScope !== 'string' || !sessionScope || typeof draftId !== 'string' || !draftId) {
            throw new TypeError('Rascunho sem identificação.');
        }
        tab ??= tabIdentifier();
        return [sessionScope, tab, draftId];
    }

    return {
        async load(draftId) {
            const id = key(draftId);
            const entries = await transact('readonly', (store) => store.get(id));
            return (entries ?? []).map(({ blob, name, type, lastModified, voiceNote, uploadId, stored }) => ({
                file: new File([blob], name, { type, lastModified }), voiceNote, uploadId, stored,
            }));
        },
        async save(draftId, entries) {
            const id = key(draftId);
            const saved = snapshot(entries);
            await transact('readwrite', (store) => write(store, id, saved));
        },
        async move(fromId, toId, entries) {
            const from = key(fromId);
            const to = key(toId);
            const saved = snapshot(entries);
            await transact('readwrite', (store) => {
                write(store, to, saved);
                if (fromId !== toId) store.delete(from);
            });
        },
    };
}
