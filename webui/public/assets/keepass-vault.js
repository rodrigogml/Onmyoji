import { showPortalNotification as notify } from './portal-notifications.js';

const fields = { username: 'hasUsername', password: 'hasPassword', totp: 'hasTotp' };
const copyMessages = {
    path: 'Caminho copiado.', username: 'Usuário copiado.', password: 'Senha copiada.', totp: 'Código TOTP copiado.',
};

function element(tag, className = '', text = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = text;
    return node;
}

function button(action, label, value, className = 'primary-button secondary-button') {
    const node = element('button', className, label);
    node.type = 'button';
    node.dataset.vaultAction = action;
    if (value !== undefined) node.dataset.vaultId = value;
    return node;
}

function pathOf(item) {
    return item?.path || item?.displayPath || '';
}

function entriesPage(data) {
    const isItem = (item) => item && typeof item.id === 'string' && typeof item.name === 'string';
    if (!isItem(data?.group) || ![data.breadcrumbs, data.groups, data.entries].every(
        (items) => Array.isArray(items) && items.every(isItem))
        || (data.nextOffset !== null && (!Number.isSafeInteger(data.nextOffset) || data.nextOffset <= 0))) {
        throw new Error('invalid-keepass-page');
    }
    return data;
}

function appendPage(items, added) {
    const byId = new Map(items.map((item) => [item.id, item]));
    for (const item of added) byId.set(item.id, item);
    return [...byId.values()];
}

