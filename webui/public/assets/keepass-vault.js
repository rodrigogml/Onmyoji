import { showPortalNotification as notify } from './portal-notifications.js';

const copyMessages = {
    path: 'Caminho copiado.', username: 'Usuário copiado.', password: 'Senha copiada.',
    totp: 'Código TOTP copiado.', value: 'Campo copiado.',
};
const fields = {
    username: { flag: 'hasUsername', label: 'usuário', icon: 'user' },
    password: { flag: 'hasPassword', label: 'senha', icon: 'key' },
    totp: { flag: 'hasTotp', label: 'código TOTP', icon: 'clock' },
};
const mask = '••••••••';
const dateFormat = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'medium' });

function element(tag, className = '', text = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = text;
    return node;
}

function button(action, label, id, className = 'keepass-vault-link') {
    const node = element('button', className, label);
    node.type = 'button';
    node.dataset.vaultAction = action;
    if (id !== undefined) node.dataset.vaultId = id;
    return node;
}

function pathOf(item) {
    return item?.path || item?.displayPath || '';
}

function listing(data, groups = false) {
    const item = (value) => value && typeof value.id === 'string' && typeof value.name === 'string';
    const items = (values) => Array.isArray(values) && values.every(item);
    if (!items(data?.entries) || (groups && (!item(data.group) || !items(data.breadcrumbs) || !items(data.groups)))
        || (data.nextOffset !== null && (!Number.isSafeInteger(data.nextOffset) || data.nextOffset <= 0))) {
        throw new Error('invalid-keepass-listing');
    }
    return data;
}

function appendPage(items, added) {
    const byId = new Map(items.map((item) => [item.id, item]));
    for (const item of added) byId.set(item.id, item);
    return [...byId.values()];
}

function formatDate(value) {
    if (!value) return '';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : dateFormat.format(date);
}

async function writeClipboard(readValue) {
    if (!navigator.clipboard?.writeText) throw new Error('clipboard-unavailable');
    if (typeof ClipboardItem !== 'function' || typeof navigator.clipboard.write !== 'function') {
        await navigator.clipboard.writeText(await readValue());
        return;
    }
    // O item adiado mantém a ativação do clique enquanto a leitura autorizada termina.
    const value = readValue().then((text) => new Blob([text], { type: 'text/plain' }));
    void value.catch(() => {});
    await navigator.clipboard.write([new ClipboardItem({ 'text/plain': value })]);
}

