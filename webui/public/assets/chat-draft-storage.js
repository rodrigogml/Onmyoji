const databaseName = 'onmyoji.chat.attachment-drafts';
export const draftStore = 'drafts';
export const shareStore = 'shares';
let connection;
let pending = Promise.resolve();

function openDatabase() {
    if (connection) return connection;
    const opening = new Promise((resolve, reject) => {
        const request = indexedDB.open(databaseName, 2);
        let blocked = false;
        request.onupgradeneeded = ({ oldVersion }) => {
            const database = request.result;
            if (oldVersion === 0) database.createObjectStore(draftStore);
            database.createObjectStore(shareStore).createIndex('expiresAt', 'expiresAt');
        };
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

export function transact(mode, action, stores = [draftStore]) {
    const operation = pending.then(async () => {
        const database = await openDatabase();
        return new Promise((resolve, reject) => {
            const options = mode === 'readwrite' ? { durability: 'strict' } : undefined;
            const transaction = database.transaction(stores, mode, options);
            const store = transaction.objectStore(stores[0]);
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
            const read = (id, next, source = store) => {
                const request = source.get(id);
                request.onsuccess = () => step(() => next(request.result));
            };
            step(() => action(store, read, (value) => { result = value; }, transaction));
        });
    });
    pending = operation.catch(() => {});
    return operation;
}
