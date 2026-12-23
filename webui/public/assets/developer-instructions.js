import { button, dialog, element, leafName, normalizeLink } from './skills-editor-dom.js';

const section = 'developer-instructions';
const channels = { web: 'Web', telegram: 'Telegram', console: 'Console Onmyōji', event: 'Notificações' };

export function mountDeveloperInstructions(root, nonce) {
    const lifetime = new AbortController();
    const { signal } = lifetime;
    const status = root.querySelector('[data-instructions-status]');
    const showStatus = (text = '', kind = '') => {
        status.textContent = text;
        status.dataset.kind = kind;
    };
    const request = async (action, fields = {}, options = {}) => {
        const post = action === 'save';
        const query = new URLSearchParams({ section, api: action, ...(post ? {} : fields) });
        const response = await fetch(`?${query}`, { signal, cache: 'no-store', ...options, method: post ? 'POST' : 'GET',
            headers: { Accept: 'application/json', ...(post ? { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf } : {}) },
            body: post ? JSON.stringify(fields) : undefined });
        const reply = await response.json();
        if (!response.ok || !reply.ok) {
            throw Object.assign(new Error(reply.error?.message || 'Não foi possível carregar as instruções.'), { code: reply.error?.code });
        }
        return reply.data;
    };
    const context = { root, signal, request, showStatus };
    const controller = root.dataset.file ? mountEditor(context, nonce) : mountComposition(context);
    return { ...controller, destroy() { lifetime.abort(); controller.destroy?.(); } };
}