function createVaultView(panel) {
    const portal = panel.closest('#portal-view');
    const csrf = portal.dataset.keepassCsrf;
    const grant = portal.dataset.keepassGrant;
    const profile = panel.dataset.keepassVault;
    const url = panel.dataset.keepassVaultUrl;
    const get = (part) => panel.querySelector('[data-vault-' + part + ']');
    const control = (action) => panel.querySelector('[data-vault-action="' + action + '"]');
    const detail = get('detail');
    const results = get('entries');
    const detailBody = get('detail-body');
    const query = get('search').elements.namedItem('query');
    const expanded = new Set();
    const folderChildren = new Map();
    const literalValues = new WeakMap();
    const protectedValues = new WeakMap();
    let rootGroup;
    let page;
    let search;
    let loading;
    let retry;
    let selection;
    let listSecrets = new AbortController();
    let detailSecrets = new AbortController();
    let codeTimer;

    const visible = () => panel.isConnected && !panel.hidden && !portal.hidden && !document.hidden
        && portal.dataset.keepassGrant === grant;
    const rows = () => search?.entries ?? page?.entries ?? [];
    const tokenIsCurrent = (signal) => visible() && !signal.aborted;
    const notice = (text) => { get('status').textContent = text; };
    const detailNotice = (text) => { get('detail-status').textContent = text; };

    function showError(target, text = '') {
        const message = get(target);
        message.textContent = text;
        message.hidden = !text;
    }

    function setIcon(node, icon) {
        const template = panel.querySelector('template[data-vault-icon="' + icon + '"]');
        node.replaceChildren(template ? template.content.cloneNode(true) : document.createTextNode(node.getAttribute('aria-label')));
    }

    function labelIcon(node, title, icon) {
        node.title = title;
        node.setAttribute('aria-label', title);
        setIcon(node, icon);
    }

    function iconButton(action, title, icon, id) {
        const trigger = button(action, '', id, 'keepass-vault-icon');
        labelIcon(trigger, title, icon);
        return trigger;
    }

    function literalCopy(title, value, action = 'copy-value', id) {
        const trigger = iconButton(action, title, 'copy', id);
        literalValues.set(trigger, value);
        return trigger;
    }

    function clearDetail(restoreFocus = false) {
        const opener = selection?.opener;
        selection = null;
        detailSecrets.abort();
        detailSecrets = new AbortController();
        clearTimeout(codeTimer);
        detailBody.replaceChildren();
        detailBody.removeAttribute('aria-busy');
        get('entry-title').textContent = '';
        detailNotice('');
        showError('detail-error');
        if (detail.open) detail.close();
        if (restoreFocus && opener?.isConnected && visible()) opener.focus({ preventScroll: true });
    }

    function stopListing() {
        loading?.abort();
        loading = null;
        listSecrets.abort();
        listSecrets = new AbortController();
        results.removeAttribute('aria-busy');
        notice('');
        for (const trigger of get('entries').querySelectorAll('[aria-busy]')) {
            trigger.removeAttribute('aria-busy');
            trigger.removeAttribute('aria-disabled');
        }
    }

    function suspend() {
        stopListing();
        clearDetail();
        notify(null, { key: 'keepass-vault-copy' });
    }

    function post(action, args, options) {
        return fetch(url, {
            ...options, method: 'POST', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
            headers: { Accept: 'application/json' },
            body: new URLSearchParams({ action, csrf, revision: '', grant, profile, ...args }),
        });
    }

    async function revokeAndReload() {
        suspend();
        panel.hidden = true;
        try {
            await post('keepass-screen:lock', {}, { signal: AbortSignal.timeout(5000), keepalive: true });
        } catch {
            // O pagehide envia o mesmo grant ao recarregar.
        }
        if (panel.isConnected && !portal.hidden) location.reload();
    }

    async function request(action, args, signal) {
        if (!tokenIsCurrent(signal)) throw new DOMException('', 'AbortError');
        const started = performance.now();
        const response = await post('keepass-vault:' + action, args, { signal });
        if (!tokenIsCurrent(signal)) throw new DOMException('', 'AbortError');
        if (response.status === 403) {
            await revokeAndReload();
            throw new DOMException('', 'AbortError');
        }
        if (!response.ok) throw new Error('keepass-request-failed');
        const result = await response.json();
        if (!tokenIsCurrent(signal)) throw new DOMException('', 'AbortError');
        if (result.ok !== true || !result.data) throw new Error('invalid-keepass-response');
        return { data: result.data, serverTimeMs: result.serverTimeMs, elapsed: performance.now() - started };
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
            item.append(button('group', ancestor.name, ancestor.id));
            crumbs.append(item);
        }
        const current = element('li');
        const name = element('span', '', page.group.name);
        name.setAttribute('aria-current', 'location');
        current.append(name);
        const path = pathOf(page.group);
        if (path) current.append(literalCopy('Copiar caminho da pasta', path, 'copy-group'));
        crumbs.append(current);
        get('breadcrumb').replaceChildren(crumbs);
        get('breadcrumb').hidden = false;
    }

    function renderEntries() {
        const entries = rows();
        const nextOffset = (search ?? page)?.nextOffset ?? null;
        const title = panel.querySelector('#keepass-vault-entries-title');
        title.textContent = search ? 'Resultados da busca' : 'Entradas';
        control('more').hidden = nextOffset === null;
        control('clear-search').hidden = !search && !query.value;
        if (!entries.length) {
            const label = search ? 'Nenhuma entrada encontrada.'
                : nextOffset === null ? 'Nenhuma entrada nesta pasta.' : 'Nenhuma entrada nesta página.';
            get('entries').replaceChildren(element('p', 'keepass-vault-empty', label));
            return;
        }
        const table = element('table', 'catalog-table keepass-vault-table');
        table.setAttribute('aria-labelledby', title.id);
        const header = table.createTHead().insertRow();
        for (const label of ['Entrada', 'Ações']) {
            const column = element('th', '', label);
            column.scope = 'col';
            header.append(column);
        }
        const body = table.createTBody();
        for (const entry of entries) {
            const row = body.insertRow();
            const name = element('th');
            name.scope = 'row';
            const path = pathOf(entry);
            name.append(element('div', '', entry.name));
            if (path) {
                const location = element('div', 'keepass-vault-value-inline keepass-vault-entry-path');
                location.append(element('span', '', path),
                    literalCopy('Copiar caminho de ' + entry.name, path, 'copy-path', entry.id));
                name.append(location);
            }
            row.append(name);
            const actions = element('div', 'keepass-vault-row-actions');
            for (const [field, definition] of Object.entries(fields)) {
                const copy = iconButton('row-copy-' + field, 'Copiar ' + definition.label + ' de ' + entry.name, definition.icon, entry.id);
                copy.disabled = !entry[definition.flag];
                actions.append(copy);
            }
            const inspect = iconButton('entry', 'Ver detalhes de ' + entry.name, 'eye', entry.id);
            inspect.setAttribute('aria-haspopup', 'dialog');
            actions.append(inspect);
            row.insertCell().append(actions);
        }
        get('entries').replaceChildren(table);
    }

    function showPage(data, append) {
        const next = listing(data, true);
        search = null;
        if (append && page?.group.id === next.group.id) {
            page = { ...next, groups: appendPage(page.groups, next.groups), entries: appendPage(page.entries, next.entries) };
        } else {
            query.value = '';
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
    }

    function showSearch(data, text, append) {
        const next = listing(data);
        search = { ...next, query: text, entries: append ? appendPage(search.entries, next.entries) : next.entries };
        renderEntries();
        get('contents').hidden = false;
    }

    function focusItem(action, id) {
        if (!id) return;
        panel.querySelector('[data-vault-action="' + action + '"][data-vault-id="' + CSS.escape(id) + '"]')
            ?.focus({ preventScroll: true });
    }

    async function load(action, args, focusGroup = false) {
        if (!visible()) return;
        stopListing();
        clearDetail();
        const offset = args.offset ?? 0;
        const moreHadFocus = offset !== 0 && document.activeElement === control('more');
        const controller = new AbortController();
        loading = controller;
        results.setAttribute('aria-busy', 'true');
        control('retry').hidden = true;
        showError('error');
        notice(action === 'search' ? 'Buscando entradas…' : 'Carregando conteúdo do cofre…');
        try {
            const { data } = await request(action, args, controller.signal);
            if (action === 'search') {
                showSearch(data, args.query, offset !== 0);
            } else {
                if (args.group_id && data.group?.id !== args.group_id) throw new Error('invalid-keepass-group');
                showPage(data, offset !== 0);
                if (focusGroup) focusItem('tree', data.group.id);
            }
            if (moreHadFocus) {
                if (data.groups?.length) focusItem('tree', data.groups[0].id);
                else if (data.entries.length) focusItem('entry', data.entries[0].id);
                else control('more').blur();
            }
        } catch (failure) {
            if (failure.name === 'AbortError') return;
            retry = { action, args };
            showError('error', action === 'search' ? 'Não foi possível carregar o resultado da busca.' : 'Não foi possível carregar esta pasta.');
            control('retry').hidden = false;
        } finally {
            if (loading === controller) {
                loading = null;
                results.removeAttribute('aria-busy');
                notice('');
            }
        }
    }

    const browse = (id = '', offset = 0, focus = false) => load('browse', { group_id: id, offset }, focus);
    const find = (text, offset = 0) => load('search', { query: text, offset });

    function openGroup(id, toggle) {
        if (toggle && !search && page?.group.id === id && !loading) {
            if (expanded.has(id)) expanded.delete(id);
            else expanded.add(id);
            get('tree').replaceChildren(renderBranch([rootGroup]));
            focusItem('tree', id);
        } else {
            void browse(id, 0, true);
        }
    }

    async function reveal(entry, field, signal, key) {
        const args = { entry_id: entry.id, field };
        if (key !== undefined) args.key = key;
        for (let attempt = 0; attempt < 2; attempt++) {
            const result = await request('reveal', args, signal);
            const { value, expiresAt } = result.data;
            if (typeof value !== 'string' || !value) throw new Error('empty-keepass-field');
            if (field !== 'totp') return { value };
            if (!Number.isSafeInteger(expiresAt) || !Number.isSafeInteger(result.serverTimeMs)) throw new Error('invalid-totp-expiry');
            const remaining = expiresAt * 1000 - result.serverTimeMs;
            const duration = remaining - result.elapsed;
            if (duration > 0) return { value, deadline: performance.now() + duration, wallDeadline: Date.now() + duration };
            if (attempt === 0 && remaining > 0) {
                // Aguarda a virada quando o código recebido perdeu a validade durante a operação.
                await new Promise((resolve) => setTimeout(resolve, Math.min(remaining + 50, 1500)));
            }
        }
        throw new Error('expired-totp');
    }

    function detailRow(table, label, field) {
        const row = table.insertRow();
        if (field) row.dataset.vaultField = field;
        const name = element('th', '', label);
        name.scope = 'row';
        row.append(name);
        const value = element('div', 'keepass-vault-value-inline');
        row.insertCell().append(value);
        return value;
    }

    function textRow(table, label, value, field) {
        if (typeof value !== 'string' || value === '') return;
        const line = detailRow(table, label, field);
        const text = element('span', 'keepass-vault-detail-value', value);
        if (field) text.setAttribute('data-vault-' + field, '');
        line.append(text, literalCopy('Copiar ' + label.toLocaleLowerCase('pt-BR'), value,
            field === 'username' ? 'copy-username' : 'copy-value'));
    }

    function protectedRow(table, label, field, key) {
        const line = detailRow(table, label, field);
        const text = element(field === 'totp' ? 'code' : 'span', 'keepass-vault-detail-value', mask);
        if (field !== 'custom') text.setAttribute('data-vault-' + field, '');
        const timer = field === 'totp' ? element('span', '', '') : null;
        if (timer) timer.setAttribute('data-vault-totp-time', '');
        const title = label.toLocaleLowerCase('pt-BR');
        const toggle = iconButton('toggle-' + field, 'Mostrar ' + title, 'eye');
        toggle.setAttribute('aria-pressed', 'false');
        const copy = iconButton('copy-' + field, 'Copiar ' + title, 'copy');
        const data = { field, key, text, timer, toggle, title };
        protectedValues.set(toggle, data);
        protectedValues.set(copy, data);
        line.append(text, copy, toggle);
        if (timer) line.after(timer);
    }

    function renderDetail(entry, data) {
        const table = element('table', 'data-table keepass-vault-detail-table');
        table.setAttribute('aria-labelledby', get('entry-title').id);
        const header = table.createTHead().insertRow();
        for (const label of ['Campo', 'Valor']) {
            const column = element('th', '', label);
            column.scope = 'col';
            header.append(column);
        }
        const body = table.createTBody();
        textRow(body, 'Nome', data.name || entry.name);
        textRow(body, 'Caminho', pathOf(data) || pathOf(entry));
        textRow(body, 'Usuário', data.username, 'username');
        if (data.hasPassword) protectedRow(body, 'Senha', 'password');
        if (data.hasTotp) protectedRow(body, 'Código TOTP', 'totp');
        textRow(body, 'URL', data.url);
        textRow(body, 'Notas', data.notes);
        if (Array.isArray(data.tags)) textRow(body, 'Tags', data.tags.join(', '));
        textRow(body, 'Criado em', formatDate(data.createdAt));
        textRow(body, 'Modificado em', formatDate(data.modifiedAt));
        textRow(body, 'Acessado em', formatDate(data.accessedAt));
        textRow(body, 'Expira em', formatDate(data.expiresAt));
        textRow(body, 'UUID', data.uuid);
        if (data.autoType && typeof data.autoType.enabled === 'boolean') {
            textRow(body, 'Preenchimento automático', data.autoType.enabled ? 'Ativado' : 'Desativado');
            textRow(body, 'Sequência de preenchimento', data.autoType.sequence);
        }
        if (Array.isArray(data.customFields)) {
            for (const custom of data.customFields) {
                if (typeof custom.name !== 'string' || !custom.name) continue;
                if (custom.protected) protectedRow(body, custom.name, 'custom', custom.name);
                else textRow(body, custom.name, custom.value);
            }
        }
        if (Array.isArray(data.attachments)) textRow(body, 'Anexos', data.attachments.map((item) => item.name).join('\n'));
        detailBody.replaceChildren(table);
    }

    async function openDetail(entry, opener) {
        clearDetail();
        selection = { entry, opener };
        const signal = detailSecrets.signal;
        get('entry-title').textContent = entry.name;
        detailBody.setAttribute('aria-busy', 'true');
        detailNotice('Carregando detalhes da entrada…');
        detail.showModal();
        get('entry-title').focus();
        try {
            const { data } = await request('details', { entry_id: entry.id }, signal);
            if (tokenIsCurrent(signal)) renderDetail(entry, data);
        } catch (failure) {
            if (failure.name !== 'AbortError' && tokenIsCurrent(signal)) {
                showError('detail-error', 'Não foi possível carregar os detalhes desta entrada.');
            }
        } finally {
            if (tokenIsCurrent(signal)) {
                detailBody.removeAttribute('aria-busy');
                detailNotice('');
            }
        }
    }

    function hideValue(field, expired = false) {
        field.text.textContent = mask;
        field.toggle.setAttribute('aria-pressed', 'false');
        labelIcon(field.toggle, 'Mostrar ' + field.title, 'eye');
        if (field.timer) {
            clearTimeout(codeTimer);
            field.timer.textContent = expired ? 'Código expirado.' : '';
        }
    }

    function showValue(field, secret, signal) {
        field.text.textContent = secret.value;
        field.toggle.setAttribute('aria-pressed', 'true');
        labelIcon(field.toggle, 'Ocultar ' + field.title, 'eye-off');
        if (!field.timer) return;
        clearTimeout(codeTimer);
        const update = () => {
            const remaining = Math.min(secret.deadline - performance.now(), secret.wallDeadline - Date.now());
            if (remaining <= 0 || !tokenIsCurrent(signal)) {
                hideValue(field, remaining <= 0 && tokenIsCurrent(signal));
                return;
            }
            field.timer.textContent = 'Válido por ' + Math.ceil(remaining / 1000) + ' s';
            codeTimer = setTimeout(update, Math.min(1000, remaining));
        };
        update();
    }

    function setBusy(trigger, busy) {
        if (busy) {
            trigger.setAttribute('aria-busy', 'true');
            trigger.setAttribute('aria-disabled', 'true');
        } else {
            trigger.removeAttribute('aria-busy');
            trigger.removeAttribute('aria-disabled');
        }
    }

    async function toggleValue(trigger, field) {
        if (!selection || trigger.hasAttribute('aria-busy')) return;
        if (trigger.getAttribute('aria-pressed') === 'true') {
            hideValue(field);
            return;
        }
        const signal = detailSecrets.signal;
        showError('detail-error');
        setBusy(trigger, true);
        try {
            const secret = await reveal(selection.entry, field.field, signal, field.key);
            if (tokenIsCurrent(signal)) showValue(field, secret, signal);
        } catch (failure) {
            if (failure.name !== 'AbortError' && tokenIsCurrent(signal)) {
                showError('detail-error', 'Não foi possível mostrar este campo. Tente novamente.');
            }
        } finally {
            setBusy(trigger, false);
        }
    }

    async function copy(trigger, type, readValue, signal) {
        if (trigger.hasAttribute('aria-busy')) return;
        setBusy(trigger, true);
        const feedback = { key: 'keepass-vault-copy', toFocus: trigger, dialog: detail.open && detail.contains(trigger) ? detail : null };
        try {
            await writeClipboard(async () => {
                const value = await readValue();
                if (!tokenIsCurrent(signal)) throw new DOMException('', 'AbortError');
                return value;
            });
            if (tokenIsCurrent(signal)) notify({ kind: 'success', text: copyMessages[type] }, feedback);
        } catch (failure) {
            if (tokenIsCurrent(signal) && failure.name !== 'AbortError') {
                notify({ kind: 'error', text: 'Não foi possível copiar este campo.' }, feedback);
            }
        } finally {
            setBusy(trigger, false);
        }
    }

    function clearSearch() {
        stopListing();
        clearDetail();
        search = null;
        query.value = '';
        showError('error');
        control('retry').hidden = true;
        if (page) renderEntries();
        else void browse();
        query.focus();
    }

    query.addEventListener('input', () => {
        control('clear-search').hidden = !query.value && !search;
    });
    panel.addEventListener('submit', (event) => {
        if (event.target !== get('search')) return;
        event.preventDefault();
        const text = query.value.trim();
        if (text) void find(text);
        else if (search) clearSearch();
    });

    detail.addEventListener('cancel', (event) => {
        event.preventDefault();
        clearDetail(true);
    });
    detail.addEventListener('close', () => {
        if (!detail.open && selection) clearDetail(true);
    });

    panel.addEventListener('click', (event) => {
        const trigger = event.target.closest('button[data-vault-action]');
        if (!trigger || !visible() || trigger.disabled) return;
        const { vaultAction: action, vaultId: id } = trigger.dataset;
        if (action === 'clear-search') {
            clearSearch();
            return;
        }
        if (action === 'tree' || action === 'group') {
            openGroup(id, action === 'tree');
            return;
        }
        if (action === 'close-entry') {
            clearDetail(true);
            return;
        }
        if (loading) return;
        if (action === 'more') {
            if (search) {
                if (search.nextOffset) void find(search.query, search.nextOffset);
            } else if (page?.nextOffset) void browse(page.group.id, page.nextOffset);
        } else if (action === 'retry' && retry) {
            void load(retry.action, retry.args);
        } else if (action === 'entry') {
            const entry = rows().find((item) => item.id === id);
            if (entry) void openDetail(entry, trigger);
        } else if (literalValues.has(trigger)) {
            const type = action === 'copy-path' || action === 'copy-group' ? 'path' : action === 'copy-username' ? 'username' : 'value';
            void copy(trigger, type, () => Promise.resolve(literalValues.get(trigger)), detail.contains(trigger) ? detailSecrets.signal : listSecrets.signal);
        } else if (protectedValues.has(trigger)) {
            const field = protectedValues.get(trigger);
            if (action.startsWith('toggle-')) {
                void toggleValue(trigger, field);
            } else if (selection) {
                const { entry } = selection;
                const signal = detailSecrets.signal;
                void copy(trigger, field.field === 'custom' ? 'value' : field.field,
                    async () => (await reveal(entry, field.field, signal, field.key)).value, signal);
            }
        } else if (action.startsWith('row-copy-')) {
            const field = action.slice('row-copy-'.length);
            const entry = rows().find((item) => item.id === id);
            if (entry?.[fields[field]?.flag]) {
                const signal = listSecrets.signal;
                void copy(trigger, field, async () => (await reveal(entry, field, signal)).value, signal);
            }
        }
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
        } else {
            suspended = false;
            if (!page && !search && !loading && control('retry').hidden) void browse();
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