function createVaultView(panel) {
    const portal = panel.closest('#portal-view');
    const csrf = portal.dataset.keepassCsrf;
    const grant = portal.dataset.keepassGrant;
    const profile = panel.dataset.keepassVault;
    const url = panel.dataset.keepassVaultUrl;
    const get = (part) => panel.querySelector('[data-vault-' + part + ']');
    const control = (action) => panel.querySelector('[data-vault-action="' + action + '"]');
    const folderChildren = new Map();
    const expanded = new Set();
    let rootGroup;
    let page;
    let browsing;
    let groupToRetry;
    let selected;
    let credentials = new AbortController();
    let codeTimer;

    const visible = () => panel.isConnected && !panel.hidden && !portal.hidden && !document.hidden
        && portal.dataset.keepassGrant === grant;
    const notice = (message) => { get('status').textContent = message; };
    function error(message = '') {
        get('error').textContent = message;
        get('error').hidden = !message;
    }

    function eraseCode(expired = false) {
        clearTimeout(codeTimer);
        get('totp').hidden = true;
        get('totp').textContent = '';
        get('totp-time').textContent = expired ? 'Código expirado.' : '';
    }

    function clearEntry() {
        credentials.abort();
        credentials = new AbortController();
        eraseCode();
        get('username').textContent = '';
        get('detail').hidden = true;
        get('entry-title').textContent = '';
        selected = null;
        for (const item of get('entries').querySelectorAll('[aria-pressed="true"]')) item.setAttribute('aria-pressed', 'false');
        for (const trigger of get('detail').querySelectorAll('button')) {
            trigger.removeAttribute('aria-busy');
            trigger.removeAttribute('aria-disabled');
        }
    }

    function suspend() {
        browsing?.abort();
        browsing = null;
        get('contents').removeAttribute('aria-busy');
        clearEntry();
        notice('');
        notify(null, { key: 'keepass-vault-copy' });
    }

    function post(action, params, options) {
        return fetch(url, {
            ...options,
            method: 'POST', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
            headers: { Accept: 'application/json' },
            body: new URLSearchParams({ action, csrf, revision: '', grant, profile, ...params }),
        });
    }

    async function revokeAndReload() {
        suspend();
        panel.hidden = true;
        try {
            await post('keepass-screen:lock', {}, { signal: AbortSignal.timeout(5000), keepalive: true });
        } catch {
            // O mesmo grant é enviado pelo pagehide quando a página é recarregada.
        }
        if (panel.isConnected && !portal.hidden) location.reload();
    }

    async function request(action, params, signal) {
        if (!visible() || signal.aborted) throw new DOMException('', 'AbortError');
        const started = performance.now();
        const response = await post('keepass-vault:' + action, params, { signal });
        if (!visible() || signal.aborted) throw new DOMException('', 'AbortError');
        if (response.status === 403) {
            await revokeAndReload();
            throw new DOMException('', 'AbortError');
        }
        if (!response.ok) throw new Error('keepass-request-failed');
        const result = await response.json();
        if (!visible() || signal.aborted) throw new DOMException('', 'AbortError');
        if (result.ok !== true || !result.data) throw new Error('invalid-keepass-response');
        return { data: result.data, serverTime: result.serverTime, elapsed: performance.now() - started };
    }

    function renderBranch(groups, depth = 0) {
        const list = element('ul', depth && depth < 7 ? 'keepass-vault-tree keepass-vault-tree-indent' : 'keepass-vault-tree');
        list.setAttribute('role', 'list');
        for (const group of groups) {
            const item = element('li');
            const children = folderChildren.get(group.id);
            const open = expanded.has(group.id);
            const opener = button('tree', group.name, group.id, 'keepass-vault-link keepass-vault-tree-button');
            if (!children || children.length) opener.setAttribute('aria-expanded', String(open));
            if (group.id === page.group.id) opener.setAttribute('aria-current', 'location');
            item.append(opener);
            if (open && children?.length) item.append(renderBranch(children, depth + 1));
            list.append(item);
        }
        return list;
    }

    function renderBreadcrumb() {
        const crumbs = element('ol', 'keepass-vault-crumbs');
        for (const ancestor of page.breadcrumbs) {
            const item = element('li');
            item.append(button('group', ancestor.name, ancestor.id, 'keepass-vault-link'));
            crumbs.append(item);
        }
        const current = element('li', '', page.group.name);
        current.setAttribute('aria-current', 'location');
        crumbs.append(current);
        get('breadcrumb').replaceChildren(crumbs);
        get('breadcrumb').hidden = false;
    }

    function renderEntries() {
        if (!page.entries.length) {
            const label = page.nextOffset === null ? 'Nenhuma entrada nesta pasta.' : 'Nenhuma entrada nesta página.';
            get('entries').replaceChildren(element('p', 'keepass-vault-empty', label));
            return;
        }
        const table = element('table', 'catalog-table keepass-vault-table');
        table.setAttribute('aria-labelledby', 'keepass-vault-entries-title');
        const header = table.createTHead().insertRow();
        for (const label of ['Entrada', 'Ações']) {
            const column = element('th', '', label);
            column.scope = 'col';
            header.append(column);
        }
        const body = table.createTBody();
        for (const entry of page.entries) {
            const row = body.insertRow();
            const name = element('th');
            name.scope = 'row';
            const opener = button('entry', entry.name, entry.id, 'keepass-vault-link');
            opener.setAttribute('aria-pressed', String(selected?.id === entry.id));
            name.append(opener);
            row.append(name);
            const copy = button('copy-path', 'Copiar caminho', entry.id);
            copy.setAttribute('aria-label', 'Copiar caminho de ' + entry.name);
            row.insertCell().append(copy);
        }
        get('entries').replaceChildren(table);
    }

    function showPage(data, append) {
        const next = entriesPage(data);
        if (append && page?.group.id === next.group.id) {
            page = { ...next, groups: appendPage(page.groups, next.groups), entries: appendPage(page.entries, next.entries) };
        } else {
            page = next;
        }
        rootGroup = page.breadcrumbs[0] ?? page.group;
        for (const [index, ancestor] of page.breadcrumbs.entries()) {
            const child = page.breadcrumbs[index + 1] ?? page.group;
            const known = folderChildren.get(ancestor.id) ?? [];
            if (!known.some((group) => group.id === child.id)) folderChildren.set(ancestor.id, [...known, child]);
            expanded.add(ancestor.id);
        }
        folderChildren.set(page.group.id, page.groups);
        expanded.add(page.group.id);
        get('tree').replaceChildren(renderBranch([rootGroup]));
        renderBreadcrumb();
        renderEntries();
        get('contents').hidden = false;
        control('more').hidden = page.nextOffset === null;
        control('copy-group').hidden = !pathOf(page.group);
    }

    async function browse(groupId = '', offset = 0, restoreFocus = false) {
        if (!visible()) return;
        browsing?.abort();
        if (offset === 0) clearEntry();
        const controller = new AbortController();
        browsing = controller;
        get('contents').setAttribute('aria-busy', 'true');
        control('retry').hidden = true;
        error();
        notice('Carregando conteúdo do cofre…');
        try {
            const { data } = await request('browse', { group_id: groupId, offset }, controller.signal);
            if (groupId && data.group?.id !== groupId) throw new Error('invalid-keepass-group');
            const moreHadFocus = offset !== 0 && document.activeElement === control('more');
            showPage(data, offset !== 0);
            if (restoreFocus) focusGroup(data.group.id);
            if (moreHadFocus) {
                const item = data.groups[0] ?? data.entries[0];
                if (item) panel.querySelector('[data-vault-id="' + CSS.escape(item.id) + '"]')?.focus();
                else focusGroup(data.group.id);
            }
        } catch (failure) {
            if (failure.name === 'AbortError') return;
            groupToRetry = { groupId, offset };
            error('Não foi possível carregar esta pasta.');
            control('retry').hidden = false;
        } finally {
            if (browsing === controller) {
                browsing = null;
                get('contents').removeAttribute('aria-busy');
                notice('');
            }
        }
    }

    function focusGroup(id) {
        get('tree').querySelector('[data-vault-id="' + CSS.escape(id) + '"]')?.focus({ preventScroll: true });
    }

    function openGroup(id, toggle) {
        if (toggle && page?.group.id === id) {
            if (expanded.has(id)) expanded.delete(id);
            else expanded.add(id);
            get('tree').replaceChildren(renderBranch([rootGroup]));
            focusGroup(id);
        } else {
            void browse(id, 0, true);
        }
    }

    async function reveal(entry, field, signal) {
        const result = await request('reveal', { entry_id: entry.id, field }, signal);
        if (!visible() || signal.aborted || selected !== entry) throw new DOMException('', 'AbortError');
        const value = result.data.value;
        if (typeof value !== 'string' || !value) throw new Error('empty-keepass-field');
        if (field !== 'totp') return { value };
        const expiresAt = result.data.expiresAt;
        if (!Number.isSafeInteger(expiresAt) || !Number.isSafeInteger(result.serverTime)) throw new Error('invalid-totp-expiry');
        const duration = (expiresAt - result.serverTime) * 1000 - result.elapsed - 999;
        if (duration <= 0) throw new Error('expired-totp');
        return { value, deadline: performance.now() + duration, wallDeadline: Date.now() + duration };
    }

    async function selectEntry(entry) {
        clearEntry();
        selected = entry;
        const signal = credentials.signal;
        get('entries').querySelector('[data-vault-id="' + CSS.escape(entry.id) + '"]')?.setAttribute('aria-pressed', 'true');
        get('entry-title').textContent = entry.name;
        for (const [field, flag] of Object.entries(fields)) {
            panel.querySelector('[data-vault-field="' + field + '"]').hidden = entry[flag] !== true;
        }
        get('no-fields').hidden = Object.values(fields).some((flag) => entry[flag] === true);
        get('detail').hidden = false;
        get('entry-title').focus();
        if (!entry.hasUsername) return;
        get('username').textContent = 'Consultando…';
        try {
            const { value } = await reveal(entry, 'username', signal);
            get('username').textContent = value;
        } catch (failure) {
            if (failure.name !== 'AbortError') get('username').textContent = 'Usuário indisponível.';
        }
    }

    function showCode({ value, deadline, wallDeadline }) {
        eraseCode();
        get('totp').textContent = value;
        get('totp').hidden = false;
        const update = () => {
            const remaining = Math.min(deadline - performance.now(), wallDeadline - Date.now());
            if (remaining <= 0 || !visible()) {
                eraseCode(remaining <= 0 && visible());
                return;
            }
            get('totp-time').textContent = 'Válido por ' + Math.ceil(remaining / 1000) + ' s';
            codeTimer = setTimeout(update, Math.min(1000, remaining));
        };
        update();
    }

    async function writeClip(readValue) {
        if (!navigator.clipboard?.writeText) throw new Error('clipboard-unavailable');
        if (typeof ClipboardItem !== 'function' || typeof navigator.clipboard.write !== 'function') {
            await navigator.clipboard.writeText(await readValue());
            return;
        }
        // O item adiado conserva a ativação do clique em navegadores que a exigem ao escrever.
        const value = readValue().then((text) => new Blob([text], { type: 'text/plain' }));
        void value.catch(() => {});
        await navigator.clipboard.write([new ClipboardItem({ 'text/plain': value })]);
    }

    async function copy(trigger, type, readValue, signal) {
        if (trigger.hasAttribute('aria-busy')) return;
        trigger.setAttribute('aria-busy', 'true');
        trigger.setAttribute('aria-disabled', 'true');
        try {
            await writeClip(async () => {
                const value = await readValue();
                if (!visible() || signal?.aborted) throw new DOMException('', 'AbortError');
                return value;
            });
            if (visible() && !signal?.aborted) notify({ kind: 'success', text: copyMessages[type] },
                { key: 'keepass-vault-copy', toFocus: trigger });
        } catch (failure) {
            if (visible() && !signal?.aborted && failure.name !== 'AbortError') notify({
                kind: 'error', text: 'Não foi possível copiar. Verifique o acesso à área de transferência.',
            }, { key: 'keepass-vault-copy', toFocus: trigger });
        } finally {
            if (!signal?.aborted) {
                trigger.removeAttribute('aria-busy');
                trigger.removeAttribute('aria-disabled');
            }
        }
    }

    async function displayTotp(trigger) {
        if (trigger.hasAttribute('aria-busy')) return;
        const signal = credentials.signal;
        trigger.setAttribute('aria-busy', 'true');
        trigger.setAttribute('aria-disabled', 'true');
        try {
            showCode(await reveal(selected, 'totp', signal));
        } catch (failure) {
            if (failure.name !== 'AbortError') {
                eraseCode();
                get('totp-time').textContent = 'Não foi possível obter um código válido. Tente novamente.';
            }
        } finally {
            if (!signal.aborted) {
                trigger.removeAttribute('aria-busy');
                trigger.removeAttribute('aria-disabled');
            }
        }
    }

    function closeEntry() {
        const id = selected?.id;
        clearEntry();
        if (id) get('entries').querySelector('[data-vault-id="' + CSS.escape(id) + '"]')?.focus({ preventScroll: true });
    }

    panel.addEventListener('click', (event) => {
        const trigger = event.target.closest('button[data-vault-action]');
        if (!trigger || !visible()) return;
        const { vaultAction: action, vaultId: id } = trigger.dataset;
        if (browsing && !['tree', 'group', 'close-entry'].includes(action)) return;
        switch (action) {
            case 'tree': case 'group':
                openGroup(id, action === 'tree');
                break;
            case 'entry': {
                const entry = page?.entries.find((item) => item.id === id);
                if (entry) void selectEntry(entry);
                break;
            }
            case 'more':
                if (page?.nextOffset && !browsing) void browse(page.group.id, page.nextOffset);
                break;
            case 'retry':
                if (groupToRetry) void browse(groupToRetry.groupId, groupToRetry.offset);
                break;
            case 'copy-group': case 'copy-path': {
                const item = action === 'copy-group' ? page?.group : page?.entries.find((entry) => entry.id === id);
                const path = pathOf(item);
                if (path) void copy(trigger, 'path', () => Promise.resolve(path));
                break;
            }
            case 'copy-username': case 'copy-password': case 'copy-totp': {
                const field = action.slice('copy-'.length);
                const entry = selected;
                if (entry?.[fields[field]]) {
                    const signal = credentials.signal;
                    void copy(trigger, field, async () => (await reveal(entry, field, signal)).value, signal);
                }
                break;
            }
            case 'show-totp':
                if (selected?.hasTotp) void displayTotp(trigger);
                break;
            case 'close-entry':
                closeEntry();
                break;
        }
    });
    panel.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && selected) closeEntry();
    });

    const initial = panel.dataset.keepassVaultInitial;
    delete panel.dataset.keepassVaultInitial;
    if (initial) {
        try {
            showPage(JSON.parse(initial), false);
            notice('');
        } catch {
            page = null;
        }
    }

    let suspended = false;
    function synchronize() {
        if (!visible()) {
            if (!suspended) suspend();
            suspended = true;
        } else if (suspended || (!page && !browsing)) {
            suspended = false;
            if (!page && !browsing && control('retry').hidden) void browse();
        }
    }
    synchronize();
    return { panel, synchronize, suspend };
}

const main = document.getElementById('main-content');
if (main) {
    let viewer;
    const synchronize = () => {
        const panel = main.querySelector('#keepass-vault[data-keepass-vault]');
        if (viewer?.panel !== panel) {
            viewer?.suspend();
            viewer = panel ? createVaultView(panel) : null;
        }
        viewer?.synchronize();
    };
    new MutationObserver(synchronize).observe(main, {
        subtree: true, childList: true, attributes: true, attributeFilter: ['hidden'],
    });
    document.addEventListener('visibilitychange', synchronize);
    window.addEventListener('pagehide', () => viewer?.suspend());
    synchronize();
}