function mountComposition({ root, signal, request, showStatus }) {
    const form = root.querySelector('[data-instructions-scope]');
    const controls = form.elements;
    const steps = root.querySelector('[data-instructions-steps]');
    const recovery = root.querySelector('[data-instructions-recovery]');
    const body = steps.querySelector('tbody');
    const preview = root.querySelector('[data-instructions-preview]');
    const modal = root.querySelector('.instructions-dialog');
    const raw = modal.querySelector('[data-instructions-raw]');
    const copy = modal.querySelector('[data-instructions-copy]');
    const copyStatus = modal.querySelector('[data-instructions-copy-status]');
    const jump = modal.querySelector('[data-instructions-jump]');
    const navigatorSelect = jump.querySelector('select');
    const checks = modal.querySelector('[data-instructions-checks]');
    const url = new URL(location.href);
    let scope = Object.fromEntries(['channel', 'project', 'conversation', 'query', 'scenario', 'participant']
        .map((key) => [key, url.searchParams.get(key) || '']));
    if (!Object.hasOwn(channels, scope.channel)) scope.channel = 'web';
    let data;
    let pending;
    let sequence = 0;
    let text = '';
    let modalOpener;

    function updateScenario() {
        const choices = [...controls.scenario.options];
        for (const option of choices) option.hidden = option.dataset.channel !== scope.channel;
        if (!choices.some((option) => !option.hidden && option.value === scope.scenario)) {
            scope.scenario = choices.find((option) => !option.hidden)?.value || '';
        }
        controls.scenario.value = scope.scenario;
        root.querySelector('[data-instructions-field="scenario"]').hidden = !scope.scenario;
    }

    function options(name, rows, placeholder, show = true) {
        const select = controls[name];
        select.replaceChildren(new Option(placeholder, ''), ...rows.map((row) => new Option(row.title, row.id)));
        select.value = scope[name] || '';
        root.querySelector(`[data-instructions-field="${name}"]`).hidden = !show;
    }

    function compositionUrl(file) {
        const query = new URLSearchParams({ section });
        for (const [key, value] of Object.entries(scope)) if (value) query.set(key, value);
        if (file) query.set('file', file);
        return `?${query}`;
    }

    function open(block, opener) {
        modalOpener = opener;
        modal.querySelector('#instructions-dialog-title').textContent = block?.title || 'Developer Instructions';
        const selected = ['project', 'conversation', 'scenario']
            .filter((key) => scope[key]).map((key) => controls[key].selectedOptions[0]?.textContent);
        modal.querySelector('[data-instructions-dialog-detail]').textContent = block
            ? [block.condition, block.reason].filter(Boolean).join(' ')
            : [channels[scope.channel], ...selected, data.notice,
                data.redacted ? 'Dados operacionais sensíveis aparecem como [oculto].' : ''].filter(Boolean).join(' · ');
        text = block ? block.text : data.text;
        copy.disabled = text === null;
        copyStatus.textContent = '';
        checks.replaceChildren(...(block?.checks || []).map(([label, active, condition]) => {
            const item = element('li');
            item.append(element('strong', '', `${label} · ${active ? 'Incluído' : 'Indisponível'}`), element('span', 'catalog-row-detail', condition));
            return item;
        }));
        checks.hidden = checks.childElementCount === 0;
        jump.hidden = Boolean(block);
        raw.hidden = text === null;
        raw.replaceChildren();
        navigatorSelect.replaceChildren(new Option('Início da composição', ''));
        if (block) raw.textContent = text;
        else {
            let position = 0;
            for (const [index, step] of data.blocks.filter((item) => item.text !== null).entries()) {
                const start = text.indexOf(step.text, position);
                if (start < 0) continue;
                const target = element('span', '', step.text);
                target.dataset.step = step.id;
                raw.append(text.slice(position, start), target);
                navigatorSelect.add(new Option(`${index + 1}. ${step.title}`, step.id));
                position = start + step.text.length;
            }
            raw.append(text.slice(position));
        }
        modal.showModal();
        modal.querySelector('.portal-dialog-body').scrollTop = 0;
        modal.querySelector('#instructions-dialog-title').focus({ preventScroll: true });
    }

    function render(result) {
        data = result;
        scope.project = result.project ?? '';
        options('project', result.projects || [], 'Sem projeto selecionado', Boolean(result.projects?.length));
        options('participant', result.participants || [], 'Shikigami da instância',
            scope.channel === 'web' && Boolean(result.participants?.length));
        options('conversation', result.conversations || [], 'Sem conversa selecionada', Boolean(result.conversations?.length));
        root.querySelector('[data-instructions-field="query"]').hidden = !(scope.channel === 'web' && (result.more || scope.query));
        controls.query.value = scope.query;
        let number = 0;
        body.replaceChildren(...result.blocks.map((block) => {
            const included = block.text !== null;
            const row = element('tr');
            row.setAttribute('role', 'row');
            const order = element('td', '', included ? String(++number) : '—');
            const title = element('th', '', block.title);
            title.scope = 'row';
            title.setAttribute('role', 'rowheader');
            title.append(element('span', 'catalog-row-detail', block.source));
            const state = element('td', '', included ? 'Incluído' : 'Omitido');
            if (block.reason) state.append(element('span', 'catalog-row-detail', block.reason));
            const actions = element('td');
            const toolbar = element('div', 'instructions-toolbar');
            const details = element('button', 'primary-button secondary-button', 'Ver detalhes');
            details.type = 'button';
            details.setAttribute('aria-label', `Ver detalhes de ${block.title}`);
            details.addEventListener('click', () => open(block, details), { signal });
            toolbar.append(details);
            if (block.file) {
                const link = element('a', 'primary-button secondary-button', block.missing_file ? 'Criar arquivo' : 'Editar Markdown');
                link.href = compositionUrl(block.id);
                toolbar.append(link);
            } else if ((block.id === 'project' && scope.project) || (block.id === 'conversation' && scope.conversation)) {
                const link = element('a', 'primary-button secondary-button', block.id === 'project' ? 'Abrir projetos' : 'Abrir conversa');
                link.href = block.id === 'project' ? '?section=projetos' : `?section=conversas&conversation=${encodeURIComponent(scope.conversation)}`;
                toolbar.append(link);
            }
            actions.append(toolbar);
            for (const cell of [order, state, actions]) cell.setAttribute('role', 'cell');
            row.append(order, title, state, actions);
            return row;
        }));
        preview.disabled = false;
        steps.hidden = false;
        recovery.hidden = true;
        showStatus([result.notice, result.revision ? `${result.bytes.toLocaleString('pt-BR')} bytes · revisão ${result.revision.slice(0, 12)}` : '', result.more ? 'Busque pelo título para localizar outras conversas.' : ''].filter(Boolean).join(' '));
        history.replaceState(history.state, '', compositionUrl());
    }

    async function load() {
        pending?.abort();
        pending = new AbortController();
        const current = ++sequence;
        preview.disabled = true;
        steps.hidden = true;
        recovery.hidden = true;
        showStatus('Carregando composição…');
        const fields = Object.fromEntries(Object.entries(scope).filter(([, value]) => value));
        try {
            const result = await request('preview', fields, { signal: pending.signal });
            if (!signal.aborted && sequence === current) render(result);
        } catch (error) {
            if (signal.aborted || sequence !== current) return;
            recovery.hidden = false;
            showStatus(error.message, 'error');
        }
    }

    function clearContext() {
        scope = { channel: controls.channel.value, project: '', conversation: '', query: '', scenario: '' };
        for (const name of ['project', 'conversation', 'query', 'participant']) root.querySelector(`[data-instructions-field="${name}"]`).hidden = true;
        controls.query.value = '';
        updateScenario();
    }

    controls.channel.value = scope.channel;
    updateScenario();
    form.addEventListener('change', ({ target }) => {
        if (target.name === 'query') return;
        if (target.name === 'channel') clearContext();
        else {
            scope[target.name] = target.value;
            if (target.name === 'project') Object.assign(scope, { conversation: '', query: '' });
            if (['project', 'conversation'].includes(target.name) && scope.participant?.startsWith('project:')) {
                scope.participant = '';
            }
        }
        void load();
    }, { signal });
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const query = controls.query.value.trim();
        if (scope.channel === 'web' && !controls.query.closest('[hidden]') && scope.query !== query) {
            Object.assign(scope, { query, conversation: '' });
        }
        void load();
    }, { signal });
    preview.addEventListener('click', () => open(null, preview), { signal });
    modal.addEventListener('close', () => modalOpener?.focus(), { signal });
    navigatorSelect.addEventListener('change', () => {
        const selected = [...raw.children].find((child) => child.dataset.step === navigatorSelect.value);
        (selected || raw).scrollIntoView({ block: 'start' });
    }, { signal });
    copy.addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(text);
            copyStatus.textContent = 'Texto copiado.';
        } catch {
            const range = document.createRange();
            range.selectNodeContents(raw);
            const selection = document.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            copyStatus.textContent = 'Texto selecionado. Use o comando de copiar do navegador.';
        }
    }, { signal });
    void load();
    return { isDirty: () => false, destroy() { pending?.abort(); } };
}

