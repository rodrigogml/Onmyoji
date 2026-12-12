const states = {
    open: 'Aberta', scheduled: 'Agendada', pending: 'Na fila', running: 'Em execução',
    waiting: 'Aguardando o usuário', finished: 'Finalizada', failed: 'Falhou', uncertain: 'Resultado incerto',
};
const responsible = { user: 'Usuário', agent: 'Agente' };
const dayFormat = new Intl.DateTimeFormat('pt-BR', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' });
const fullDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'full', timeZone: 'UTC' });
const compactDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeZone: 'UTC' });
const audioLimit = 5 * 1024 * 1024;

function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value != null) node.textContent = value;
    if (className) node.className = className;
    return node;
}

function button(label, handler) {
    const node = element('button', label);
    node.type = 'button';
    node.addEventListener('click', handler);
    return node;
}

function options(select, choices, placeholder) {
    const selected = [...select.selectedOptions].map(({ value }) => value);
    select.replaceChildren(...(placeholder == null ? [] : [new Option(placeholder, '')]),
        ...choices.map(([value, label]) => new Option(label, value)));
    for (const entry of select.options) entry.selected = selected.includes(entry.value);
    if (!select.multiple && select.selectedIndex < 0) select.selectedIndex = 0;
}

function shiftDay(value, count) {
    const date = new Date(value);
    date.setUTCDate(date.getUTCDate() + count);
    return date.toISOString().slice(0, 10);
}

