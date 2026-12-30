import { draftStore, shareStore, transact } from './chat-draft-storage.js';
import { messageTextLimit } from './chat-shared-content.js';

const tabKey = 'onmyoji.chat.attachment-drafts.tab';

function legacyTabIdentifier() {
    try {
        const id = sessionStorage.getItem(tabKey);
        return /^[a-f0-9]{32}$/.test(id ?? '') ? id : null;
    } catch {
        return null;
    }
}

function snapshot(entries) {
    return entries.map(({ file, voiceNote, pastedText, uploadId, stored }) => ({
        blob: file.slice(0, file.size, file.type),
        name: file.name,
        type: file.type,
        lastModified: file.lastModified,
        voiceNote,
        pastedText,
        uploadId,
        stored: stored == null ? null : structuredClone(stored),
    }));
}

function emptyDraft() {
    return { text: '', entries: [], attempt: null };
}

function restoreFiles(entries) {
    return entries.map(({ blob, name, type, lastModified, voiceNote, pastedText, uploadId, stored }) => ({
        file: new File([blob], name, { type, lastModified }), voiceNote, pastedText, uploadId, stored,
    }));
}

function matches(draft, expected) {
    return draft.text === expected.text && sameUploads(draft.entries, expected.uploadIds)
        && JSON.stringify(draft.specialist ?? null) === JSON.stringify(expected.specialist ?? null);
}

function sameUploads(entries, uploadIds) {
    return entries.length === uploadIds.length && entries.every(({ uploadId }, index) => uploadId === uploadIds[index]);
}

function compareWith(expected) {
    if (typeof expected?.text !== 'string' || !Array.isArray(expected.uploadIds)) {
        throw new TypeError('Revisão do rascunho inválida.');
    }
    return { text: expected.text, uploadIds: [...expected.uploadIds], specialist:expected.specialist };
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
            return { ...draft, entries: restoreFiles(draft.entries) };
        },
        async addShare(draftId, token, newId, limits, fileSize) {
            const id = key(draftId);
            const result = await transact('readwrite', (store, read, complete, transaction) => {
                const shares = transaction.objectStore(shareStore);
                read(token, (share) => {
                    if (!share || share.expiresAt <= Date.now()) {
                        if (share) shares.delete(token);
                        complete({ unavailable: true });
                        return;
                    }
                    read(id, (saved) => {
                        const draft = saved ?? emptyDraft();
                        const text = [draft.text, share.text].filter(Boolean).join('\n\n');
                        const tooLarge = share.files.find((file) => file.size > limits.max_file_bytes);
                        const total = draft.entries.reduce((sum, entry) => sum + entry.blob.size, 0)
                            + share.files.reduce((sum, file) => sum + file.size, 0);
                        let warning;
                        if ([...text].length > messageTextLimit) warning = 'O texto compartilhado excederia o limite da mensagem.';
                        else if (tooLarge) warning = `“${tooLarge.name}” excede o limite de ${fileSize(limits.max_file_bytes)} por arquivo.`;
                        else if (share.files.length && draft.entries.length + share.files.length > limits.max_files) {
                            warning = `O rascunho pode ter até ${limits.max_files} anexos.`;
                        } else if (share.files.length && total > limits.max_batch_bytes) {
                            warning = `Os anexos do rascunho podem somar até ${fileSize(limits.max_batch_bytes)}.`;
                        }
                        if (warning) {
                            complete({ warning });
                            return;
                        }
                        const incoming = snapshot(share.files.map((file) => ({ file, voiceNote: false, uploadId: newId() })));
                        const merged = { ...draft, text, entries: [...draft.entries, ...incoming], attempt: null };
                        store.put(merged, id);
                        shares.delete(token);
                        complete({ draft: merged });
                    });
                }, shares);
            }, [draftStore, shareStore]);
            if (result.draft) result.draft.entries = restoreFiles(result.draft.entries);
            return result;
        },
        async saveText(draftId, text, specialist = null) {
            const id = key(draftId);
            if (typeof text !== 'string') throw new TypeError('Texto do rascunho inválido.');
            await update(id, (draft, write) => {
                const attempt = draft.text.trim() === text.trim()
                    && JSON.stringify(draft.specialist?.target ?? null) === JSON.stringify(specialist?.target ?? null) ? draft.attempt : null;
                write({ ...draft, text, attempt, specialist });
            });
        },
        async save(draftId, entries, previousIds) {
            const id = key(draftId);
            const saved = snapshot(entries);
            const uploadIds = saved.map(({ uploadId }) => uploadId);
            await update(id, (draft, write) => {
                const retained = draft.entries.filter(({ uploadId }) => !previousIds.includes(uploadId));
                const local = saved.filter(({ uploadId }) => !previousIds.includes(uploadId)
                    || draft.entries.some((entry) => entry.uploadId === uploadId));
                const merged = [...local, ...retained.filter(({ uploadId }) => !uploadIds.includes(uploadId))];
                const attempt = sameUploads(draft.entries, merged.map(({ uploadId }) => uploadId)) ? draft.attempt : null;
                write({ ...draft, entries: merged, attempt });
            });
        },
        async replaceWithText(draftId, uploadId, text, expected, specialist = expected.specialist) {
            const id = key(draftId);
            const compare = compareWith(expected);
            return update(id, (draft, write) => {
                if (!matches(draft, compare)) return false;
                const entries = draft.entries.filter((entry) => entry.uploadId !== uploadId);
                write({ ...draft, text, entries, specialist, attempt: null });
                return true;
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
                    || !['text', 'audio', 'radio'].includes(replyMode)) throw new TypeError('Tentativa do rascunho inválida.');
                saved = { identity, text, id: messageId, replyMode };
            }
            return update(id, (draft, write) => {
                if (!matches(draft, compare)) return null;
                const current = saved && draft.attempt?.identity === saved.identity ? draft.attempt : saved;
                if (current !== draft.attempt) write({ ...draft, attempt: current });
                return current;
            });
        },
        async clear(draftId, expected, specialist = null) {
            const id = key(draftId);
            const compare = expected == null ? null : compareWith(expected);
            return update(id, (draft, write) => {
                if (compare && !matches(draft, compare)) return false;
                // O estado vazio impede que uma aba antiga recrie o rascunho ao migrar.
                write({...emptyDraft(), specialist});
                return true;
            });
        },
        async move(fromId, toId, text, entries, specialist = null) {
            const from = key(fromId);
            const to = key(toId);
            if (typeof text !== 'string') throw new TypeError('Texto do rascunho inválido.');
            const saved = snapshot(entries);
            const compare = { text, uploadIds: saved.map(({ uploadId }) => uploadId), specialist };
            await transact('readwrite', (store, read) => {
                read(to, (target) => {
                    const attempt = target && matches(target, compare) ? target.attempt : null;
                    store.put({ text, entries: saved, attempt, specialist }, to);
                    if (fromId !== toId) read(from, (source) => {
                        if (source && matches(source, compare)) store.put(emptyDraft(), from);
                    });
                });
            });
        },
    };
}