function mountEditor({ root, signal, request, showStatus }, nonce) {
    const surface = root.querySelector('[data-instructions-editor]');
    const modes = root.querySelector('.skills-editor-modes');
    const format = root.querySelector('[data-instructions-format]');
    const save = root.querySelector('[data-instructions-save]');
    const reload = root.querySelector('[data-instructions-reload]');
    const id = root.dataset.file;
    let file;
    let editor;
    let styleMenu;
    let saving = false;
    let stale = false;

    const changed = () => Boolean(file && file.draft !== file.text);
    const confirmLeave = () => !saving && (!changed() || dialog(root, {
        title: 'Descartar alterações?', description: 'O rascunho deste arquivo tem alterações sem salvar.',
        confirm: 'Descartar', discard: true, danger: true,
    }));

    function updateSave() {
        save.disabled = !file || saving || stale || (file.exists && !changed());
    }

    async function saveFile() {
        if (save.disabled) return;
        saving = true;
        updateSave();
        try {
            const { showFileDiffDialog } = await import('./file-diff.js');
            const draft = file.draft;
            const approved = await showFileDiffDialog(root, {
                original: file.exists ? file.text : '', proposed: draft,
                title: `Confirmar alterações em ${file.name}`, left: 'Versão gravada', right: 'Rascunho',
                description: file.base ? 'A gravação altera a fonte versionada da base Onmyōji neste checkout.' : 'A gravação atualiza as instruções particulares da instância.',
                confirm: 'Confirmar e salvar',
            });
            if (!approved || signal.aborted) return;
            showStatus('Salvando arquivo…');
            const stored = await request('save', { file: id, revision: file.revision, text: draft });
            Object.assign(file, stored);
            showStatus(changed() ? 'Arquivo salvo. Há alterações novas no editor.' : 'Arquivo salvo. A próxima composição usa a nova versão.', 'success');
        } catch (error) {
            if (signal.aborted) return;
            stale = error.code === 'stale_revision';
            reload.hidden = !stale;
            showStatus(error.message, 'error');
        } finally {
            saving = false;
            updateSave();
        }
    }

    async function load() {
        showStatus('Carregando arquivo…');
        reload.hidden = true;
        try {
            const [data, markdown, tools] = await Promise.all([
                request('file', { file: id }), import('./skills-markdown.js'), import('./skills-editor-tools.js'),
            ]);
            if (signal.aborted) return;
            styleMenu?.dispose();
            editor?.destroy();
            file = { ...data, name: leafName(data.path), kind: 'markdown', editable: true, mode: 'md', draft: data.text };
            stale = false;
            root.querySelector('[data-instructions-path]').textContent = `${file.path} · ${file.base ? 'Base Onmyōji' : 'Instância Shikigami'}`;
            editor = markdown.attachFileEditor(surface, file, {
                nonce, onSave: () => void saveFile(), onChange: (value) => {
                    file.draft = value;
                    if (!stale && !saving) showStatus(changed() ? 'Alterações sem salvar' : '');
                    updateSave();
                }, onOpenLink: (link) => {
                    const target = normalizeLink(file.path, link.url);
                    if (target?.external) window.open(target.external, '_blank', 'noopener,noreferrer');
                    else if (target?.path === file.path && target.anchor) markdown.scrollToMarkdownHeading(editor, target.anchor);
                },
            });
            const currentEditor = editor;
            styleMenu = tools.blockStyleMenu(() => markdown.fileBlockStyle(editor), (level) => markdown.formatFileSelection(editor, 'heading', level));
            format.replaceChildren(styleMenu.element);
            for (const [command, label, icon] of markdown.formatActions) {
                const apply = async () => {
                    const isCurrent = () => !signal.aborted && editor === currentEditor;
                    if (command === 'link' || command === 'image') {
                        const selection = editor.state.selection.main;
                        const text = editor.state.sliceDoc(selection.from, selection.to);
                        const value = await tools.askMarkdownLink(root, command, text);
                        if (value && isCurrent()) markdown.formatFileSelection(editor, command, value, selection);
                    } else {
                        await tools.applyMarkdownAction(root, editor, command, isCurrent);
                    }
                };
                format.append(tools.withEditorIcon(button(label, () => void apply()), icon, label));
            }
            modes.hidden = format.hidden = false;
            for (const control of modes.querySelectorAll('[data-instructions-mode]')) {
                control.setAttribute('aria-pressed', String(control.dataset.instructionsMode === 'md'));
                control.onclick = () => {
                    markdown.switchFileEditorMode(editor, file, control.dataset.instructionsMode);
                    format.hidden = file.mode !== 'md';
                    for (const option of modes.querySelectorAll('[data-instructions-mode]')) {
                        option.setAttribute('aria-pressed', String(option === control));
                    }
                    editor.focus();
                };
            }
            modes.querySelector('[data-instructions-find]').onclick = () => markdown.findInFile(editor);
            showStatus(data.exists ? '' : 'Arquivo ausente. Salve para criar esta fonte.');
            updateSave();
        } catch (error) {
            if (!signal.aborted) {
                reload.hidden = false;
                showStatus(error.message, 'error');
            }
        }
    }

    save.addEventListener('click', () => void saveFile(), { signal });
    reload.addEventListener('click', async () => { if (await confirmLeave()) void load(); }, { signal });
    window.addEventListener('beforeunload', (event) => {
        if (changed() || saving) { event.preventDefault(); event.returnValue = ''; }
    }, { signal });
    void load();
    return { isDirty: () => saving || changed(), confirmLeave, destroy() { styleMenu?.dispose(); editor?.destroy(); } };
}
