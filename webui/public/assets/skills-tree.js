import { button, dialog, element, leafName, parentPath } from './skills-editor-dom.js';

const MAX_IMPORT_BYTES = 5 * 1024 * 1024;
const kinds = {
    directory: 'Pasta', markdown: 'Markdown', text: 'Texto', image: 'Imagem', binary: 'Binário', proposal: 'Proposta',
};

function fileBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let result = '';
    for (let start = 0; start < bytes.length; start += 8192) {
        result += String.fromCharCode(...bytes.subarray(start, start + 8192));
    }
    return btoa(result);
}

export function mountFileTree(root, { label, request, onOpen, onMutation, hasDirtyPath, announce }) {
    const branches = new Map();
    const pending = new Map();
    const expanded = new Set(['']);
    const rootItem = { name: label, path: '', kind: 'directory' };
    let selected = rootItem;
    let focusPath = '';
    let searchTimer;
    let searchToken = 0;
    let selectionToken = 0;
    let searchResult;
    let stopped = false;
    let operationPending = false;

    const caption = element('div', 'skills-tree-heading');
    caption.append(element('h3', '', 'Explorador'));
    const filter = element('input', 'skills-tree-search');
    filter.type = 'search';
    filter.setAttribute('aria-label', 'Buscar arquivos pelo nome ou caminho');
    filter.placeholder = 'Buscar arquivo';
    const branchStatus = element('p', 'skills-tree-status');
    branchStatus.setAttribute('role', 'status');
    const tree = element('ul', 'skills-tree-list');
    tree.setAttribute('role', 'tree');
    tree.setAttribute('aria-label', `Arquivos de ${label}`);
    const toolbar = element('div', 'skills-tree-tools');
    const addFile = button('Novo arquivo', () => createEntry('file'));
    const addDirectory = button('Nova pasta', () => createEntry('directory'));
    const upload = button('Importar arquivo', chooseImport);
    const refreshButton = button('Atualizar árvore', () => refresh());
    toolbar.append(addFile, addDirectory, upload, refreshButton);
    const actions = element('div', 'skills-tree-actions');
    const selectedPath = element('span', 'skills-tree-path');
    const move = button('Renomear ou mover', moveEntry);
    const remove = button('Excluir', deleteEntry);
    actions.append(selectedPath, move, remove);
    const fileInput = element('input');
    fileInput.type = 'file';
    fileInput.hidden = true;
    fileInput.addEventListener('change', importFile);
    root.replaceChildren(caption, filter, toolbar, branchStatus, tree, actions, fileInput);

    function updateControls() {
        const directory = selected.kind === 'directory' ? selected.path : parentPath(selected.path);
        for (const node of [addFile, addDirectory, upload]) node.disabled = operationPending;
        addFile.title = addDirectory.title = upload.title = directory || label;
        move.disabled = operationPending || !selected.movable;
        remove.disabled = operationPending || !selected.deletable;
        selectedPath.textContent = selected.path || label;
        selectedPath.title = selectedPath.textContent;
    }

    function nodeFor(item, labelForSearch = false) {
        const row = element('li', 'skills-tree-item');
        row.dataset.treePath = item.path;
        row.setAttribute('role', 'treeitem');
        row.tabIndex = focusPath === item.path ? 0 : -1;
        row.setAttribute('aria-selected', String(selected.path === item.path));
        const directory = item.kind === 'directory';
        const open = directory && (expanded.has(item.path) || labelForSearch);
        if (directory) row.setAttribute('aria-expanded', String(open));
        const line = element('span', 'skills-tree-line');
        const icon = element('span', `skills-tree-icon ${directory ? 'skills-tree-folder' : `skills-tree-${item.kind}`}`,
            directory ? (open ? '▾' : '▸') : item.kind === 'proposal' ? '±' : '·');
        icon.setAttribute('aria-hidden', 'true');
        line.append(icon, element('span', 'skills-tree-entry-label', labelForSearch ? item.path : item.name));
        if (item.kind === 'proposal' || item.proposalCount > 0) {
            line.append(element('span', 'skills-tree-proposal-label', item.kind === 'proposal' ? 'Proposta' : String(item.proposalCount)));
        }
        row.setAttribute('aria-label', `${labelForSearch ? item.path : item.name}, ${kinds[item.kind] || item.kind}`);
        row.append(line);
        line.addEventListener('click', () => {
            choose(item);
            focus(item.path);
        });
        if (open && !labelForSearch) {
            const group = element('ul', 'skills-tree-group');
            group.setAttribute('role', 'group');
            const branch = branches.get(item.path);
            for (const child of branch?.items ?? []) group.append(nodeFor(child));
            if (pending.has(item.path)) {
                const loading = element('li', 'skills-tree-loading', 'Carregando…');
                loading.setAttribute('role', 'presentation');
                group.append(loading);
            } else if (Number.isInteger(branch?.nextOffset)) {
                const loadMore = element('li', 'skills-tree-more');
                loadMore.setAttribute('role', 'presentation');
                const nextOffset = branch.nextOffset;
                const more = button('Carregar mais', async () => {
                    await load(item.path, false, nextOffset);
                    const next = branches.get(item.path)?.items[nextOffset];
                    if (next) focus(next.path);
                });
                more.setAttribute('aria-label', `Carregar mais de ${item.name}`);
                loadMore.append(more);
                group.append(loadMore);
            }
            row.append(group);
        }
        return row;
    }

    function render() {
        if (stopped) return;
        const active = document.activeElement?.closest('[data-tree-path]');
        const oldFocus = active?.dataset.treePath;
        const rows = searchResult?.items;
        if (rows) {
            if (rows.length && !rows.some((item) => item.path === focusPath)) focusPath = rows[0].path;
            tree.replaceChildren(...rows.map((item) => nodeFor(item, true)));
        } else {
            tree.replaceChildren(nodeFor(rootItem));
        }
        if (oldFocus != null) focus(oldFocus);
        updateControls();
    }

    function focus(path) {
        const current = [...tree.querySelectorAll('[data-tree-path]')].find((row) => row.dataset.treePath === path);
        if (!current) return false;
        focusPath = path;
        for (const row of tree.querySelectorAll('[tabindex="0"]')) row.tabIndex = -1;
        current.tabIndex = 0;
        current.focus();
        return true;
    }

    function choose(item) {
        if (item.kind !== 'directory') {
            void onOpen(item.path);
            return;
        }
        selected = item;
        if (searchResult) {
            filter.value = '';
            searchResult = undefined;
            ++searchToken;
            branchStatus.textContent = '';
            void reveal(item.path);
        } else if (item.path && expanded.has(item.path)) {
            expanded.delete(item.path);
        } else {
            expanded.add(item.path);
            if (!branches.has(item.path)) void load(item.path);
        }
        render();
    }

    function selectedEntry(path) {
        if (!path) return rootItem;
        return searchResult?.items?.find((entry) => entry.path === path)
            ?? branches.get(parentPath(path))?.items.find((entry) => entry.path === path);
    }

    tree.addEventListener('keydown', (event) => {
        const row = event.target.closest('[data-tree-path]');
        if (!row || event.altKey || event.ctrlKey || event.metaKey) return;
        const visibleRows = [...tree.querySelectorAll('[data-tree-path]')];
        const index = visibleRows.indexOf(row);
        const path = row.dataset.treePath;
        const item = selectedEntry(path);
        if (!item) return;
        const adjacent = { ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: visibleRows.length - 1 }[event.key];
        if (adjacent != null) {
            const next = visibleRows[adjacent];
            if (next) focus(next.dataset.treePath);
        } else if (event.key === 'Enter' || event.key === ' ') {
            choose(item);
            focus(path);
        } else if (event.key === 'ArrowRight' && item.kind === 'directory') {
            if (!expanded.has(path) || searchResult) choose(item);
            else if (visibleRows[index + 1]) focus(visibleRows[index + 1].dataset.treePath);
        } else if (event.key === 'ArrowLeft') {
            if (path && item.kind === 'directory' && expanded.delete(path)) render();
            else if (path) focus(parentPath(path));
        } else {
            return;
        }
        event.preventDefault();
    });

    async function load(path, force = false, offset = 0) {
        if (pending.has(path)) return pending.get(path);
        if (!force && offset === 0 && branches.has(path)) return branches.get(path);
        const task = request('tree', { path, offset }).then((data) => {
            if (stopped) return data;
            if (offset > 0) {
                const previous = branches.get(path)?.items ?? [];
                const combined = new Map([...previous, ...data.items].map((item) => [item.path, item]));
                data = { ...data, items: [...combined.values()] };
            }
            branches.set(path, data);
            const current = selectedEntry(selected.path);
            if (current) selected = current;
            if (!filter.value) branchStatus.textContent = data.truncated && data.nextOffset == null ? 'Use a busca para localizar outros arquivos.' : '';
            return data;
        }).catch((error) => {
            if (!stopped) branchStatus.textContent = error.message;
            return null;
        }).finally(() => {
            pending.delete(path);
            render();
        });
        pending.set(path, task);
        render();
        return task;
    }

    async function reveal(path) {
        const parts = path ? path.split('/') : [];
        for (let depth = 0; depth <= parts.length; depth += 1) {
            const current = parts.slice(0, depth).join('/');
            expanded.add(current);
            await load(current);
        }
        render();
    }

    filter.addEventListener('input', () => {
        clearTimeout(searchTimer);
        const token = ++searchToken;
        const query = filter.value.trim();
        if (!query) {
            searchResult = undefined;
            branchStatus.textContent = '';
            render();
            return;
        }
        searchTimer = setTimeout(async () => {
            branchStatus.textContent = 'Buscando…';
            try {
                const data = await request('search', { query });
                if (token !== searchToken || stopped) return;
                searchResult = data;
                branchStatus.textContent = data.items.length === 0 ? 'Nenhum arquivo encontrado.'
                    : data.truncated ? 'Refine a busca para ver mais resultados.' : '';
                render();
            } catch (error) {
                if (token === searchToken && !stopped) branchStatus.textContent = error.message;
            }
        }, 200);
    });

    async function refresh() {
        await Promise.all([...expanded].map((path) => load(path, true)));
        if (filter.value) filter.dispatchEvent(new Event('input'));
    }

    async function mutate(action, input, message, { open = false } = {}) {
        if (operationPending) return;
        operationPending = true;
        updateControls();
        try {
            const data = await request(action, input, { method: 'POST' });
            if (stopped) return;
            filter.value = '';
            searchResult = undefined;
            if (action === 'move' || action === 'delete') {
                for (const path of [...expanded]) {
                    if (path === input.path || path.startsWith(`${input.path}/`)) {
                        expanded.delete(path);
                        branches.delete(path);
                    }
                }
            }
            await refresh();
            if (action !== 'delete') {
                await reveal(parentPath(data.path));
                selected = selectedEntry(data.path) ?? rootItem;
            } else {
                selected = selectedEntry(parentPath(input.path)) ?? rootItem;
            }
            render();
            onMutation(action, input.path, data);
            if (open) onOpen(data.path);
            announce(message, 'success');
        } catch (error) {
            announce(error.message, 'error');
            await refresh();
        } finally {
            operationPending = false;
            updateControls();
        }
    }

    function targetPath() {
        return selected.kind === 'directory' ? selected.path : parentPath(selected.path);
    }

    async function createEntry(kind) {
        const directory = targetPath();
        const folder = kind === 'directory';
        const value = await dialog(root, {
            title: folder ? 'Nova pasta' : 'Novo arquivo',
            description: directory ? `Em ${directory}` : `Na raiz de ${label}`,
            controls: [{ name: 'name', label: folder ? 'Nome da pasta' : 'Nome do arquivo' }],
            confirm: 'Criar',
        });
        if (!value) return;
        const name = value.name.trim();
        if (!name || /[/\\]/.test(name) || name === '.' || name === '..') {
            announce('Informe somente o nome, sem separadores de caminho.', 'error');
            return;
        }
        const path = directory ? `${directory}/${name}` : name;
        await mutate('create', { path, kind }, folder ? 'Pasta criada.' : 'Arquivo criado.', { open: !folder });
    }

    function chooseImport() {
        fileInput.value = '';
        fileInput.click();
    }

    async function importFile() {
        const [file] = fileInput.files ?? [];
        if (!file) return;
        if (file.size > MAX_IMPORT_BYTES) {
            announce('O arquivo excede o limite de importação de 5 MiB.', 'error');
            return;
        }
        const directory = targetPath();
        const path = directory ? `${directory}/${file.name}` : file.name;
        try {
            const content = fileBase64(await file.arrayBuffer());
            await mutate('import', { path, content }, 'Arquivo importado.', { open: true });
        } catch {
            announce('Não foi possível ler o arquivo escolhido.', 'error');
        }
    }

    function checkWorkingEntry(item) {
        if (!hasDirtyPath(item.path)) return true;
        announce('Salve ou descarte as edições afetadas antes de continuar.', 'error');
        return false;
    }

    async function moveEntry() {
        const item = selected;
        if (!item.movable || !checkWorkingEntry(item)) return;
        const value = await dialog(root, {
            title: 'Renomear ou mover', description: `Informe o destino relativo à raiz da skill para ${item.path}. Links existentes continuam apontando para o caminho anterior.`,
            controls: [{ name: 'path', label: 'Caminho de destino', value: item.path }], confirm: 'Mover',
        });
        if (!value || value.path.trim() === item.path) return;
        await mutate('move', { path: item.path, to: value.path.trim(), revision: item.revision }, 'Arquivo ou pasta movido.');
    }

    async function deleteEntry() {
        const item = selected;
        if (!item.deletable || !checkWorkingEntry(item)) return;
        const value = await dialog(root, {
            title: item.kind === 'directory' ? 'Excluir pasta vazia' : 'Excluir arquivo',
            description: `Remover ${item.path} da fonte da skill?`, confirm: 'Excluir', danger: true,
        });
        if (!value) return;
        await mutate('delete', { path: item.path, revision: item.revision }, 'Arquivo ou pasta excluído.');
    }

    void load('');
    return {
        refresh,
        async selectFile(path) {
            if (!path) return;
            const token = ++selectionToken;
            await reveal(parentPath(path));
            if (stopped || token !== selectionToken) return;
            const item = selectedEntry(path);
            if (item) {
                selected = item;
                if (!filter.value) focusPath = path;
                render();
            }
        },
        focus(path = selected.path) {
            if (!focus(path) && !focus(focusPath) && !focus('')) refreshButton.focus();
        },
        destroy() {
            stopped = true;
            clearTimeout(searchTimer);
        },
    };
}
