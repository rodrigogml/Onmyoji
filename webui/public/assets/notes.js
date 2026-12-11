import { showFileDiffDialog } from './file-diff.js';
import { reviewNoteProposal } from './notes-review.js';
import { button, dialog, element } from './skills-editor-dom.js';
import { applyMarkdownAction, blockStyleMenu, withEditorIcon } from './skills-editor-tools.js';
import { attachFileEditor, fileBlockStyle, formatActions, formatFileSelection, linkAt } from './skills-markdown.js';
import { externalNoteLink, noteAssetUrl, noteLink, notesUrl, renderNotesMarkdown } from './notes-markdown.js';

const expanded = new Set();
const date = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
const trashUrl = '?section=notas&notas_view=lixeira';
const origins = { user: 'Usuário', agent: 'Agente via MCP', review: 'Proposta revisada', restore: 'Versão restaurada' };

function link(text, href, className = '') {
    const anchor = element('a', className, text);
    anchor.setAttribute('href', href);
    return anchor;
}

function field(title, control) {
    const label = element('label', 'form-field', title);
    label.append(control);
    return label;
}

function select(name, entries, value = '') {
    const control = element('select');
    control.name = name;
    for (const [id, label] of entries) control.add(new Option(label, id));
    if ([...control.options].some((option) => option.value === value)) control.value = value;
    return control;
}

function localLinkId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function imageContent(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.addEventListener('load', () => resolve(String(reader.result).split(',', 2)[1]), { once: true });
        reader.addEventListener('error', () => reject(new Error('Não foi possível ler a imagem.')), { once: true });
        reader.readAsDataURL(file);
    });
}

