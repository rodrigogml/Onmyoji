import { showPortalNotification } from './portal-notifications.js';
import { bindPanelResize } from './panel-resize.js';
import { button, dialog, element, leafName, normalizeLink } from './skills-editor-dom.js';
import { showFileDiffDialog } from './file-diff.js';
import { blockStyleMenu, withEditorIcon } from './skills-editor-tools.js';
import { attachFileEditor, fileBlockStyle, findInFile, formatFileSelection, linkAt, scrollToMarkdownHeading, switchFileEditorMode } from './skills-markdown.js';
import { mountReview } from './skills-review.js';
import { mountFileTree } from './skills-tree.js';
import { mountSkillsEditorViewport } from './skills-editor-viewport.js';
import { changed, definitionPath, hasSkillDrafts, skillRequester, skillsEndpoint, skillWorkspace } from './skills-workspaces.js';

const mounts = new WeakMap();
const unsavedReviewChecks = new Set();
const formatActions = [
    ['bold', 'Negrito', 'bold'], ['italic', 'Itálico', 'italic'], ['strike', 'Tachado', 'strike'], ['code', 'Código em linha', 'inline-code'],
    ['list', 'Lista com marcadores', 'list'], ['numbered', 'Lista numerada', 'list-ordered'], ['task', 'Lista de tarefas', 'list-checks'],
    ['quote', 'Citação', 'quote'], ['fence', 'Bloco de código', 'code-block'], ['table', 'Inserir tabela', 'table'],
    ['link', 'Inserir link', 'link'], ['image', 'Inserir imagem', 'image'],
];

window.addEventListener('beforeunload', (event) => {
    if (!hasSkillDrafts() && ![...unsavedReviewChecks].some((hasEdits) => hasEdits())) return;
    event.preventDefault();
    event.returnValue = '';
});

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

