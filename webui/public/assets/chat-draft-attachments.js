const databaseName = 'onmyoji.chat.attachment-drafts';
const storeName = 'drafts';
const tabKey = 'onmyoji.chat.attachment-drafts.tab';
let connection;
let pending = Promise.resolve();

function legacyTabIdentifier() {
    try {
        const id = sessionStorage.getItem(tabKey);
        return /^[a-f0-9]{32}$/.test(id ?? '') ? id : null;
    } catch {
        return null;
    }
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
            const store = transaction.objectStore(storeName);
            let result;
            let failure;
            transaction.oncomplete = () => resolve(result);
            transaction.onabort = () => reject(failure ?? transaction.error ?? new Error('A gravação do rascunho foi interrompida.'));
            const step = (operation) => {
                try {
                    operation();
                } catch (error) {
                    failure = error;
                    transaction.abort();
                }
            };
            const read = (id, next) => {
                const request = store.get(id);
                request.onsuccess = () => step(() => next(request.result));
            };
            step(() => action(store, read, (value) => { result = value; }));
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

function emptyDraft() {
    return { text: '', entries: [], attempt: null };
}

function matches(draft, expected) {
    return draft.text === expected.text && sameUploads(draft.entries, expected.uploadIds);
}

function sameUploads(entries, uploadIds) {
    return entries.length === uploadIds.length && entries.every(({ uploadId }, index) => uploadId === uploadIds[index]);
}

function compareWith(expected) {
    if (typeof expected?.text !== 'string' || !Array.isArray(expected.uploadIds)) {
        throw new TypeError('Revisão do rascunho inválida.');
    }
    return { text: expected.text, uploadIds: [...expected.uploadIds] };
}

function update(id, mutate) {
    return transact('readwrite', (store, read, complete) => {
        read(id, (saved) => {
            const draft = saved ?? emptyDraft();
            complete(mutate(draft, (next) => store.put(next, id)));
        });
    });
}

export function openAttachmentDrafts(accountScope, legacySessionScope) {
    function key(draftId) {
        if (typeof accountScope !== 'string' || !accountScope || typeof draftId !== 'string' || !draftId) {
            throw new TypeError('Rascunho sem identificação.');
        }
        return [accountScope, draftId];
    }

    function legacyKey(draftId) {
        if (typeof legacySessionScope !== 'string' || !legacySessionScope) return null;
        const tab = legacyTabIdentifier();
        return tab ? [legacySessionScope, tab, draftId] : null;
    }

    return {
        async load(draftId, legacyText = null) {
            const id = key(draftId);
            const older = legacyKey(draftId);
            const text = legacySessionScope && typeof legacyText === 'string' ? legacyText : '';
            const mode = older || text ? 'readwrite' : 'readonly';
            const draft = await transact(mode, (store, read, complete) => read(id, (saved) => {
                if (saved !== undefined) {
                    if (older) store.delete(older);
                    complete({ ...saved, migrated: false });
                    return;
                }
                const migrate = (entries = []) => {
                    const migrated = { text, entries, attempt: null };
                    const hasLegacyDraft = Boolean(text || entries.length);
                    if (hasLegacyDraft) store.put(migrated, id);
                    if (older && entries.length) store.delete(older);
                    complete({ ...migrated, migrated: hasLegacyDraft });
                };
                if (older) read(older, migrate);
                else migrate();
            }));
            const entries = draft.entries.map(({ blob, name, type, lastModified, voiceNote, uploadId, stored }) => ({
                file: new File([blob], name, { type, lastModified }), voiceNote, uploadId, stored,
            }));
            return { text: draft.text, entries, attempt: draft.attempt, migrated: draft.migrated };
        },
        async saveText(draftId, text) {
            const id = key(draftId);
            if (typeof text !== 'string') throw new TypeError('Texto do rascunho inválido.');
            await update(id, (draft, write) => {
                const attempt = draft.text.trim() === text.trim() ? draft.attempt : null;
                write({ ...draft, text, attempt });
            });
        },
        async save(draftId, entries) {
            const id = key(draftId);
            const saved = snapshot(entries);
            const uploadIds = saved.map(({ uploadId }) => uploadId);
            await update(id, (draft, write) => {
                const attempt = sameUploads(draft.entries, uploadIds) ? draft.attempt : null;
                write({ ...draft, entries: saved, attempt });
            });
        },
        async saveStaged(draftId, entries) {
            const id = key(draftId);
            const staged = new Map(entries.filter(({ stored }) => stored != null)
                .map(({ uploadId, stored }) => [uploadId, structuredClone(stored)]));
            if (!staged.size) return;
            await update(id, (draft, write) => {
                if (!draft.entries.some(({ uploadId }) => staged.has(uploadId))) return;
                const attachments = draft.entries.map((entry) => staged.has(entry.uploadId)
                    ? { ...entry, stored: staged.get(entry.uploadId) } : entry);
                write({ ...draft, entries: attachments });
            });
        },
        async saveAttempt(draftId, attempt, expected) {
            const id = key(draftId);
            const compare = compareWith(expected);
            let saved = null;
            if (attempt != null) {
                const { identity, text, id: messageId, replyMode } = attempt;
                if (typeof identity !== 'string' || typeof text !== 'string' || typeof messageId !== 'string'
                    || !['text', 'audio'].includes(replyMode)) throw new TypeError('Tentativa do rascunho inválida.');
                saved = { identity, text, id: messageId, replyMode };
            }
            return update(id, (draft, write) => {
                if (!matches(draft, compare)) return null;
                const current = saved && draft.attempt?.identity === saved.identity ? draft.attempt : saved;
                if (current !== draft.attempt) write({ ...draft, attempt: current });
                return current;
            });
        },
        async clear(draftId, expected) {
            const id = key(draftId);
            const compare = expected == null ? null : compareWith(expected);
            return update(id, (draft, write) => {
                if (compare && !matches(draft, compare)) return false;
                // O estado vazio impede que uma aba antiga recrie o rascunho ao migrar.
                write(emptyDraft());
                return true;
            });
        },
        async move(fromId, toId, text, entries) {
            const from = key(fromId);
            const to = key(toId);
            if (typeof text !== 'string') throw new TypeError('Texto do rascunho inválido.');
            const saved = snapshot(entries);
            const compare = { text, uploadIds: saved.map(({ uploadId }) => uploadId) };
            await transact('readwrite', (store, read) => {
                read(to, (target) => {
                    const attempt = target && matches(target, compare) ? target.attempt : null;
                    store.put({ text, entries: saved, attempt }, to);
                    if (fromId !== toId) read(from, (source) => {
                        if (source && matches(source, compare)) store.put(emptyDraft(), from);
                    });
                });
            });
        },
    };
}