export function mountNotes(root, { nonce, open }) {
    const lifetime = new AbortController();
    const { signal } = lifetime;
    const navigation = root.querySelector('[data-notes-tree]');
    const display = root.querySelector('[data-notes-document]');
    const status = root.querySelector('[data-notes-status]');
    const form = root.querySelector('[data-notes-search]');
    const isTrash = root.dataset.trash === '1';
    const selected = root.dataset.note;
    let notes = new Map();
    let note;
    let editor;
    let file;
    let leavePending;
    let saving;
    let conflict;
    let disposeStyles;
    let updateEditor;
    let searchNumber = 0;
    let updatingCounters = false;

    async function request(action, data = {}, write = false) {
        const query = new URLSearchParams({ section: 'notas', api: action });
        if (!write) for (const [key, value] of Object.entries(data)) query.set(key, value);
        const response = await fetch(`?${query}`, {
            method: write ? 'POST' : 'GET', signal,
            headers: write ? { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf }
                : { Accept: 'application/json' },
            body: write ? JSON.stringify(data) : undefined,
        });
        const reply = await response.json().catch(() => null);
        if (!response.ok || reply?.ok !== true) {
            const error = new Error(reply?.error?.message || 'Não foi possível acessar Notas.');
            Object.assign(error, reply?.error);
            throw error;
        }
        return reply.data;
    }

    function announce(message = '', error = false) {
        if (signal.aborted) return;
        status.textContent = typeof message === 'string' ? message : message.message;
        status.dataset.error = String(error);
        status.hidden = !status.textContent;
    }

    function notePath(id) {
        const path = [];
        for (let page = notes.get(id); page; page = notes.get(page.parent)) path.unshift(page.title);
        return path.join(' / ');
    }

    function destinationOptions(exclude) {
        return [['', 'Nível principal'], ...[...notes.values()].filter((page) => {
            for (let current = page; current; current = notes.get(current.parent)) if (current.id === exclude) return false;
            return true;
        }).map(({ id }) => [id, notePath(id)]).sort((a, b) => a[1].localeCompare(b[1], 'pt-BR'))];
    }

    function renderTree() {
        const groups = new Map();
        for (const page of notes.values()) {
            if (!groups.has(page.parent)) groups.set(page.parent, []);
            groups.get(page.parent).push(page);
        }
        for (let page = notes.get(selected); page?.parent; page = notes.get(page.parent)) expanded.add(page.parent);
        function branch(parent) {
            const list = element('ul', 'notes-tree');
            for (const page of groups.get(parent) ?? []) {
                const item = element('li');
                const row = element('div', 'notes-tree-row');
                if (groups.has(page.id)) {
                    const toggle = button(`Subpáginas de ${page.title}`, () => reveal(!expanded.has(page.id)), { className: 'notes-tree-toggle' });
                    const children = branch(page.id);
                    children.id = `notes-branch-${page.id}`;
                    toggle.setAttribute('aria-controls', children.id);
                    toggle.setAttribute('aria-label', `Subpáginas de ${page.title}`);
                    toggle.textContent = '›';
                    function reveal(show) {
                        if (show) expanded.add(page.id);
                        else expanded.delete(page.id);
                        toggle.setAttribute('aria-expanded', String(show));
                        children.hidden = !show;
                    }
                    reveal(expanded.has(page.id));
                    row.append(toggle);
                    item.append(row, children);
                } else item.append(row);
                const anchor = link(page.title, notesUrl(page.id));
                if (page.id === selected) anchor.setAttribute('aria-current', 'page');
                const pending = element('span', 'notes-pending');
                pending.dataset.notePending = page.id;
                anchor.append(pending);
                row.append(anchor);
                list.append(item);
            }
            return list;
        }
        navigation.replaceChildren(notes.size ? branch(null) : element('p', 'notes-empty', 'A biblioteca está vazia.'));
        updateCounters(notes.values());
    }

    function updateCounters(pages) {
        const counts = new Map([...pages].map(({ id, pending }) => [id, pending]));
        for (const badge of navigation.querySelectorAll('[data-note-pending]')) {
            const count = counts.get(badge.dataset.notePending) || 0;
            badge.textContent = count ? ` · ${count}` : '';
            if (count) badge.setAttribute('aria-label', `${count} propostas pendentes`);
            else badge.removeAttribute('aria-label');
        }
        const total = root.querySelector('[data-notes-pending-total]');
        const count = [...counts.values()].reduce((sum, value) => sum + value, 0);
        total.textContent = count === 1 ? '1 proposta pendente' : `${count} propostas pendentes`;
        total.hidden = !count;
        const button = display.querySelector('[data-notes-review]');
        if (button && note) button.textContent = `Propostas pendentes (${counts.get(note.id) || 0})`;
    }

    async function pollCounters() {
        if (document.hidden || updatingCounters || signal.aborted) return;
        updatingCounters = true;
        try {
            const result = await request('tree');
            updateCounters(result.notes);
        } catch {
            // A próxima consulta corrige os contadores após uma falha transitória.
        } finally {
            updatingCounters = false;
        }
    }

    async function refreshTree() {
        const result = await request('tree');
        notes = new Map(result.notes.map((page) => [page.id, page]));
        renderTree();
    }

    function closeEditor() {
        disposeStyles?.();
        editor?.destroy();
        editor = file = updateEditor = disposeStyles = undefined;
        conflict = undefined;
        root.removeAttribute('data-notes-dirty');
    }

    function isDirty() { return Boolean(file && file.draft !== note?.body); }

    async function confirmLeave() {
        if (!isDirty()) return true;
        leavePending ??= (async () => {
            const decision = await dialog(root, { title: 'Alterações sem salvar',
                description: 'Escolha o que fazer com o rascunho desta nota.', confirm: 'Salvar', discard: true });
            if (decision === 'discard') {
                showPage(note);
                return true;
            }
            return decision ? save() : false;
        })().finally(() => { leavePending = undefined; });
        return leavePending;
    }

    async function save() {
        if (saving) return saving;
        if (!isDirty()) return true;
        if (conflict) {
            announce('Confira a versão atual para continuar editando este rascunho.', true);
            return false;
        }
        saving = (async () => {
            try {
                note = await request('save', { id: note.id, revision: note.revision, body: file.draft }, true);
                announce(isDirty() ? 'Versão salva. Há novas alterações no editor.' : 'Nota salva.');
                return !isDirty();
            } catch (error) {
                if (error.code === 'conflict') conflict = true;
                announce(error, true);
                return false;
            }
        })().finally(() => { saving = undefined; updateEditor?.(); });
        updateEditor?.();
        return saving;
    }

    async function compareCurrent() {
        const current = await request('page', { id: note.id });
        const approved = await showFileDiffDialog(root, {
            title: 'Comparar com a versão atual', description: 'Escolha o texto que ficará no rascunho e salve quando estiver pronto.',
            original: current.body, proposed: file.draft, left: 'Versão atual', right: 'Seu rascunho',
            confirm: 'Usar no rascunho', selectable: true,
        });
        if (!approved || signal.aborted) return;
        note = current;
        conflict = undefined;
        editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: approved.content } });
        announce(isDirty() ? 'Rascunho atualizado. Confira antes de salvar.' : 'A versão atual está aberta.');
        updateEditor?.();
    }

    async function create(parent = null) {
        if (!await confirmLeave()) return;
        const created = await dialog(root, { title: parent ? 'Nova subpágina' : 'Nova nota',
            confirm: 'Criar', keyboardAware: true, controls: [{ name: 'title', label: 'Título', maxLength: 160 }],
            submit: (values) => request('create', { parent, title: values.title }, true) });
        if (created) open(notesUrl(created.id));
    }

    async function organize() {
        await refreshTree();
        const parent = select('parent', destinationOptions(note.id), note.parent || '');
        const organized = await dialog(root, { title: 'Renomear ou mover', confirm: 'Salvar', keyboardAware: true,
            controls: [{ name: 'title', label: 'Título', value: note.title, maxLength: 160 }], body: field('Página pai', parent),
            submit: (values) => request('organize', { id: note.id, revision: note.revision,
                parent: values.parent || null, title: values.title }, true) });
        if (organized) {
            showPage(organized);
            await refreshTree();
            announce('Organização atualizada.');
        }
    }

    async function resolvePending(address) {
        let result = await request('resolve-link', { id: note.id, link: address }, true);
        if (result.choices) {
            const choices = select('target', result.choices.map(({ id, path }) => [id, path.join(' / ')]));
            result = await dialog(root, { title: 'Escolher nota de destino', body: field('Nota', choices), confirm: 'Abrir',
                submit: ({ target }) => request('resolve-link', { id: note.id, link: address, target }, true) });
        }
        if (result?.target && result.target !== note.id) open(notesUrl(result.target));
    }

    async function openEditorLink(address) {
        const internal = noteLink(address);
        const external = externalNoteLink(address);
        if (external) window.open(external, '_blank', 'noopener,noreferrer');
        else if (internal?.id && internal.id !== note.id) open(notesUrl(internal.id));
        else if (internal?.pending && await confirmLeave()) await resolvePending(internal.pending);
        else if (noteAssetUrl(address)) window.open(noteAssetUrl(address), '_blank', 'noopener,noreferrer');
    }

    async function insertLink() {
        const active = editor;
        const range = editor.state.selection.main;
        const label = editor.state.sliceDoc(range.from, range.to);
        const entries = [...notes.values()].map(({ id }) => [id, notePath(id)]).sort((a, b) => a[1].localeCompare(b[1], 'pt-BR'));
        const target = select('target', [['', 'Usar título ou endereço'], ...entries]);
        const value = await dialog(root, { title: 'Inserir link', confirm: 'Inserir', keyboardAware: true,
            body: field('Nota existente', target), controls: [
                { name: 'address', label: 'Título da nota ou endereço externo', required: false, maxLength: 1600 },
                { name: 'label', label: 'Texto do link', value: label, required: false, maxLength: 160 },
            ], submit: ({ target, address, label }) => {
                const title = address.trim();
                if (target) return { label: label || notes.get(target).title, url: `onmyoji-note:${target}` };
                const external = externalNoteLink(title);
                if (external) return { label: label || title, url: external };
                if (title.length > 160 || !title || /^[a-z][\w+.-]*:\/\//i.test(title)) throw new Error('Informe um título ou endereço válido.');
                const encoded = encodeURIComponent(title).replace(/[()]/g, (character) => character === '(' ? '%28' : '%29');
                return { label: label || title, url: `onmyoji-note:new/${localLinkId()}/${encoded}` };
            } });
        if (value && active === editor) formatFileSelection(editor, 'link', value, range);
    }

    async function insertImage() {
        const active = editor;
        const range = editor.state.selection.main;
        const input = element('input');
        input.type = 'file';
        input.name = 'image';
        input.accept = 'image/png,image/jpeg,image/webp,image/gif';
        input.required = true;
        const value = await dialog(root, { title: 'Inserir imagem', confirm: 'Inserir', keyboardAware: true,
            body: field('Arquivo de até 5 MiB', input), controls: [{ name: 'label', label: 'Texto alternativo', maxLength: 160 }],
            submit: async ({ image, label }) => {
                if (!image.size || image.size > 5 * 1024 * 1024) throw new Error('Escolha uma imagem de até 5 MiB.');
                const saved = await request('upload', { content: await imageContent(image) }, true);
                return { label, url: `onmyoji-image:${saved.id}` };
            } });
        if (value && active === editor) formatFileSelection(editor, 'image', value, range);
    }

    async function configureMcp() {
        const config = await request('mcp-config');
        const mode = select('mode', [
            ['off', 'Desativado'], ['read', 'Somente leitura'], ['review', 'Leitura e propostas'],
            ['direct', 'Permitir gravação direta'],
        ], config.mode);
        const saved = await dialog(root, { title: 'MCP de Notas', confirm: 'Salvar',
            description: 'O agente acessa somente as notas autorizadas. A gravação direta vale para as notas com revisão desligada.',
            body: field('Modo da instância', mode),
            submit: ({ mode }) => request('configure-mcp', { mode, revision: config.revision }, true) });
        if (saved) announce('Configuração do MCP salva.');
    }

    async function configureNote() {
        const current = await request('page', { id: note.id });
        const access = select('access', [
            ['none', 'Sem acesso'], ['read', 'Somente leitura'], ['edit', 'Leitura e edição'],
        ], current.access);
        const required = element('input');
        required.type = 'checkbox';
        required.name = 'review';
        required.checked = current.review_required;
        const controls = element('div', 'notes-dialog-stack');
        const check = element('label', 'notes-policy-check');
        check.append(required, document.createTextNode('Revisar alterações do agente'));
        controls.append(field('Acesso a esta nota', access), check);
        const saved = await dialog(root, { title: 'Acesso do agente', confirm: 'Salvar', body: controls,
            submit: ({ access, review }) => request('note-policy', {
                id: note.id, revision: current.revision, access, review_required: review === 'on',
            }, true) });
        if (saved) {
            showPage(saved);
            announce('Acesso da nota atualizado.');
        }
    }

    async function showProposals() {
        const { proposals } = await request('proposals', { id: note.id });
        if (!proposals.length) {
            await dialog(root, { title: 'Propostas pendentes', description: 'Esta nota não tem propostas pendentes.' });
            return;
        }
        const choices = select('proposal', proposals.map((item) => [item.id,
            `${date.format(item.created_at * 1000)} · Base na versão ${item.base_version} · ${item.id.slice(0, 8)}`]));
        const result = await dialog(root, { title: 'Propostas pendentes', body: field('Proposta', choices), confirm: 'Revisar' });
        if (!result) return;
        const reviewed = await reviewNoteProposal(root, request, result.proposal);
        if (reviewed) {
            showPage(reviewed.page);
            await refreshTree();
            announce(reviewed.status === 'resolved' ? 'Proposta concluída.' : 'Decisões salvas. A proposta ainda tem trechos pendentes.');
        }
    }

    async function showHistory() {
        const { versions } = await request('history', { id: note.id });
        const versionChoice = select('number', versions.map((entry) => [entry.number,
            `Versão ${entry.number} · ${date.format(entry.created_at * 1000)} · ${origins[entry.origin] || origins.user}${entry.current ? ' · Atual' : ''}`]));
        const panel = element('div', 'notes-dialog-stack');
        const preview = element('div', 'notes-reading notes-version-preview');
        panel.append(field('Versão', versionChoice), preview);
        async function showVersion() {
            const number = versionChoice.value;
            const result = await request('version', { id: note.id, number });
            if (number === versionChoice.value) renderNotesMarkdown(preview, result.body, undefined, false);
        }
        versionChoice.addEventListener('change', () => { void showVersion().catch((error) => { preview.textContent = error.message; }); });
        if (versions.length > 1) versionChoice.selectedIndex = 1;
        await showVersion();
        const restored = await dialog(root, { title: 'Histórico de versões', body: panel,
            confirm: versions.length > 1 ? 'Restaurar versão' : undefined,
            submit: ({ number }) => request('restore-version', { id: note.id, number, revision: note.revision }, true) });
        if (restored) {
            showPage(restored);
            announce('Versão restaurada.');
        }
    }

    async function sendToTrash() {
        const removed = await dialog(root, { title: 'Mover nota para a lixeira?',
            description: 'A nota e suas subpáginas poderão ser restauradas por 30 dias.', confirm: 'Mover para a lixeira', danger: true,
            submit: () => request('send-to-trash', { id: note.id, revision: note.revision }, true) });
        if (removed) open(trashUrl);
    }

    function action(text, callback, { primary = false, toolbar = false } = {}) {
        return button(text, () => {
            Promise.resolve().then(callback).catch((error) => announce(error, true));
        }, { primary: !toolbar, className: primary || toolbar ? '' : 'secondary-button' });
    }

    function showPage(page, editing = false) {
        closeEditor();
        note = page;
        announce();
        const header = element('header', 'notes-heading');
        if (note.path.length > 1) header.append(element('p', 'notes-path', note.path.slice(0, -1).join(' / ')));
        const heading = element('h2', '', note.title);
        const actions = element('div', 'notes-actions');
        header.append(heading, actions);
        display.replaceChildren(header);
        if (editing) {
            mountEditor(actions);
            return;
        }
        const proposals = action(`Propostas pendentes (${note.pending})`, showProposals);
        proposals.dataset.notesReview = '';
        actions.append(action('Editar', () => showPage(note, true), { primary: true }),
            proposals, action('Acesso do agente', configureNote),
            action('Nova subpágina', () => create(note.id)), action('Renomear ou mover', organize),
            action('Histórico', showHistory), action('Mover para a lixeira', sendToTrash));
        const reading = element('div', 'notes-reading');
        if (note.body) renderNotesMarkdown(reading, note.body, (address) => void resolvePending(address).catch((error) => announce(error, true)));
        else reading.append(element('p', 'notes-empty', 'Esta nota está vazia.'));
        display.append(reading);
    }

    function mountEditor(actions) {
        const saveButton = action('Salvar', save, { primary: true });
        const compare = action('Comparar com a versão atual', compareCurrent);
        const end = action('Voltar à leitura', async () => { if (await confirmLeave()) showPage(note); });
        actions.append(saveButton, end, compare);
        const toolbar = element('div', 'skills-format-toolbar');
        toolbar.setAttribute('role', 'group');
        toolbar.setAttribute('aria-label', 'Formatação Markdown');
        const surface = element('div', 'skills-code-surface notes-edit-surface');
        display.append(toolbar, surface);
        file = { name: note.title, path: `${note.id}.md`, mode: 'md', kind: 'markdown', draft: note.body, editable: true };
        updateEditor = () => {
            saveButton.disabled = Boolean(saving || conflict || !isDirty());
            compare.hidden = !conflict;
            root.toggleAttribute('data-notes-dirty', isDirty());
        };
        editor = attachFileEditor(surface, file, {
            nonce, resolveImage: noteAssetUrl, onChange: (value) => { file.draft = value; updateEditor(); },
            onOpenLink: ({ url }) => void openEditorLink(url).catch((error) => announce(error, true)), onSave: () => { void save(); },
        });
        const headings = blockStyleMenu(() => fileBlockStyle(editor), (level) => formatFileSelection(editor, 'heading', level));
        disposeStyles = headings.dispose;
        toolbar.append(headings.element);
        for (const [command, label, icon] of formatActions) {
            const run = command === 'link' ? insertLink : command === 'image' ? insertImage : () => {
                const active = editor;
                return applyMarkdownAction(root, active, command, () => active === editor);
            };
            toolbar.append(withEditorIcon(action(label, run, { toolbar: true }), icon, label));
        }
        toolbar.append(withEditorIcon(action('Abrir link', () => {
            const target = linkAt(editor);
            if (target) return openEditorLink(target.url);
        }, { toolbar: true }), 'link-actions', 'Abrir link'));
        updateEditor();
        editor.focus();
    }

    async function restore(item) {
        let restored;
        try {
            restored = await request('restore-page', { id: item.id }, true);
        } catch (error) {
            if (!['restore_destination', 'title_conflict'].includes(error.code)) throw error;
            await refreshTree();
            const destinations = select('parent', destinationOptions(item.id), item.parent || '');
            restored = await dialog(root, { title: 'Escolher local para restaurar', description: error.message,
                body: field('Página pai', destinations), controls: [{ name: 'title', label: 'Título', value: item.title, maxLength: 160 }],
                confirm: 'Restaurar', submit: ({ parent, title }) => request('restore-page', { id: item.id, parent: parent || null, title }, true) });
        }
        if (restored) open(notesUrl(restored.id));
    }

    async function showTrash() {
        const { items } = await request('trash');
        display.replaceChildren(element('h2', '', 'Lixeira'));
        if (!items.length) display.append(element('p', 'notes-empty', 'A lixeira está vazia.'));
        for (const item of items) {
            const card = element('article', 'notes-trash-item');
            const actions = element('div', 'notes-actions');
            const expiration = `Até ${date.format(item.expires_at * 1000)}`;
            card.append(element('h3', '', item.title), element('p', 'notes-path', item.path),
                element('p', 'notes-path', `${expiration} · ${item.count} ${item.count === 1 ? 'página' : 'páginas'}`), actions);
            actions.append(action('Restaurar', () => restore(item)), action('Excluir definitivamente', async () => {
                const removed = await dialog(root, { title: 'Excluir definitivamente?',
                    description: `A exclusão de “${item.title}” também remove as subpáginas e seu histórico.`,
                    confirm: 'Excluir definitivamente', danger: true,
                    submit: () => request('purge', { id: item.id, confirm: true }, true) });
                if (removed) {
                    await showTrash();
                    announce('Nota excluída.');
                }
            }));
            display.append(card);
        }
    }

    async function search(query) {
        const number = ++searchNumber;
        if (!query.trim()) { renderTree(); return; }
        const { results } = await request('search', { query });
        if (number !== searchNumber) return;
        const list = element('ul', 'notes-results');
        for (const result of results) {
            const row = element('li');
            row.append(link(result.title, notesUrl(result.id)), element('p', 'notes-path', result.path.join(' / ')));
            if (result.snippet) row.append(element('p', 'notes-snippet', result.snippet));
            list.append(row);
        }
        navigation.replaceChildren(results.length ? list : element('p', 'notes-empty', 'Nenhuma nota encontrada.'));
    }

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        void search(form.querySelector('input').value).catch((error) => announce(error, true));
    }, { signal });
    form.querySelector('input').addEventListener('input', (event) => {
        if (!event.target.value) void search('');
    }, { signal });
    const counterTimer = window.setInterval(() => { void pollCounters(); }, 20000);
    document.addEventListener('visibilitychange', () => { void pollCounters(); }, { signal });
    root.querySelector('[data-notes-mcp]').addEventListener('click', () => {
        void configureMcp().catch((error) => announce(error, true));
    }, { signal });
    root.querySelector('[data-notes-create]').addEventListener('click', () => {
        void create().catch((error) => announce(error, true));
    }, { signal });
    window.addEventListener('beforeunload', (event) => {
        if (isDirty()) { event.preventDefault(); event.returnValue = ''; }
    }, { signal });
    root.toggleAttribute('data-notes-open', Boolean(selected || isTrash));
    void (async () => {
        try {
            await refreshTree();
            if (isTrash) await showTrash();
            else if (selected) showPage(await request('page', { id: selected }));
            else display.replaceChildren(element('p', 'notes-empty', 'Selecione uma nota ou crie uma nova.'));
            announce();
        } catch (error) {
            announce(error, true);
            if (error.code === 'in_trash') display.append(link('Abrir lixeira', trashUrl));
        }
    })();

    return { isDirty, confirmLeave, destroy() { clearInterval(counterTimer); lifetime.abort(); closeEditor(); } };
}