export function mountSkills(root, { onLocationChange = () => {} } = {}) {
    const existing = mounts.get(root);
    if (existing) return existing;
    const skill = root.dataset.skill;
    const request = skillRequester(skill, root.dataset.csrf);
    const workspace = root.querySelector('[data-skills-workspace]');
    const fileLayout = root.querySelector('[data-skills-file-layout]');
    const notices = element('p', 'skills-editor-notice');
    const fileNavigation = element('div', 'skills-file-navigation');
    const editorPanel = element('div', 'skills-document');
    const reviewPanel = element('div', 'skills-document-review');
    const treeHost = root.querySelector('[data-skills-tree]');
    treeHost.id = 'skills-file-tree';
    const state = skillWorkspace(skill);
    let activePath = '';
    let editor;
    let editing;
    let renderControls;
    let disposeBlockStyle;
    let reviewPath;
    let stopped = false;
    let activationVersion = 0;
    let leavePending;
    let acceptedUrl = skillLocation('');

    notices.setAttribute('role', 'status');
    editorPanel.id = 'skills-file-content';
    editorPanel.setAttribute('data-skills-document', '');
    editorPanel.tabIndex = 0;
    reviewPanel.hidden = true;
    const backToFiles = withEditorIcon(element('a', 'skills-file-return'), 'arrow-left', 'Voltar aos arquivos', { visible: true });
    backToFiles.href = `?${new URLSearchParams({ section: 'skills', skill })}`;
    backToFiles.addEventListener('click', (event) => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
        event.preventDefault();
        event.stopPropagation();
        void activate('', { focus: true });
    });
    backToFiles.setAttribute('data-skills-return-to-files', '');
    fileNavigation.append(backToFiles);
    fileNavigation.hidden = true;
    workspace.replaceChildren(fileNavigation, notices, editorPanel, reviewPanel);

    const reviewer = mountReview({
        root: reviewPanel, request, notify: announce,
        onReturn: async () => {
            const path = reviewPath;
            if (!await leaveReview()) return;
            const file = state.files.get(path);
            renderFile();
            await loadFile(file, { force: true });
            editorPanel.focus({ preventScroll: true });
        },
        onChange: ({ path }) => {
            if (stopped) return;
            void tree.refresh();
            return loadFile(state.files.get(path), { force: true });
        },
    });
    const unsavedReview = () => Boolean(reviewPath && (reviewer.isDirty() || reviewer.isBusy()));
    unsavedReviewChecks.add(unsavedReview);
    const tree = mountFileTree(treeHost, {
        label: root.dataset.source || skill, request, announce,
        onOpen: async (path) => {
            const previous = activePath;
            if (!await activate(path, { focus: true }) && !stopped && activePath === previous) tree.focus(previous);
        },
        onMutation: fileTreeChanged,
        hasDirtyPath: (path) => (reviewPath && (reviewPath === path || reviewPath.startsWith(`${path}/`)))
            || [...state.files.values()].some((file) => (file.saving || changed(file)) && (file.path === path || file.path.startsWith(`${path}/`))),
    });
    const stopResize = bindPanelResize({ panel: treeHost, container: fileLayout, property: '--skills-tree-width',
        name: 'skills-tree', label: 'Largura do explorador de arquivos', reserve: 350 });
    const stopViewport = mountSkillsEditorViewport(root, () => {
        if (editor?.hasFocus) editor.dispatch({ scrollIntoView: true });
        const input = document.activeElement;
        if (!reviewPath || !input?.matches('.skills-review-result-input') || !reviewPanel.contains(input)) return;
        const area = reviewPanel.getBoundingClientRect();
        const field = input.getBoundingClientRect();
        if (field.top < area.top || field.bottom > area.bottom) {
            reviewPanel.scrollTop += field.top - area.top - 6;
        }
    });

    function announce(text, kind = 'info') {
        if (stopped) return;
        notices.textContent = text;
        notices.dataset.kind = kind;
        if (kind === 'error' || kind === 'warning' || kind === 'success' && !activePath) {
            showPortalNotification({ text, kind }, { key: `skills:${skill}` });
        }
    }

    window.addEventListener('skills:definition-saved', refreshDefinition);

    function refreshDefinition(event) {
        if (event.detail.skill === skill) void loadFile(state.files.get(definitionPath), { force: true });
    }

    function fileTreeChanged(action, oldPath, data) {
        window.dispatchEvent(new CustomEvent('skills:files-changed'));
        let next = activePath;
        if (action === 'move' || action === 'delete') {
            for (const [path, file] of [...state.files]) {
                if (path !== oldPath && !path.startsWith(`${oldPath}/`)) continue;
                state.files.delete(path);
                if (action === 'move') {
                    const moved = `${data.path}${path.slice(oldPath.length)}`;
                    state.files.set(moved, { path: moved, name: leafName(moved), mode: file.mode });
                    if (activePath === path) next = moved;
                } else if (activePath === path) {
                    next = '';
                }
            }
        }
        if (next !== activePath) void activate(next, { replace: true, focus: true });
    }

    function skillLocation(path, initial = location.href) {
        const url = new URL(initial);
        if (url.searchParams.get('section') !== 'skills' || url.searchParams.get('skill') !== skill) {
            url.search = new URLSearchParams({ section: 'skills', skill });
        }
        url.searchParams.delete('empty');
        if (!path || url.searchParams.get('file') !== path) url.searchParams.delete('mode');
        if (path) {
            url.searchParams.set('file', path);
        } else {
            url.searchParams.delete('file');
        }
        return url;
    }

    function saveLocation(path, replace = false) {
        acceptedUrl = skillLocation(path);
        if (acceptedUrl.href !== location.href) {
            history[replace ? 'replaceState' : 'pushState'](null, '', acceptedUrl);
            onLocationChange();
        }
    }

    async function leaveReview() {
        if (!reviewPath) return true;
        if (reviewer.isBusy()) {
            announce('Aguarde a operação da revisão antes de sair.', 'warning');
            return false;
        }
        if (reviewer.isDirty() && !await dialog(root, {
            title: 'Sair da revisão', description: 'As decisões e edições ainda não salvas serão descartadas.',
            confirm: 'Sair da revisão', danger: true, keyboardAware: true,
        })) return false;
        reviewPath = undefined;
        reviewer.reset();
        reviewPanel.hidden = true;
        fileLayout.removeAttribute('data-skills-review-open');
        fileNavigation.hidden = !activePath;
        return true;
    }

    async function confirmCurrentFile() {
        if (reviewPath) return leaveReview();
        const file = state.files.get(activePath);
        if (file?.saving) {
            announce('Aguarde o salvamento do arquivo antes de sair.', 'warning');
            return false;
        }
        if (!changed(file)) return true;
        const canSave = file.editable && !file.conflict && !file.error;
        const suffix = canSave ? '' : ' Resolva a pendência no editor para poder salvar.';
        const choice = await dialog(root, { title: 'Alterações sem salvar', description: `Você tem alterações em ${file.path}.${suffix}`,
            confirm: 'Salvar', discard: true, confirmDisabled: !canSave, keyboardAware: true });
        if (!choice || stopped || state.files.get(activePath) !== file) return false;
        if (choice !== 'discard') return saveFile(file);
        if (editing === file) disconnectEditor();
        if (file.conflict) Object.assign(file, file.conflict);
        Object.assign(file, { draft: file.content || '', editorState: undefined, conflict: undefined });
        renderFile();
        return true;
    }

    function confirmLeave() {
        leavePending ??= confirmCurrentFile().finally(() => { leavePending = undefined; });
        return leavePending;
    }

    async function activate(path, { history = true, replace = false, focus = false, anchor = '', update = false, raw = false } = {}) {
        const version = ++activationVersion;
        if (stopped) return false;
        const previous = activePath;
        const switching = path !== activePath;
        if (switching && !await confirmLeave()) return false;
        if (stopped || version !== activationVersion) return false;
        if (switching) {
            disconnectEditor();
            state.files.delete(previous);
        }
        activePath = path;
        if (reviewPath) return true;
        if (history) saveLocation(path, replace);
        fileLayout.toggleAttribute('data-skills-file-open', Boolean(path));
        fileNavigation.hidden = !path;
        if (!path) {
            renderFile();
            if (focus) tree.focus(previous);
            return true;
        }
        let file = state.files.get(path);
        if (!file) {
            file = { path, name: leafName(path) };
            state.files.set(path, file);
        }
        if (raw) file.mode = 'raw';
        if (editing !== file) renderFile();
        void tree.selectFile(path);
        await loadFile(file, { force: update });
        if (stopped || version !== activationVersion || activePath !== file.path) return false;
        if (history && path !== file.path) saveLocation(file.path, true);
        if (file.loaded && editing !== file) renderFile();
        if (raw && editor) {
            switchFileEditorMode(editor, file, 'raw');
            renderControls?.();
        }
        if (anchor && editor && !scrollToMarkdownHeading(editor, anchor)) announce(`O destino “${anchor}” não aparece neste arquivo.`, 'warning');
        else if (focus && editor && matchMedia('(width > 820px)').matches) editor.focus();
        else if (focus) editorPanel.focus({ preventScroll: true });
        return true;
    }

    async function loadFile(file, { force = false } = {}) {
        if (!file || file.saving || (!force && file.loaded)) return;
        if (file.fetching) return file.fetching;
        file.error = undefined;
        const task = request('file', { path: file.path }).then((data) => {
            if (state.files.get(file.path) !== file) return;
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
                if (!stopped && activePath === previousPath) {
                    activePath = data.path;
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
            if (activePath === file.path && state.files.get(file.path) === file && !reviewPath) {
                if (file === editing && !file.error) renderControls?.();
                else renderFile();
            }
        });
        file.fetching = task;
        return task;
    }

    function disconnectEditor() {
        if (!editor) return;
        disposeBlockStyle?.();
        disposeBlockStyle = undefined;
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
        disconnectEditor();
        fileNavigation.hidden = true;
        fileLayout.setAttribute('data-skills-review-open', '');
        editorPanel.replaceChildren(reviewPanel);
        reviewPanel.hidden = false;
        void reviewer.open({ path: file.path, proposal: path });
    }

    function renderProposalNotice(container, file) {
        container.replaceChildren();
        container.hidden = !file.proposals?.length && !(file.kind === 'proposal' && file.original);
        if (container.hidden) return;
        if (file.kind === 'proposal') {
            container.append(element('p', '', 'Proposta pendente.'), button('Revisar proposta', async () => {
                if (!await activate(file.original, { focus: true })) return;
                const original = state.files.get(file.original);
                if (original?.loaded && !original.error) openProposal(original, file.path);
            }), button('Abrir original', () => { void activate(file.original, { focus: true }); }));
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
        renderFile();
    }

    function showConflictActions(panel, file) {
        panel.replaceChildren();
        panel.hidden = !file.conflict && !(file.error && changed(file));
        if (panel.hidden) return;
        panel.append(element('p', '', file.conflict ? 'O arquivo foi alterado fora do editor. Seu rascunho está preservado.' : file.error.message));
        if (file.conflict) {
            panel.append(button('Comparar versões', async () => {
                try {
                    const confirmed = await showFileDiffDialog(root, {
                        title: 'Comparar com a versão atual',
                        description: 'Use a revisão atual como base para continuar com seu rascunho. Confira e salve o texto resultante quando estiver pronto.',
                        original: file.conflict.content || '', proposed: file.draft, left: 'Versão atual', right: 'Seu rascunho',
                        confirm: 'Usar revisão atual como base',
                    });
                    if (confirmed) applyRemote(file, true);
                } catch (error) {
                    announce(error.message, 'error');
                }
            }), button('Recarregar versão atual', async () => {
                if (await dialog(root, { title: 'Recarregar arquivo', description: 'Descartar o rascunho e abrir a versão atual?',
                    confirm: 'Descartar rascunho', danger: true })) applyRemote(file, false);
            }));
        }
        panel.append(button('Baixar rascunho', () => activateDownload(file.draft, file.name)));
    }

    function renderFile() {
        if (stopped || reviewPath) return;
        disconnectEditor();
        const file = state.files.get(activePath);
        fileNavigation.replaceChildren(backToFiles);
        editorPanel.replaceChildren();
        editorPanel.toggleAttribute('data-dirty', changed(file));
        if (!file) {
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
        const path = element('h3', 'skills-document-path', file.path);
        path.title = file.path;
        const actions = element('div', 'skills-document-actions');
        const status = element('span', 'skills-document-meta');
        status.setAttribute('role', 'status');
        const download = withEditorIcon(element('a', 'skills-tool-button'), 'download', 'Baixar');
        download.href = skillsEndpoint(skill, 'asset', { path: file.path, download: '1' });
        download.setAttribute('download', file.name);
        actions.append(status, download);
        header.append(path, actions);
        fileNavigation.append(header);
        const proposal = element('div', 'skills-document-banner');
        const conflict = element('div', 'skills-document-banner skills-file-conflict');
        editorPanel.append(proposal, conflict);
        renderProposalNotice(proposal, file);
        showConflictActions(conflict, file);
        if (typeof file.content !== 'string') {
            if (file.kind === 'image') {
                const image = element('img', 'skills-asset-preview');
                image.alt = file.name;
                image.src = skillsEndpoint(skill, 'asset', { path: file.path, inline: '1' });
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
        const save = withEditorIcon(button('Salvar arquivo', () => { void saveFile(file); }, { primary: true }),
            'save', 'Salvar arquivo', { shortcuts: 'Control+S Meta+S' });
        if (file.editable) actions.append(save);
        editorPanel.append(toolbar, mdToolbar, surface);
        const selectMode = (mode) => {
            switchFileEditorMode(editor, file, mode);
            if (mode !== 'raw') {
                const url = new URL(location.href);
                if (url.searchParams.has('mode')) {
                    url.searchParams.delete('mode');
                    history.replaceState(null, '', url);
                    acceptedUrl = url;
                    onLocationChange();
                }
            }
            updateToolbar();
            editor.focus();
        };
        const md = withEditorIcon(button('MD', () => selectMode('md')), 'markdown', 'MD',
            { visible: true, description: 'Editar Markdown visual (MD)' });
        const raw = withEditorIcon(button('Raw', () => selectMode('raw')), 'code', 'Raw',
            { visible: true, description: 'Editar fonte do arquivo (Raw)' });
        modes.role = 'group';
        modes.setAttribute('aria-label', 'Modo de edição');
        modes.append(md, raw);
        if (markdown) toolbar.append(modes);
        toolbar.append(withEditorIcon(button('Buscar no arquivo', () => findInFile(editor)), 'search', 'Buscar no arquivo',
            { shortcuts: 'Control+F Meta+F' }));
        mdToolbar.setAttribute('role', 'group');
        mdToolbar.setAttribute('aria-label', 'Formatação Markdown');
        if (markdown && file.editable) {
            const menu = blockStyleMenu(() => fileBlockStyle(editor), (level) => formatFileSelection(editor, 'heading', level));
            disposeBlockStyle = menu.dispose;
            mdToolbar.append(menu.element);
            for (const [command, label, icon] of formatActions) {
                const input = button(label, () => {
                    if (['link', 'image'].includes(command)) {
                        const selection = editor.state.selection.main;
                        const label = editor.state.sliceDoc(selection.from, selection.to) || '';
                        void editLink(file, command, selection, label);
                    } else formatFileSelection(editor, command);
                });
                const shortcuts = command === 'bold' ? 'Control+B Meta+B' : command === 'italic' ? 'Control+I Meta+I' : undefined;
                mdToolbar.append(withEditorIcon(input, icon, label, { shortcuts }));
            }
        }
        if (markdown) mdToolbar.append(withEditorIcon(button('Ações do link', () => { void showLinkActions(file, linkAt(editor)); }),
            'link-actions', 'Ações do link', { shortcuts: 'Control+Enter Meta+Enter' }));

        function updateToolbar() {
            md.setAttribute('aria-pressed', String(file.mode === 'md'));
            raw.setAttribute('aria-pressed', String(file.mode === 'raw'));
            mdToolbar.hidden = file.mode !== 'md' || !markdown;
            status.textContent = file.saving ? 'Salvando…' : changed(file) ? 'Alterações sem salvar'
                : file.editable ? (file.encoding ? `${file.encoding}${file.newline ? ` · ${file.newline}` : ''}` : 'Salvo') : 'Somente leitura';
            save.disabled = !changed(file) || Boolean(file.saving || file.conflict || file.error);
            editorPanel.toggleAttribute('data-dirty', changed(file));
        }

        editing = file;
        editor = attachFileEditor(surface, file, {
            nonce: root.dataset.editorNonce,
            imageUrl: (path) => skillsEndpoint(skill, 'asset', { path, inline: '1' }),
            onChange: (text) => {
                file.draft = text;
                updateToolbar();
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
        if (!changed(file)) return true;
        if (file.saving || !file.editable || file.conflict || file.error) return false;
        file.saving = true;
        renderControls?.();
        const draft = file.draft;
        const input = { path: file.path, content: draft, revision: file.revision };
        const post = { method: 'POST' };
        let writesChanges = true;
        try {
            if (file.kind === 'markdown') {
                let prepared = await request('prepare-save', input, post);
                if (stopped) return false;
                const approved = await showFileDiffDialog(root, {
                    title: `Confirmar alterações em ${file.name}`,
                    description: 'Confira o resultado que será gravado na fonte da skill.',
                    original: file.content, proposed: draft, chunks: prepared.chunks, left: 'Versão gravada', right: 'Rascunho',
                    selectable: true,
                    confirm: 'Confirmar e salvar',
                });
                if (!approved || stopped) return false;
                if (typeof approved.content !== 'string') throw new Error('Não foi possível identificar o resultado confirmado.');
                if (approved.content !== draft) {
                    input.content = approved.content;
                    prepared = await request('prepare-save', input, post);
                    if (stopped) return false;
                }
                input.resultHash = prepared.resultHash;
                writesChanges = prepared.changed;
            }
            const saved = await request('save', input, post);
            Object.assign(file, saved, { content: saved.content ?? input.content });
            if (file.draft === draft && file.content !== draft) {
                if (editing === file && editor) {
                    const anchor = Math.min(editor.state.selection.main.head, file.content.length);
                    editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: file.content },
                        selection: { anchor }, userEvent: 'input.skills-confirmed-save' });
                } else {
                    file.draft = file.content;
                    file.editorState = undefined;
                }
            }
            announce(writesChanges ? 'Arquivo salvo na fonte da skill.' : 'A fonte já contém o resultado confirmado.', 'success');
            return !changed(file);
        } catch (error) {
            if (error.status === 409 || error.status === 404) {
                try { file.conflict = await request('file', { path: file.path }); }
                catch (readError) { file.error = readError; }
            }
            announce(error.message, 'error');
            return false;
        } finally {
            file.saving = false;
            if (!stopped && editing === file) renderControls?.();
        }
    }

    async function focusLocation(input = new URL(location.href)) {
        const target = input instanceof URL ? input : new URL(input, location.href);
        const path = target.searchParams.get('file') || '';
        const accepted = await activate(path, { history: false, update: true, raw: target.searchParams.get('mode') === 'raw' });
        if (accepted) acceptedUrl = target;
        return accepted;
    }

    const controller = {
        focusLocation,
        isDirty: () => unsavedReview() || Boolean(state.files.get(activePath)?.saving) || changed(state.files.get(activePath)),
        isReviewDirty: unsavedReview,
        confirmLeave,
        restoreLocation() {
            if (location.href !== acceptedUrl.href) {
                history.replaceState(null, '', acceptedUrl);
                onLocationChange();
            }
        },
        destroy() {
            stopped = true;
            for (const modal of root.querySelectorAll('dialog.skills-editor-dialog[open]')) modal.close();
            unsavedReviewChecks.delete(unsavedReview);
            disconnectEditor();
            const file = state.files.get(activePath);
            if (!changed(file) && !file?.saving) state.files.delete(activePath);
            tree.destroy();
            stopResize();
            stopViewport();
            reviewer.destroy();
            window.removeEventListener('skills:definition-saved', refreshDefinition);
            mounts.delete(root);
        },
    };
    mounts.set(root, controller);
    renderFile();
    void focusLocation();
    return controller;
}