function requestId() {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    return [...bytes].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

function installDictation(root, request, quick, feedback) {
    const control = root.querySelector('[data-tasks-dictation]');
    function label(value, recording = false) {
        control.setAttribute('aria-label', value);
        control.setAttribute('aria-pressed', String(recording));
        control.title = value;
    }
    const formats = [['audio/webm;codecs=opus', 'webm'], ['audio/ogg;codecs=opus', 'ogg'], ['audio/mp4', 'm4a']];
    const format = window.MediaRecorder && navigator.mediaDevices?.getUserMedia
        && formats.find(([mime]) => MediaRecorder.isTypeSupported(mime));
    let capture;
    let preparing = false;
    if (!format) {
        control.disabled = true;
        label('Ditado indisponível neste navegador');
    }
    control.addEventListener('click', async () => {
        if (capture) {
            capture.stop();
            return;
        }
        if (preparing) return;
        preparing = true;
        control.disabled = true;
        let stream;
        try {
            stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            if (!root.isConnected) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            const recorded = [];
            const recorder = new MediaRecorder(stream, { mimeType: format[0], audioBitsPerSecond: 64000 });
            const timeout = setTimeout(() => recorder.state === 'recording' && recorder.stop(), 45000);
            let size = 0;
            recorder.addEventListener('dataavailable', ({ data }) => {
                size += data.size;
                if (size <= audioLimit) recorded.push(data);
                else if (recorder.state === 'recording') recorder.stop();
            });
            recorder.addEventListener('error', () => {
                stream.getTracks().forEach((track) => track.stop());
                feedback('Não foi possível gravar o ditado.');
            });
            recorder.addEventListener('stop', async () => {
                capture = undefined;
                clearTimeout(timeout);
                stream.getTracks().forEach((track) => track.stop());
                if (!root.isConnected) return;
                control.disabled = true;
                label('Transcrevendo…');
                try {
                    if (!size || size > audioLimit) throw new Error('Grave um trecho mais curto para ditar a tarefa.');
                    const query = new URLSearchParams({ format: format[1] });
                    const data = await request('/dictation?' + query, 'POST', new Blob(recorded));
                    quick.value = [quick.value.trim(), data.text].filter(Boolean).join(' ').slice(0, quick.maxLength);
                    quick.focus();
                    feedback('Confira o texto transcrito e revise a tarefa.');
                } catch (error) {
                    feedback(error.message);
                } finally {
                    label('Iniciar ditado');
                    control.disabled = false;
                }
            });
            recorder.start(250);
            capture = recorder;
            label('Parar ditado', true);
            control.disabled = false;
        } catch {
            stream?.getTracks().forEach((track) => track.stop());
            control.disabled = false;
            feedback('Não foi possível acessar o microfone.');
        } finally {
            preparing = false;
        }
    });
    document.addEventListener('portal:section', () => {
        if (!root.isConnected && capture?.state === 'recording') capture.stop();
    });
}

export function initializeTasksPage(root) {
    const find = (name) => root.querySelector('[data-tasks-' + name + ']');
    const dialog = (name) => root.querySelector('[data-tasks-dialog="' + name + '"]');
    const editor = find('editor');
    const field = (name) => editor.elements.namedItem(name);
    const quickForm = find('quick');
    const quick = quickForm.elements.quick;
    const suggestions = root.querySelector('#tasks-quick-options');
    const priorityTool = find('quick-priority');
    const folderTool = find('quick-folder');
    const folderMenu = find('quick-folders');
    const formAction = find('action-form');
    const strip = find('dates');
    const list = find('items');
    const filters = [...root.querySelectorAll('[data-tasks-filter]')];
    const viewButtons = [...root.querySelectorAll('[data-tasks-view]')];
    const feedback = (value) => { find('feedback').textContent = value; };
    let data;
    let view = 'period';
    let folder;
    let anchor;
    let end;
    let first;
    let last;
    let extension;
    let openTask;
    let editing;
    let editorRecurrence;
    let editorDate;
    let editorTime;
    let fromQuick = false;
    let quickPriority;
    let quickFolder;
    let newTags = [];
    let editRequest;
    let confirmAction;
    let refreshing = false;
    let pressTimer;
    let pressed;

    async function request(path = '', method = 'GET', body = undefined) {
        const headers = { Accept: 'application/json' };
        if (method !== 'GET') headers['X-CSRF-Token'] = root.dataset.csrf;
        if (body !== undefined) headers['Content-Type'] = body instanceof Blob ? 'application/octet-stream' : 'application/json';
        const response = await fetch('/api/tasks' + path, {
            method, headers, body: body === undefined || body instanceof Blob ? body : JSON.stringify(body), cache: 'no-store',
        });
        const result = await response.json().catch(() => ({}));
        if (response.ok) return result;
        const fallback = {
            401: 'Volte a entrar no painel para acessar Tarefas.', 403: 'Atualize a página para renovar sua sessão.',
            409: 'Os dados mudaram. Atualize a lista e tente novamente.', 503: 'O serviço de Tarefas está indisponível.',
        };
        throw new Error(result.error?.message || fallback[response.status] || 'Não foi possível concluir a operação.');
    }

    function selectDay(day, extend = false, focus = false) {
        if (!extend) anchor = day;
        end = day;
        find('range').hidden = true;
        extension = undefined;
        paintDates(focus ? day : undefined);
        renderList();
    }

    function offerExtension(day) {
        extension = day;
        find('range').hidden = false;
        find('extend').focus({ preventScroll: true });
    }

    function paintDates(focus) {
        const [start, finish] = [anchor, end].sort();
        const offset = strip.scrollLeft;
        const entries = [];
        for (let day = first; day <= last; day = shiftDay(day, 1)) {
            const date = day;
            const entry = button(dayFormat.format(new Date(date)), () => {
                if (pressed !== date) selectDay(date, false, true);
                pressed = undefined;
            });
            entry.dataset.date = date;
            entry.setAttribute('aria-label', fullDate.format(new Date(date)));
            entry.setAttribute('aria-pressed', String(date >= start && date <= finish));
            entry.setAttribute('aria-keyshortcuts', 'Shift+Enter');
            if (date === data.today) entry.setAttribute('aria-current', 'date');
            entry.addEventListener('pointerdown', (event) => {
                if (event.button !== 0) return;
                pressed = undefined;
                pressTimer = setTimeout(() => {
                    pressed = date;
                    offerExtension(date);
                }, 450);
            });
            for (const type of ['pointerup', 'pointercancel', 'pointerleave']) {
                entry.addEventListener(type, () => clearTimeout(pressTimer));
            }
            entry.addEventListener('contextmenu', (event) => {
                event.preventDefault();
                offerExtension(date);
            });
            entry.addEventListener('keydown', (event) => {
                if (event.shiftKey && event.key === 'Enter') {
                    event.preventDefault();
                    offerExtension(date);
                } else if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
                    event.preventDefault();
                    const next = shiftDay(date, event.key === 'ArrowRight' ? 1 : -1);
                    if (next < first || next > last) expandDays(next < first ? -1 : 1);
                    strip.querySelector('[data-date="' + next + '"]')?.focus();
                }
            });
            entries.push(entry);
        }
        strip.replaceChildren(...entries);
        strip.scrollLeft = offset;
        if (focus) strip.querySelector('[data-date="' + focus + '"]')?.focus({ preventScroll: true });
        find('period').textContent = start === finish ? fullDate.format(new Date(start))
            : compactDate.format(new Date(start)) + ' a ' + compactDate.format(new Date(finish));
    }

    function expandDays(direction) {
        const previous = strip.scrollWidth;
        if (direction < 0) first = shiftDay(first, -14);
        else last = shiftDay(last, 14);
        paintDates();
        strip.scrollLeft += direction < 0 ? Math.max(0, strip.scrollWidth - previous - strip.clientWidth / 2) : strip.clientWidth / 2;
    }

    function today() {
        first = shiftDay(data.today, -3);
        last = shiftDay(data.today, 14);
        selectDay(data.today);
        strip.scrollLeft = 0;
    }

    function selectView(next, id) {
        view = next;
        folder = id;
        find('calendar').hidden = next !== 'period';
        for (const node of viewButtons) node.setAttribute('aria-pressed', String(node.dataset.tasksView === view));
        renderFolders();
        renderList();
    }

    function renderFolders() {
        if (!data) return;
        const tree = (parent) => {
            const group = element('ul');
            for (const item of data.folders.filter((entry) => entry.parent === parent)) {
                const row = element('li');
                const select = button(item.name, () => selectView('folder', item.id));
                select.setAttribute('aria-pressed', String(view === 'folder' && folder === item.id));
                row.append(select);
                if (item.id !== 'inbox') {
                    const remove = button('×', () => showAction('Excluir pasta',
                        'As tarefas de ' + item.name + ' e de suas subpastas irão para a Inbox.',
                        async () => {
                            await request('/folders/' + item.id, 'DELETE');
                            if (view === 'folder') selectView('folder', 'inbox');
                        }));
                    remove.setAttribute('aria-label', 'Excluir pasta ' + item.name);
                    row.append(remove);
                }
                const children = tree(item.id);
                if (children.childElementCount) row.append(children);
                group.append(row);
            }
            return group;
        };
        find('folders').replaceChildren(tree(null));
    }

    function groupName(item, key) {
        const value = item[key];
        if (key === 'folder') return data.folders.find(({ id }) => id === value)?.path || 'Inbox';
        if (key === 'project') return data.projects.find(({ id }) => id === value)?.name || 'Sem Projeto';
        if (key === 'responsible') return responsible[value];
        if (key === 'priority') return 'Prioridade ' + value;
        return value ? fullDate.format(new Date(value)) : 'Sem data';
    }

    function renderList() {
        if (!data || !anchor) return;
        const [start, finish] = [anchor, end].sort();
        const onlyToday = view === 'period' && start === finish && start === data.today;
        const activeFilters = filters.filter(({ value }) => value);
        const items = data.items.filter((item) => {
            if (Boolean(item.closed_at) !== (view === 'completed')) return false;
            if (view === 'undated' && item.date || view === 'folder' && item.folder !== folder) return false;
            if (view === 'period' && (!item.date || item.date > finish || item.date < start && !onlyToday)) return false;
            return activeFilters.every(({ dataset, value }) => {
                const key = dataset.tasksFilter;
                if (key === 'tag') return item.tags.includes(value);
                return String(item[key === 'state' ? 'execution_state' : key]) === value;
            });
        });
        const sort = find('sort').value;
        const byTitle = (a, b) => a.title.localeCompare(b.title, 'pt-BR') || a.id.localeCompare(b.id);
        items.sort((a, b) => {
            if (sort === 'title') return byTitle(a, b);
            if (sort === 'priority') return a.priority - b.priority || byTitle(a, b);
            return (a.date || '').localeCompare(b.date || '') || (a.time || '').localeCompare(b.time || '')
                || a.priority - b.priority || byTitle(a, b);
        });
        const key = find('group').value;
        const groups = new Map();
        for (const item of items) {
            const name = onlyToday && item.date < start ? 'Atrasadas' : key ? groupName(item, key) : '';
            if (!groups.has(name)) groups.set(name, []);
            groups.get(name).push(item);
        }
        const nodes = [];
        for (const [name, entries] of groups) {
            if (name) nodes.push(element('h3', name, 'tasks-group'));
            const rows = element('ul', null, 'tasks-rows');
            for (const item of entries) rows.append(taskRow(item));
            nodes.push(rows);
        }
        list.replaceChildren(...(nodes.length ? nodes : [element('p', 'Nenhuma tarefa nesta visão.')]));
    }

    function taskRow(item) {
        const row = element('li');
        const open = button(item.title, () => void showDetails(item.id));
        open.className = 'tasks-task-title';
        const metadata = [item.time, responsible[item.responsible], 'P' + item.priority];
        if (item.responsible === 'agent' && !item.closed_at) metadata.push(states[item.execution_state]);
        const label = item.closed_at ? 'Reabrir' : item.validation_pending ? 'Validar e concluir' : 'Concluir';
        const complete = button(label, () => completeFromList(item));
        complete.setAttribute('aria-label', label + ' ' + item.title);
        if (!item.closed_at && item.requires_validation && item.responsible === 'agent' && !item.validation_pending) complete.disabled = true;
        if (['pending', 'running', 'uncertain'].includes(item.execution_state)) complete.disabled = true;
        row.append(open, element('span', metadata.filter(Boolean).join(' · '), 'tasks-metadata'), complete);
        return row;
    }

    function completeFromList(item) {
        if (item.validation_pending) {
            void showDetails(item.id);
            return;
        }
        const id = requestId();
        void perform(() => request('/' + item.id + (item.closed_at ? '/reopen' : '/complete'), 'POST',
            item.closed_at ? {} : { request_id: id }), item.closed_at ? 'Tarefa reaberta.' : 'Baixa registrada.');
    }

    async function perform(action, success, report = feedback) {
        try {
            await action();
            report(success);
            await refresh();
            return true;
        } catch (error) {
            report(error.message);
            return false;
        }
    }

    function refreshOptions() {
        const folders = data.folders.map((item) => [item.id, item.path]);
        const tags = data.tags.map((item) => [item.id, item.name]);
        const projects = data.projects.map((item) => [item.id, item.name]);
        for (const [name, choices] of Object.entries({ folder: folders, tag: tags, project: projects, state: Object.entries(states) })) {
            options(filters.find((node) => node.dataset.tasksFilter === name), choices, 'Todos');
        }
        if (quickFolder && !folders.some(([id]) => quickFolder === id)) selectQuickFolder();
        folderMenu.replaceChildren(...[['', 'Usar a pasta do texto'], ...folders].map(([id, label]) => (
            button(label, () => {
                selectQuickFolder(id || undefined, label);
                folderMenu.hidePopover();
            }))));
    }

    async function refresh(silent = false) {
        if (refreshing || !root.isConnected) return;
        refreshing = true;
        try {
            let updated = await request();
            if (!updated.settings.configured) {
                const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
                try {
                    await request('/settings', 'PATCH', { timezone, initialize: true });
                    updated = await request();
                } catch {
                    feedback('Configure o fuso horário nos ajustes de Tarefas.');
                }
            }
            const changed = JSON.stringify(data) !== JSON.stringify(updated);
            data = updated;
            const diagnostic = find('diagnostic');
            diagnostic.textContent = data.diagnostic || '';
            diagnostic.hidden = !data.diagnostic;
            if (changed) {
                refreshOptions();
                if (!anchor) today();
                renderFolders();
                renderList();
            }
            if (openTask && dialog('details').open && !dialog('action').open) await showDetails(openTask, true);
        } catch (error) {
            if (!silent) {
                feedback(error.message);
                if (!data) list.textContent = 'Aguardando o serviço de Tarefas.';
            }
        } finally {
            refreshing = false;
        }
    }

    function syncEditor() {
        const rule = field('recurrence').value;
        for (const [name, enabled] of Object.entries({
            weekday: rule === 'weekly', day: ['monthly', 'yearly'].includes(rule),
            month: rule === 'yearly', repeat_text: rule === 'custom',
        })) {
            find(name.replace('_', '-')).hidden = !enabled;
            field(name).required = enabled;
        }
        find('agent-fields').hidden = field('responsible').value !== 'agent';
    }

    function openEditor(item = {}, warnings = [], preview = false) {
        if (!data) return;
        dialog('details').close();
        editing = item.id ? item : undefined;
        editorRecurrence = item.recurrence;
        editorDate = item.date ?? '';
        editorTime = item.time ?? '';
        fromQuick = preview;
        newTags = [...(item.new_tags || [])];
        editRequest = requestId();
        editor.reset();
        root.querySelector('#tasks-editor-title').textContent = editing ? 'Editar tarefa' : 'Nova tarefa';
        let projectOptions = data.projects.filter((project) => !project.archived || project.id === item.project)
            .map((project) => [project.id, project.name]);
        if (item.project && !projectOptions.some(([id]) => id === item.project)) {
            projectOptions = [...projectOptions, [item.project, 'Projeto indisponível']];
        }
        options(field('project'), projectOptions, 'Sem Projeto');
        options(field('folder'), data.folders.map(({ id, path }) => [id, path]));
        options(field('tags'), [...data.tags.map(({ id, name }) => [id, name]), ...newTags.map((name) => [name, name])]);
        for (const [name, value] of Object.entries({
            title: item.title, description: item.description, date: item.date, time: item.time, project: item.project,
            folder: item.folder || (view === 'folder' && folder) || 'inbox', priority: item.priority || 4,
            responsible: item.responsible || 'user', instructions: item.instructions, acceptance: item.acceptance,
            recurrence: item.recurrence?.frequency, weekday: item.recurrence?.weekday ?? 0,
            day: item.recurrence?.day ?? 1, month: item.recurrence?.month ?? 1, repeat_text: item.recurrence?.description,
        })) field(name).value = value ?? '';
        field('requires_validation').checked = Boolean(item.requires_validation);
        for (const entry of field('tags').options) entry.selected = [...(item.tags || []), ...newTags].includes(entry.value);
        const notice = find('editor-feedback');
        notice.textContent = warnings.join(' ');
        notice.hidden = warnings.length === 0;
        syncEditor();
        dialog('edit').showModal();
        field('title').focus();
    }

    function showAction(title, description, action, fields = '') {
        formAction.reset();
        formAction.querySelector('h2').textContent = title;
        find('action-description').textContent = description;
        formAction.querySelector('[role=status]').textContent = '';
        for (const name of ['date', 'outcome', 'reason']) {
            const enabled = fields === name || fields === 'resolve' && name !== 'date';
            find('action-' + name).hidden = !enabled;
            formAction.elements[name].required = enabled;
        }
        confirmAction = action;
        dialog('action').showModal();
    }

    let detailCache = '';
    async function showDetails(id, silent = false) {
        try {
            const item = await request('/' + id);
            if (silent && openTask !== id) return;
            const nextDetail = JSON.stringify(item);
            if (silent && detailCache === nextDetail) return;
            detailCache = nextDetail;
            openTask = id;
            find('detail-title').textContent = item.title;
            find('detail-description').textContent = item.description || '';
            const actions = find('detail-actions');
            actions.replaceChildren(button('Editar', () => openEditor(item)));
            if (item.can_run) actions.append(button('Executar agora', () => {
                const key = requestId();
                void perform(() => request('/' + id + '/run', 'POST', { request_id: key }), 'Execução solicitada.');
            }));
            if (!item.closed_at) actions.append(button('Adiar', () => showAction('Adiar tarefa', '',
                () => request('/' + id + '/postpone', 'POST', { date: formAction.elements.date.value, revision: item.revision }), 'date')));
            if (item.validation_pending) actions.append(button('Validar e concluir', () => {
                const key = requestId();
                showAction('Validar e concluir', item.attempts.find((attempt) => attempt.proposed_summary)?.proposed_summary || '',
                    () => request('/' + id + '/complete', 'POST', { request_id: key }));
            }));
            const history = find('detail-history');
            history.replaceChildren(element('h3', 'Acompanhamento'));
            if (item.execution_state === 'scheduled') history.append(element('p', 'Agendada'));
            if (!item.attempts.length && item.execution_state !== 'scheduled') history.append(element('p', 'Nenhuma execução registrada.'));
            for (const attempt of item.attempts) {
                const entry = element('article', null, 'tasks-history-entry');
                entry.append(element('h4', states[attempt.state]), element('time', new Date(attempt.started_at).toLocaleString('pt-BR')));
                for (const value of [attempt.result, attempt.reason]) if (value) entry.append(element('p', value));
                if (attempt.conversation) {
                    const link = element('a', 'Abrir conversa');
                    link.href = '/?section=conversas&conversation=' + encodeURIComponent(attempt.conversation);
                    link.target = '_blank';
                    link.rel = 'noopener';
                    entry.append(link);
                }
                if (attempt.state === 'uncertain') entry.append(button('Registrar resultado verificado', () => showAction(
                    'Reconciliar execução', 'Confira o resultado na conversa antes de registrar a decisão.',
                    () => request('/' + id + '/resolve', 'POST', {
                        attempt_id: attempt.id, outcome: formAction.elements.outcome.value, reason: formAction.elements.reason.value,
                    }), 'resolve')));
                history.append(entry);
            }
            history.append(element('h3', 'Histórico de conclusões'));
            if (!item.completions.length) history.append(element('p', 'Nenhuma conclusão registrada.'));
            for (const completion of item.completions) {
                const entry = element('article', null, 'tasks-history-entry');
                entry.append(element('time', new Date(completion.completed_at).toLocaleString('pt-BR')), element('p', completion.summary));
                history.append(entry);
            }
            if (!dialog('details').open) dialog('details').showModal();
        } catch (error) {
            if (!silent) feedback(error.message);
        }
    }

    async function submitForm(form, handler) {
        const submit = form.querySelector('button[type=submit]');
        if (submit.disabled) return;
        submit.disabled = true;
        try {
            await handler();
        } finally {
            submit.disabled = false;
        }
    }

    for (const node of root.querySelectorAll('[data-tasks-cancel]')) {
        node.addEventListener('click', () => node.closest('dialog').close());
    }
    for (const node of viewButtons) node.addEventListener('click', () => selectView(node.dataset.tasksView));
    for (const node of [...filters, find('group'), find('sort')]) node.addEventListener('change', renderList);
    find('today').addEventListener('click', () => data && today());
    find('earlier').addEventListener('click', () => data && expandDays(-1));
    find('later').addEventListener('click', () => data && expandDays(1));
    find('extend').addEventListener('click', () => extension && selectDay(extension, true, true));
    root.querySelector('[data-tasks-open=create]').addEventListener('click', () => openEditor());
    root.querySelector('[data-tasks-open=settings]').addEventListener('click', () => {
        if (!data) return;
        const form = find('settings');
        form.elements.timezone.value = data.settings.timezone;
        form.elements.default_time.value = data.settings.default_time;
        form.querySelector('[role=status]').textContent = '';
        root.querySelector('#tasks-timezones').replaceChildren(...(Intl.supportedValuesOf?.('timeZone') || ['UTC'])
            .map((zone) => new Option(zone)));
        dialog('settings').showModal();
    });
    root.querySelector('[data-tasks-open=folder]').addEventListener('click', () => {
        if (!data) return;
        const form = find('folder-form');
        form.reset();
        options(form.elements.parent, data.folders.map(({ id, path }) => [id, path]), 'Raiz');
        form.elements.parent.value = folder || '';
        form.querySelector('[role=status]').textContent = '';
        dialog('folder').showModal();
    });
    function selectQuickPriority(value) {
        quickPriority = value;
        priorityTool.textContent = value ? 'P' + value : 'P';
        priorityTool.title = value ? 'Prioridade ' + value : 'Prioridade';
        priorityTool.setAttribute('aria-label', priorityTool.title);
        priorityTool.classList.toggle('tasks-tool-selected', Boolean(value));
    }

    function selectQuickFolder(id, label) {
        quickFolder = id;
        folderTool.title = id ? 'Pasta: ' + label : 'Pasta';
        folderTool.setAttribute('aria-label', folderTool.title);
        folderTool.classList.toggle('tasks-tool-selected', Boolean(id));
    }

    const priorityMenu = root.querySelector('#tasks-quick-priorities');
    for (const choice of priorityMenu.querySelectorAll('[data-priority]')) {
        choice.addEventListener('click', () => {
            selectQuickPriority(Number(choice.dataset.priority) || undefined);
            priorityMenu.hidePopover();
        });
    }
    quickForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!data) return;
        suggestions.hidden = true;
        void submitForm(quickForm, async () => {
            try {
                const { preview, warnings } = await request('/preview', 'POST', {
                    text: quick.value, priority: quickPriority, folder: quickFolder,
                });
                openEditor(preview, warnings, true);
            } catch (error) { feedback(error.message); }
        });
    });
    quick.addEventListener('input', () => {
        suggestions.replaceChildren();
        suggestions.hidden = true;
        const match = quick.value.match(/(?:^|\s)([#@%+\\])(?:"([^"]*)|([^\s"]*))$/);
        if (!data || !match) return;
        const [prefix, partial] = [match[1], match[2] || match[3] || ''];
        const tagNames = data.tags.map((item) => item.name);
        const choices = {
            '#': data.projects.filter((item) => !item.archived).map((item) => item.name),
            '@': tagNames,
            '%': tagNames,
            '+': Object.values(responsible),
            '\\': data.folders.map((item) => item.path.slice(1)),
        };
        const start = quick.value.slice(0, match.index).trimEnd();
        suggestions.replaceChildren(...choices[prefix].filter((name) => name.toLocaleLowerCase('pt-BR')
            .startsWith(partial.toLocaleLowerCase('pt-BR')) && !name.includes('"')).slice(0, 20)
            .map((name) => button(name, () => {
                quick.value = [start, prefix + (/\s/.test(name) ? '"' + name + '"' : name)].filter(Boolean).join(' ') + ' ';
                suggestions.hidden = true;
                quick.focus();
            })));
        suggestions.hidden = !suggestions.childElementCount;
    });
    quickForm.addEventListener('focusout', (event) => {
        if (event.relatedTarget !== quick && !suggestions.contains(event.relatedTarget)) suggestions.hidden = true;
    });
    quickForm.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && !suggestions.hidden) {
            suggestions.hidden = true;
            quick.focus();
        }
    });
    for (const name of ['recurrence', 'responsible']) field(name).addEventListener('change', syncEditor);
    find('add-tag').addEventListener('click', async () => {
        const name = field('new_tag').value.trim();
        if (!name) return;
        const match = [...field('tags').options].find((option) => option.textContent.localeCompare(name, 'pt-BR', { sensitivity: 'accent' }) === 0);
        if (match) match.selected = true;
        else {
            newTags.push(name);
            field('tags').add(new Option(name, name, true, true));
        }
        field('new_tag').value = '';
    });
    editor.addEventListener('submit', (event) => {
        event.preventDefault();
        void submitForm(editor, async () => {
            const notice = find('editor-feedback');
            const saved = await perform(async () => {
                const payload = Object.fromEntries(['title', 'description', 'folder', 'responsible', 'instructions', 'acceptance']
                    .map((name) => [name, field(name).value]));
                for (const name of ['project', 'date', 'time']) payload[name] = field(name).value || null;
                if (editing && payload.project === editing.project) delete payload.project;
                payload.priority = Number(field('priority').value);
                payload.requires_validation = field('requires_validation').checked;
                const frequency = field('recurrence').value;
                payload.recurrence = frequency ? { frequency } : null;
                if (frequency === 'custom') {
                    const description = field('repeat_text').value.trim();
                    if (editorRecurrence?.description === description) {
                        payload.recurrence = editorRecurrence;
                    } else {
                        const { preview, warnings } = await request('/preview', 'POST', { text: 'Tarefa ' + description });
                        if (!preview.recurrence) throw Error(warnings[0] || 'Informe uma regra de recorrência válida.');
                        payload.recurrence = preview.recurrence;
                        if (!payload.date || payload.date === editorDate) payload.date = preview.date;
                        if ((payload.time || '') === editorTime) payload.time = preview.time || null;
                    }
                }
                if (frequency === 'weekly') payload.recurrence.weekday = Number(field('weekday').value);
                if (['monthly', 'yearly'].includes(frequency)) payload.recurrence.day = Number(field('day').value);
                if (frequency === 'yearly') payload.recurrence.month = Number(field('month').value);
                payload.tags = await Promise.all([...field('tags').selectedOptions].map(async ({ value }) => (
                    newTags.includes(value) ? (await request('/tags', 'POST', { name: value })).id : value)));
                if (editing) payload.revision = editing.revision;
                else payload.request_id = editRequest;
                await request(editing ? '/' + editing.id : '', editing ? 'PATCH' : 'POST', payload);
            }, 'Tarefa salva.', (message) => { notice.hidden = false; notice.textContent = message; });
            if (saved) {
                if (fromQuick) {
                    quick.value = '';
                    selectQuickPriority();
                    selectQuickFolder();
                }
                dialog('edit').close();
                feedback('Tarefa salva.');
            }
        });
    });
    for (const [name, form, path] of [
        ['settings', find('settings'), '/settings'], ['folder', find('folder-form'), '/folders'],
    ]) {
        form.addEventListener('submit', (event) => {
            event.preventDefault();
            void submitForm(form, async () => {
                const values = Object.fromEntries(new FormData(form));
                if (name === 'folder') values.parent ||= null;
                const success = await perform(() => request(path, name === 'folder' ? 'POST' : 'PATCH', values),
                    'Alteração salva.', (message) => { form.querySelector('[role=status]').textContent = message; });
                if (success) dialog(name).close();
            });
        });
    }
    formAction.addEventListener('submit', (event) => {
        event.preventDefault();
        void submitForm(formAction, async () => {
            const report = (message) => { formAction.querySelector('[role=status]').textContent = message; };
            if (await perform(confirmAction, 'Alteração salva.', report)) {
                dialog('action').close();
                if (openTask && dialog('details').open) await showDetails(openTask, true);
            }
        });
    });
    installDictation(root, request, quick, feedback);
    void refresh();
    const poll = setInterval(() => {
        if (!root.isConnected) clearInterval(poll);
        else if (!document.hidden) void refresh(true);
    }, 4000);
}
