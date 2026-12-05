import { showPortalNotification } from './portal-notifications.js';
import { bindPanelResize } from './panel-resize.js';
import { button, dialog, element, leafName, normalizeLink } from './skills-editor-dom.js';
import { applyFileEdits, attachFileEditor, findInFile, formatFileSelection, linkAt, scrollToMarkdownHeading, switchFileEditorMode } from './skills-markdown.js';
import { editSkillMetadata, readSkillMetadata } from './skills-metadata.js';
import { mountReview } from './skills-review.js';
import { mountFileTree } from './skills-tree.js';

const workspaces = new Map();
const mounts = new WeakMap();
const unsavedReviewChecks = new Set();
const formatActions = [
    ['bold', 'Negrito', 'B'], ['italic', 'Itálico', 'I'], ['strike', 'Tachado', 'S̶'], ['code', 'Código em linha', '`code`'],
    ['list', 'Lista com marcadores', 'Lista'], ['numbered', 'Lista numerada', '1. Lista'], ['task', 'Lista de tarefas', '☑ Tarefa'],
    ['quote', 'Citação', 'Citação'], ['fence', 'Bloco de código', 'Código'], ['table', 'Inserir tabela', 'Tabela'],
    ['link', 'Inserir link', 'Link'], ['image', 'Inserir imagem', 'Imagem'],
];

function changed(file) {
    return file.loaded && file.draft !== file.content;
}

function hasDrafts() {
    return [...workspaces.values()].some((workspace) => [...workspace.files.values()].some(changed));
}

window.addEventListener('beforeunload', (event) => {
    if (!hasDrafts() && ![...unsavedReviewChecks].some((hasEdits) => hasEdits())) return;
    event.preventDefault();
    event.returnValue = '';
});

function endpoint(skill, action, query = {}) {
    return `?${new URLSearchParams({ section: 'skills', api: action, skill, ...query })}`;
}

function requester(skill, csrf) {
    return async (action, payload = {}, { method = action.startsWith('review-') ? 'POST' : 'GET' } = {}) => {
        const writing = method === 'POST';
        const headers = { Accept: 'application/json' };
        if (writing) {
            headers['Content-Type'] = 'application/json';
            headers['X-CSRF-Token'] = csrf;
        }
        let response;
        try {
            response = await fetch(endpoint(skill, action, writing ? {} : payload), {
                method, headers, cache: 'no-store', credentials: 'same-origin',
                body: writing ? JSON.stringify({ ...payload, skill }) : undefined,
            });
        } catch {
            throw new Error('Não foi possível acessar o servidor. Confira a conexão e tente de novo.');
        }
        const reply = await response.json().catch(() => null);
        if (response.ok && reply?.ok) return reply.data;
        const failure = new Error(reply?.error?.message || 'Não foi possível concluir a operação na sessão atual.');
        failure.status = response.status;
        failure.code = reply?.error?.code;
        failure.details = reply?.error?.details;
        throw failure;
    };
}

function comparison(before, after, leftTitle, rightTitle) {
    const box = element('div', 'skills-file-comparison');
    for (const [title, text] of [[leftTitle, before], [rightTitle, after]]) {
        const pane = element('section');
        const code = element('pre', '', text);
        code.tabIndex = 0;
        code.setAttribute('aria-label', title);
        pane.append(element('h4', '', title), code);
        box.append(pane);
    }
    return box;
}

function activateDownload(content, name) {
    const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
    const anchor = element('a');
    anchor.href = url;
    anchor.download = name;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export function mountSkills(root) {
    const existing = mounts.get(root);
    if (existing) return existing;
    const skill = root.dataset.skill;
    const request = requester(skill, root.dataset.csrf);
    const workspace = root.querySelector('[data-skills-workspace]');
    const fileLayout = root.querySelector('[data-skills-file-layout]');
    const tabsHost = root.querySelector('[data-skills-tabs]');
    const metadata = root.querySelector('[data-skills-metadata]');
    const notices = element('p', 'skills-editor-notice');
    const tabs = element('div', 'skills-file-tabs');
    const tabsBar = element('div', 'skills-file-tabs-bar');
    const editorPanel = element('div', 'skills-document');
    const reviewPanel = element('div', 'skills-document-review');
    const treeHost = root.querySelector('[data-skills-tree]');
    treeHost.id = 'skills-file-tree';
    let state = workspaces.get(skill);
    if (!state) {
        state = { files: new Map(), activePath: '' };
        workspaces.set(skill, state);
    }
    let editor;
    let editing;
    let renderControls;
    let reviewPath;
    let stopped = false;
    let locationVersion = 0;
    let metadataVersion = 0;
    let metadataTimer;

    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Arquivos abertos');
    notices.setAttribute('role', 'status');
    editorPanel.id = 'skills-file-content';
    editorPanel.setAttribute('role', 'tabpanel');
    editorPanel.tabIndex = 0;
    reviewPanel.hidden = true;
    const treeToggle = button('Explorar arquivos', () => setTreeOpen(!fileLayout.hasAttribute('data-tree-open')), { className: 'skills-tree-toggle' });
    treeToggle.setAttribute('aria-controls', treeHost.id);
    treeToggle.setAttribute('aria-expanded', 'false');
    tabsBar.append(treeToggle, tabs);
    tabsHost.replaceChildren(tabsBar);
    workspace.replaceChildren(notices, editorPanel, reviewPanel);

    const reviewer = mountReview({
        root: reviewPanel, request, notify: announce,
        onChange: ({ path, finalized }) => {
            if (stopped) return;
            void tree.refresh();
            if (finalized) {
                void loadFile(state.files.get(path), { force: true });
                for (const file of state.files.values()) {
                    if (file.kind === 'proposal' && file.original === path) void loadFile(file, { force: true });
                }
                void showMetadata();
            }
        },
    });
    const unsavedReview = () => Boolean(reviewPath && reviewer.isDirty());
    unsavedReviewChecks.add(unsavedReview);
    const tree = mountFileTree(treeHost, {
        label: root.dataset.source || skill, request, announce,
        onOpen: (path) => {
            setTreeOpen(false, false);
            void activate(path, { focus: true });
        },
        onDismiss: () => setTreeOpen(false),
        onMutation: fileTreeChanged,
        hasDirtyPath: (path) => (reviewPath && (reviewPath === path || reviewPath.startsWith(`${path}/`)))
            || [...state.files.values()].some((file) => (file.saving || changed(file)) && (file.path === path || file.path.startsWith(`${path}/`))),
    });
    const stopResize = bindPanelResize({ panel: treeHost, container: fileLayout, property: '--skills-tree-width',
        name: 'skills-tree', label: 'Largura do explorador de arquivos', reserve: 350 });

    function announce(text, kind = 'info') {
        if (stopped) return;
        notices.textContent = text;
        notices.dataset.kind = kind;
        if (kind === 'error' || kind === 'warning') showPortalNotification({ text, kind }, { key: `skills:${skill}` });
    }

    function setTreeOpen(open, restoreFocus = true) {
        fileLayout.toggleAttribute('data-tree-open', open);
        treeToggle.setAttribute('aria-expanded', String(open));
        if (open) tree.focus();
        else if (restoreFocus) treeToggle.focus({ preventScroll: true });
    }

    root.addEventListener('keydown', handleRootKey);
    function handleRootKey(event) {
        if (event.key === 'Escape' && fileLayout.hasAttribute('data-tree-open')) setTreeOpen(false);
    }

    function fileTreeChanged(action, oldPath, data) {
        window.dispatchEvent(new CustomEvent('skills:files-changed'));
        const previous = state.activePath;
        if (action === 'move' || action === 'delete') {
            for (const [path, file] of [...state.files]) {
                if (path !== oldPath && !path.startsWith(`${oldPath}/`)) continue;
                state.files.delete(path);
                if (action === 'move') {
                    const moved = `${data.path}${path.slice(oldPath.length)}`;
                    state.files.set(moved, { path: moved, name: leafName(moved), mode: file.mode });
                    if (previous === path) state.activePath = moved;
                } else if (previous === path) {
                    state.activePath = [...state.files.keys()].at(-1) || '';
                }
            }
        }
        if (previous !== state.activePath) void activate(state.activePath, { replace: true, focus: true });
        else renderTabs();
        void showMetadata();
    }

    async function showMetadata() {
        const version = ++metadataVersion;
        try {
            const draft = state.files.get('SKILL.md');
            const file = draft?.loaded && !draft.error ? draft : await request('file', { path: 'SKILL.md' });
            if (stopped || version !== metadataVersion) return;
            const source = file.draft ?? file.content;
            if (typeof source !== 'string') {
                metadata.replaceChildren(element('p', 'skills-document-meta', 'Os metadados requerem uma definição em formato de texto.'));
                return;
            }
            const current = readSkillMetadata(source);
            const open = button('Abrir SKILL.md', () => { void activate('SKILL.md', { focus: true }); });
            if (current.kind === 'invalid' || current.kind === 'raw') {
                const note = current.kind === 'invalid' ? 'O cabeçalho YAML está incompleto ou inválido.' : 'Este formato de cabeçalho requer edição em Raw.';
                metadata.replaceChildren(element('p', 'skills-document-meta', note), button('Abrir em Raw', () => { void openRawDefinition(); }));
                return;
            }
            const list = element('dl', 'skills-metadata-list');
            for (const [key, label] of [['name', 'Nome'], ['description', 'Descrição']]) {
                const group = element('div');
                group.append(element('dt', '', label), element('dd', '', current.fields[key]?.value || 'Não informado'));
                list.append(group);
            }
            const actions = element('div', 'skills-document-actions');
            actions.append(open);
            if (file.editable) actions.append(button(current.kind === 'legacy' ? 'Adicionar metadados' : 'Editar metadados', () => { void editMetadata(); }));
            metadata.replaceChildren(list, actions);
        } catch (error) {
            if (stopped || version !== metadataVersion) return;
            metadata.replaceChildren(element('p', 'skills-document-meta', error.message));
        }
    }

    async function openRawDefinition() {
        await activate('SKILL.md', { focus: true });
        if (editing?.path !== 'SKILL.md' || reviewPath) return;
        switchFileEditorMode(editor, editing, 'raw');
        renderControls?.();
    }

    async function editMetadata() {
        await activate('SKILL.md');
        const file = editing;
        if (file?.path !== 'SKILL.md' || reviewPath || !file.editable) return;
        const source = file.draft;
        const current = readSkillMetadata(source);
        if (current.kind === 'invalid' || current.kind === 'raw') {
            await openRawDefinition();
            return;
        }
        const values = await dialog(root, {
            title: current.kind === 'legacy' ? 'Adicionar metadados' : 'Editar metadados',
            description: 'Nome e descrição serão incluídos no rascunho de SKILL.md. Confira e salve o arquivo para aplicar.',
            controls: [{ name: 'name', label: 'Nome', value: current.fields.name?.value },
                { name: 'description', label: 'Descrição', type: 'textarea', value: current.fields.description?.value }],
            confirm: 'Aplicar ao rascunho',
        });
        if (!values || stopped || editing !== file) return;
        if (source !== file.draft) {
            announce('O rascunho mudou. Abra os metadados novamente para continuar.', 'warning');
            return;
        }
        try {
            applyFileEdits(editor, editSkillMetadata(source, current, values));
            editor.focus();
        } catch (error) { announce(error.message, 'error'); }
    }

    function renderTabs() {
        if (stopped) return;
        const old = tabs.contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : null;
        tabs.replaceChildren();
        for (const [position, file] of [...state.files.values()].entries()) {
            const group = element('div', 'skills-file-tab-group');
            group.setAttribute('role', 'presentation');
            const active = file.path === state.activePath;
            group.toggleAttribute('data-active', active);
            const tab = button(file.name, () => { void activate(file.path); }, { className: 'skills-file-tab' });
            tab.id = `skills-file-tab-${position}`;
            tab.dataset.file = file.path;
            tab.title = file.path;
            tab.setAttribute('role', 'tab');
            tab.setAttribute('aria-controls', editorPanel.id);
            tab.setAttribute('aria-selected', String(active));
            tab.setAttribute('aria-label', `${file.path}${changed(file) ? ' · Alterações sem salvar' : ''}`);
            tab.tabIndex = active ? 0 : -1;
            tab.toggleAttribute('data-dirty', changed(file));
            if (active) editorPanel.setAttribute('aria-labelledby', tab.id);
            const close = button('×', () => { void closeFile(file.path); }, { className: 'skills-file-tab-close' });
            close.setAttribute('aria-label', `Fechar ${file.path}`);
            group.append(tab, close);
            tabs.append(group);
        }
        if (old) [...tabs.querySelectorAll('button')].find((node) => node.getAttribute('aria-label') === old)?.focus({ preventScroll: true });
    }

    tabs.addEventListener('keydown', (event) => {
        const tab = event.target.closest('[role="tab"]');
        if (!tab) return;
        const nodes = [...tabs.querySelectorAll('[role="tab"]')];
        const position = nodes.indexOf(tab);
        const next = { ArrowRight: (position + 1) % nodes.length, ArrowLeft: (position + nodes.length - 1) % nodes.length,
            Home: 0, End: nodes.length - 1 }[event.key];
        if (event.key === 'Delete') {
            event.preventDefault();
            void closeFile(tab.dataset.file);
        } else if (next != null) {
            event.preventDefault();
            nodes[next]?.focus();
        }
    });

    function saveLocation(path, replace = false) {
        const url = new URL(location.href);
        if (path) {
            url.searchParams.set('file', path);
            url.searchParams.delete('empty');
        } else {
            url.searchParams.delete('file');
            url.searchParams.set('empty', '1');
        }
        if (url.href !== location.href) history[replace ? 'replaceState' : 'pushState'](null, '', url);
    }

    async function closeFile(path) {
        const file = state.files.get(path);
        if (!file || file.saving) return;
        if (reviewPath === path && !await leaveReview()) return;
        if (changed(file) && !await dialog(root, {
            title: 'Fechar arquivo sem salvar', description: `Descartar as alterações em ${file.path}?`, confirm: 'Descartar e fechar', danger: true,
        })) return;
        const paths = [...state.files.keys()];
        const index = paths.indexOf(path);
        state.files.delete(path);
        if (state.activePath === path) {
            await activate(paths[index + 1] || paths[index - 1] || '', { replace: true, focus: true });
        } else {
            renderTabs();
            tabs.querySelector('[aria-selected="true"]')?.focus();
        }
    }

    async function leaveReview() {
        if (!reviewPath) return true;
        if (reviewer.isDirty() && !await dialog(root, {
            title: 'Sair da revisão', description: 'As decisões e edições ainda não salvas serão descartadas.',
            confirm: 'Sair da revisão', danger: true,
        })) return false;
        reviewPath = undefined;
        reviewPanel.hidden = true;
        editorPanel.hidden = false;
        return true;
    }

    async function activate(path, { history = true, replace = false, focus = false, anchor = '', update = false } = {}) {
        if (stopped) return;
        if (reviewPath && !await leaveReview()) return;
        if (path !== state.activePath) disconnectEditor();
        state.activePath = path;
        if (history) saveLocation(path, replace);
        if (!path) {
            renderTabs();
            renderFile();
            return;
        }
        let file = state.files.get(path);
        if (!file) {
            file = { path, name: leafName(path) };
            state.files.set(path, file);
        }
        renderTabs();
        if (editing !== file) renderFile();
        void tree.selectFile(path);
        await loadFile(file, { force: update });
        if (state.activePath !== file.path || stopped) return;
        if (anchor && editor && !scrollToMarkdownHeading(editor, anchor)) announce(`O destino “${anchor}” não aparece neste arquivo.`, 'warning');
        else if (focus && editor) editor.focus();
        else if (focus) editorPanel.focus({ preventScroll: true });
    }

    async function loadFile(file, { force = false } = {}) {
        if (!file || file.saving || (!force && file.loaded)) return;
        if (file.fetching) return file.fetching;
        file.error = undefined;
        const task = request('file', { path: file.path }).then((data) => {
            if (changed(file) && data.revision !== file.revision) {
                file.conflict = data;
                if (editing === file) renderFile();
                return;
            }
            const previousPath = file.path;
            const previous = file.content;
            const draft = changed(file) ? file.draft : data.content || '';
            Object.assign(file, data, { loaded: true, draft });
            file.mode ??= file.kind === 'markdown' ? 'md' : 'raw';
            if (data.path !== previousPath) {
                state.files.delete(previousPath);
                state.files.set(data.path, file);
                if (state.activePath === previousPath) {
                    state.activePath = data.path;
                    saveLocation(data.path, true);
                }
            }
            if (previous !== data.content && draft === data.content) {
                if (editing === file) disconnectEditor();
                file.editorState = undefined;
            }
        }).catch((error) => {
            if (!file.loaded || error.status === 404) file.error = error;
            else announce(error.message, 'warning');
        }).finally(() => {
            file.fetching = null;
            if (stopped) return;
            renderTabs();
            if (state.activePath === file.path && !reviewPath) {
                if (file === editing && !file.error) renderControls?.();
                else renderFile();
            }
        });
        file.fetching = task;
        return task;
    }

    function disconnectEditor() {
        if (!editor) return;
        editing.scroll = editor.scrollDOM.scrollTop;
        editing.editorState = editor.state;
        editor.destroy();
        editor = undefined;
        editing = undefined;
        renderControls = undefined;
    }

    async function showLinkActions(file, link) {
        if (!link) {
            announce('Posicione o cursor em um link ou imagem para ver as ações.', 'info');
            return;
        }
        const actionBox = element('div', 'skills-link-actions');
        const target = normalizeLink(file.path, link.url);
        let choice;
        const finish = (action) => {
            choice = action;
            actionBox.closest('dialog').close();
        };
        if (target?.external) {
            const open = element('a', 'skills-tool-button', 'Abrir em nova aba');
            open.href = target.external;
            open.target = '_blank';
            open.rel = 'noopener noreferrer';
            actionBox.append(open);
        } else if (target?.path) {
            actionBox.append(button('Abrir para editar', () => finish('open')));
        }
        if (file.editable) actionBox.append(button('Editar endereço', () => finish('edit')));
        actionBox.append(button('Copiar caminho', () => finish('copy')));
        await dialog(root, { title: 'Ações do link', description: link.url, body: actionBox });
        if (choice === 'open') await activate(target.path, { focus: true, anchor: target.anchor });
        if (choice === 'edit' && editor && editing === file) {
            const isImage = editor.state.sliceDoc(link.from, link.to).startsWith('!');
            const label = /^!?\[([^\]]*)\]/.exec(editor.state.sliceDoc(link.from, link.to))?.[1];
            await editLink(file, isImage ? 'image' : 'link', { from: link.from, to: link.to }, label, link.url);
        }
        if (choice === 'copy') {
            try {
                await navigator.clipboard.writeText(target?.path || target?.external || link.url);
                announce('Caminho copiado.', 'success');
            } catch { announce('O navegador não pôde acessar a área de transferência.', 'warning'); }
        }
    }

    async function editLink(file, kind, selection, label, url = '') {
        const value = await dialog(root, {
            title: kind === 'image' ? 'Imagem Markdown' : 'Link Markdown',
            controls: [{ name: 'label', label: kind === 'image' ? 'Texto alternativo' : 'Texto do link', value: label },
                { name: 'url', label: 'Endereço ou caminho relativo', value: url }], confirm: 'Inserir',
        });
        if (!value || !editor || editing !== file) return;
        formatFileSelection(editor, kind, value, selection);
    }

    function openProposal(file, path) {
        if (changed(file)) {
            announce('Salve ou descarte o rascunho deste arquivo para abrir a revisão.', 'warning');
            return;
        }
        reviewPath = file.path;
        editorPanel.hidden = true;
        reviewPanel.hidden = false;
        const chrome = element('div', 'skills-review-return');
        chrome.append(button('Voltar ao arquivo', async () => {
            if (await leaveReview()) {
                renderControls?.();
                await loadFile(file, { force: true });
                editor?.focus();
            }
        }));
        reviewPanel.before(chrome);
        reviewPanel.previousElementSibling.hidden = false;
        const observer = new MutationObserver(() => {
            if (!reviewPanel.hidden) return;
            chrome.remove();
            observer.disconnect();
        });
        observer.observe(reviewPanel, { attributeFilter: ['hidden'] });
        void reviewer.open({ path: file.path, proposal: path });
        chrome.firstElementChild.focus();
    }

    function renderProposalNotice(container, file) {
        container.replaceChildren();
        container.hidden = !file.proposals?.length && !(file.kind === 'proposal' && file.original);
        if (container.hidden) return;
        if (file.kind === 'proposal') {
            container.append(element('p', '', 'Proposta pendente.'), button('Abrir original', () => { void activate(file.original, { focus: true }); }));
            return;
        }
        const count = file.proposals.length;
        container.append(element('p', '', count === 1 ? 'Há uma proposta para este arquivo.' : `Há ${count} propostas para este arquivo.`));
        if (count === 1) {
            container.append(button('Revisar proposta', () => openProposal(file, file.proposals[0].path)));
            return;
        }
        const selection = element('select');
        selection.setAttribute('aria-label', 'Proposta para revisar');
        for (const proposal of file.proposals) {
            const option = element('option', '', leafName(proposal.path));
            option.value = proposal.path;
            selection.append(option);
        }
        container.append(selection, button('Revisar proposta', () => openProposal(file, selection.value)));
    }

    function applyRemote(file, keepDraft) {
        const data = file.conflict;
        if (!data) return;
        const draft = keepDraft ? file.draft : data.content;
        disconnectEditor();
        Object.assign(file, data, { draft, error: undefined, conflict: undefined, editorState: undefined });
        renderTabs();
        renderFile();
    }

    function showConflictActions(panel, file) {
        panel.replaceChildren();
        panel.hidden = !file.conflict && !(file.error && changed(file));
        if (panel.hidden) return;
        panel.append(element('p', '', file.conflict ? 'O arquivo foi alterado fora desta aba. Seu rascunho está preservado.' : file.error.message));
        if (file.conflict) {
            panel.append(button('Comparar versões', async () => {
                const confirmed = await dialog(root, {
                    title: 'Comparar com a versão atual',
                    description: 'Use a revisão atual como base para continuar com seu rascunho. Confira e salve o texto resultante quando estiver pronto.',
                    body: comparison(file.conflict.content || '', file.draft, 'Versão atual', 'Seu rascunho'),
                    confirm: 'Usar revisão atual como base',
                });
                if (confirmed) applyRemote(file, true);
            }), button('Recarregar versão atual', async () => {
                if (await dialog(root, { title: 'Recarregar arquivo', description: 'Descartar o rascunho desta aba e abrir a versão atual?',
                    confirm: 'Descartar rascunho', danger: true })) applyRemote(file, false);
            }));
        }
        panel.append(button('Baixar rascunho', () => activateDownload(file.draft, file.name)));
    }

    function renderFile() {
        if (stopped || reviewPath) return;
        disconnectEditor();
        const file = state.files.get(state.activePath);
        editorPanel.replaceChildren();
        if (!file) {
            editorPanel.removeAttribute('aria-labelledby');
            editorPanel.append(element('p', 'skills-empty', 'Abra um arquivo no explorador.'));
            return;
        }
        if (file.error && !changed(file)) {
            editorPanel.append(element('p', 'skills-empty', file.error.message),
                button('Tentar carregar novamente', () => { void loadFile(file, { force: true }); }));
            return;
        }
        if (!file.loaded) {
            editorPanel.append(element('p', 'skills-empty', 'Carregando arquivo…'));
            return;
        }
        const header = element('div', 'skills-document-heading');
        const path = element('code', 'skills-document-path', file.path);
        const actions = element('div', 'skills-document-actions');
        const status = element('span', 'skills-document-meta');
        status.setAttribute('role', 'status');
        const download = element('a', 'skills-tool-button', 'Baixar');
        download.href = endpoint(skill, 'asset', { path: file.path, download: '1' });
        download.setAttribute('download', file.name);
        actions.append(status, download);
        header.append(path, actions);
        const proposal = element('div', 'skills-document-banner');
        const conflict = element('div', 'skills-document-banner skills-file-conflict');
        editorPanel.append(header, proposal, conflict);
        renderProposalNotice(proposal, file);
        showConflictActions(conflict, file);
        if (typeof file.content !== 'string') {
            if (file.kind === 'image') {
                const image = element('img', 'skills-asset-preview');
                image.alt = file.name;
                image.src = endpoint(skill, 'asset', { path: file.path, inline: '1' });
                image.addEventListener('error', () => image.replaceWith(element('p', 'skills-empty', 'A prévia está indisponível. Use Baixar para abrir o arquivo.')));
                editorPanel.append(image);
            } else {
                editorPanel.append(element('p', 'skills-empty', 'Abra este formato pelo download.'));
            }
            return;
        }
        const markdown = ['markdown', 'proposal'].includes(file.kind);
        const toolbar = element('div', 'skills-document-toolbar');
        const modes = element('div', 'skills-editor-modes');
        const mdToolbar = element('div', 'skills-format-toolbar');
        const surface = element('div', 'skills-code-surface');
        const save = button('Salvar arquivo', () => { void saveFile(file); }, { primary: true });
        if (file.editable) actions.append(save);
        editorPanel.append(toolbar, mdToolbar, surface);
        const selectMode = (mode) => {
            switchFileEditorMode(editor, file, mode);
            updateToolbar();
            editor.focus();
        };
        const md = button('MD', () => selectMode('md'));
        const raw = button('Raw', () => selectMode('raw'));
        modes.role = 'group';
        modes.setAttribute('aria-label', 'Modo de edição');
        modes.append(md, raw);
        if (markdown) toolbar.append(modes);
        toolbar.append(button('Buscar no arquivo', () => findInFile(editor)));
        if (markdown) mdToolbar.append(button('Ações do link', () => { void showLinkActions(file, linkAt(editor)); }));
        if (markdown && file.editable) {
            const heading = element('select', 'skills-heading-select');
            heading.setAttribute('aria-label', 'Selecionar estilo de título');
            for (const [value, label] of [['', 'Estilo de bloco'], ['0', 'Parágrafo'], ...Array.from({ length: 6 }, (_, i) => [String(i + 1), `Título ${i + 1}`])]) {
                const option = element('option', '', label);
                option.value = value;
                heading.append(option);
            }
            heading.addEventListener('change', () => {
                if (heading.value !== '') formatFileSelection(editor, 'heading', Number(heading.value));
                heading.value = '';
            });
            mdToolbar.prepend(heading);
            for (const [command, title, label] of formatActions) {
                const input = button(label, () => {
                    if (['link', 'image'].includes(command)) {
                        const selection = editor.state.selection.main;
                        const label = editor.state.sliceDoc(selection.from, selection.to) || '';
                        void editLink(file, command, selection, label);
                    } else formatFileSelection(editor, command);
                });
                input.title = title;
                input.setAttribute('aria-label', title);
                mdToolbar.append(input);
            }
        }

        function updateToolbar() {
            md.setAttribute('aria-pressed', String(file.mode === 'md'));
            raw.setAttribute('aria-pressed', String(file.mode === 'raw'));
            mdToolbar.hidden = file.mode !== 'md' || !markdown;
            status.textContent = file.saving ? 'Salvando…' : changed(file) ? 'Alterações sem salvar'
                : file.editable ? (file.encoding ? `${file.encoding}${file.newline ? ` · ${file.newline}` : ''}` : 'Salvo') : 'Somente leitura';
            save.disabled = !changed(file) || Boolean(file.saving || file.conflict || file.error);
            const active = [...tabs.querySelectorAll('[data-file]')].find((node) => node.dataset.file === file.path);
            active?.toggleAttribute('data-dirty', changed(file));
            active?.setAttribute('aria-label', `${file.path}${changed(file) ? ' · Alterações sem salvar' : ''}`);
        }

        editing = file;
        editor = attachFileEditor(surface, file, {
            nonce: root.dataset.editorNonce,
            imageUrl: (path) => endpoint(skill, 'asset', { path, inline: '1' }),
            onChange: (text) => {
                file.draft = text;
                updateToolbar();
                if (file.path === 'SKILL.md') {
                    clearTimeout(metadataTimer);
                    metadataTimer = setTimeout(() => { void showMetadata(); }, 175);
                }
            },
            onOpenLink: (link) => { void showLinkActions(file, link); }, onSave: () => { void saveFile(file); },
        });
        renderControls = () => {
            updateToolbar();
            renderProposalNotice(proposal, file);
            showConflictActions(conflict, file);
        };
        updateToolbar();
    }

    async function saveFile(file) {
        if (file.saving || !file.editable || !changed(file) || file.conflict || file.error) return;
        file.saving = true;
        renderControls?.();
        const content = file.draft;
        const input = { path: file.path, content, revision: file.revision };
        try {
            if (file.kind === 'markdown') {
                const prepared = await request('prepare-save', input, { method: 'POST' });
                if (stopped) return;
                const approved = await dialog(root, {
                    title: `Confirmar alterações em ${file.name}`,
                    description: 'Confira o resultado que será gravado na fonte da skill.',
                    body: comparison(file.content, content, 'Versão gravada', 'Resultado'), confirm: 'Confirmar e salvar',
                });
                if (!approved || stopped) return;
                input.resultHash = prepared.resultHash;
            }
            const saved = await request('save', input, { method: 'POST' });
            Object.assign(file, saved, { content: saved.content ?? content });
            if (file.draft === content) file.draft = file.content;
            if (file.path === 'SKILL.md' && !stopped) void showMetadata();
            announce('Arquivo salvo na fonte da skill.', 'success');
        } catch (error) {
            if (error.status === 409 || error.status === 404) {
                try { file.conflict = await request('file', { path: file.path }); }
                catch (readError) { file.error = readError; }
            }
            announce(error.message, 'error');
        } finally {
            file.saving = false;
            if (stopped) return;
            if (editing === file) renderControls?.();
            else renderTabs();
        }
    }

    async function focusLocation(input = new URL(location.href)) {
        const target = input instanceof URL ? input : new URL(input, location.href);
        const version = ++locationVersion;
        const file = target.searchParams.get('file');
        const empty = target.searchParams.get('empty') === '1';
        const defaultFile = empty ? '' : root.dataset.definitionAvailable === '1' ? 'SKILL.md' : '';
        const path = file ?? defaultFile;
        if (reviewPath && path === state.activePath) return;
        if (reviewPath && !await leaveReview()) {
            saveLocation(state.activePath, true);
            return;
        }
        if (stopped || version !== locationVersion) return;
        await activate(path, { history: false, update: true });
    }

    const controller = {
        focusLocation,
        isDirty: () => unsavedReview() || [...state.files.values()].some(changed),
        isReviewDirty: unsavedReview,
        confirmLeave: leaveReview,
        restoreLocation() {
            const url = new URL(location.href);
            url.search = new URLSearchParams({ section: 'skills', skill, ...(state.activePath ? { file: state.activePath } : { empty: '1' }) });
            history.replaceState(null, '', url);
        },
        destroy() {
            stopped = true;
            clearTimeout(metadataTimer);
            unsavedReviewChecks.delete(unsavedReview);
            disconnectEditor();
            tree.destroy();
            stopResize();
            reviewer.destroy();
            root.removeEventListener('keydown', handleRootKey);
            mounts.delete(root);
        },
    };
    mounts.set(root, controller);
    void focusLocation();
    void showMetadata();
    return controller;
}
