const states = {
    open: 'Aberta', scheduled: 'Agendada', pending: 'Na fila', running: 'Em execução',
    waiting: 'Aguardando o usuário', finished: 'Finalizada', failed: 'Falhou', uncertain: 'Resultado incerto',
};
const dayFormat = new Intl.DateTimeFormat('pt-BR', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' });
const fullDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'full', timeZone: 'UTC' });
const compactDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeZone: 'UTC' });
const audioLimit = 5 * 1024 * 1024;
// Mesmo limite de token e formatos do analisador do Gateway em tasks/web.py.
const quickCommand = /(?<!\S)(?:p(?<priority>[1-4])|\/(?<folder>(?:\\ |[^\s"\\])+)|(?<prefix>[#@%\\]|\+(?!\d+\s+(?:days?|dias?|weeks?|semanas?|months?|meses?|years?|anos?|hours?|horas?|minutes?|minutos?)\b))(?:"(?<quoted>[^"\r\n]+)"|(?<bare>[^\s"]+)))(?!\S)/gi;

const weekdayNames = ['segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira', 'sábado', 'domingo'];
const monthFormat = new Intl.DateTimeFormat('pt-BR', { month: 'long', timeZone: 'UTC' });
const calendarMonthFormat = new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric', timeZone: 'UTC' });
const recurrenceList = new Intl.ListFormat('pt-BR');

function escapedFolder(parts) {
    return '/' + parts.map((name) => name.replaceAll(' ', '\\ ')).join('/');
}

function describeSchedule({ date, time, recurrence }) {
    if (!date) return 'Sem data';
    const first = fullDate.format(new Date(date)) + (time ? ' às ' + time : '');
    if (!recurrence) return 'Início: ' + first + '.';
    const { frequency, unit, interval, selectors, until, from_completion: fromCompletion } = recurrence;
    let repeat = {
        daily: 'Todos os dias', weekly: 'Em ' + weekdayNames[recurrence.weekday] + ', toda semana',
        monthly: 'Todo dia ' + recurrence.day + ' do mês',
    }[frequency];
    if (frequency === 'yearly') {
        repeat = 'Todo ano em ' + recurrence.day + ' de ' + monthFormat.format(new Date(Date.UTC(2000, recurrence.month - 1)));
    }
    if (unit === 'calendar') {
        repeat = (interval === 1 ? 'Repete em ' : 'Repete a cada ' + interval + ' semanas em ')
            + recurrenceList.format(selectors.map(({ kind, value, weekday, month }) => {
                const position = value === -1 ? 'último' : value + 'º';
                const day = {
                    weekday: weekdayNames[value],
                    workday: position + ' dia útil do mês',
                    day: value === -1 ? 'último dia do mês' : 'dia ' + value,
                    ordinal: position + ' ' + weekdayNames[weekday],
                }[kind];
                return month ? day + ' de ' + monthFormat.format(new Date(Date.UTC(2000, month - 1))) : day;
            }));
    } else if (unit) {
        const [singular, plural] = {
            days: ['dia', 'dias'], workdays: ['dia útil', 'dias úteis'], weeks: ['semana', 'semanas'],
            months: ['mês', 'meses'], years: ['ano', 'anos'], hours: ['hora', 'horas'],
        }[unit];
        repeat = 'Repete a cada ' + (interval === 1 ? singular : interval + ' ' + plural);
    }
    if (fromCompletion) repeat += ' após a conclusão';
    if (until) repeat += ' até ' + compactDate.format(new Date(until));
    return repeat + '. Primeira ocorrência: ' + first + '.';
}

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
    const modal = control.closest('dialog');
    const form = control.form;
    let reserved = false;
    function reserveMicrophone(active) {
        if (reserved === active) return;
        reserved = active;
        document.dispatchEvent(new CustomEvent('chat:recording', { detail: { active, form } }));
    }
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
    let session = 0;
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
        reserveMicrophone(true);
        control.disabled = true;
        const current = session;
        const active = () => root.isConnected && modal.open && current === session;
        let stream;
        try {
            stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            if (!active()) {
                stream.getTracks().forEach((track) => track.stop());
                control.disabled = false;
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
                reserveMicrophone(false);
                if (active()) feedback('Não foi possível gravar o ditado.');
            });
            recorder.addEventListener('stop', async () => {
                capture = undefined;
                clearTimeout(timeout);
                stream.getTracks().forEach((track) => track.stop());
                reserveMicrophone(false);
                if (!active()) {
                    label('Iniciar ditado');
                    return;
                }
                control.disabled = true;
                label('Transcrevendo…');
                try {
                    if (!size || size > audioLimit) throw new Error('Grave um trecho mais curto para ditar a tarefa.');
                    const query = new URLSearchParams({ format: format[1] });
                    const data = await request('/dictation?' + query, 'POST', new Blob(recorded));
                    if (!active()) return;
                    quick.value = [quick.value.trim(), data.text].filter(Boolean).join(' ').slice(0, quick.maxLength);
                    quick.dispatchEvent(new Event('input'));
                    quick.focus();
                    feedback('Confira o texto transcrito e revise a tarefa.');
                } catch (error) {
                    if (active()) feedback(error.message);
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
            if (active()) feedback('Não foi possível acessar o microfone.');
        } finally {
            preparing = false;
            if (!capture) reserveMicrophone(false);
        }
    });
    function cancelDictation() {
        session += 1;
        if (capture?.state === 'recording') capture.stop();
        if (preparing) reserveMicrophone(false);
    }
    modal.addEventListener('close', cancelDictation);
    window.addEventListener('pagehide', cancelDictation);
    document.addEventListener('portal:section', function leaveTasks() {
        if (root.isConnected) return;
        cancelDictation();
        window.removeEventListener('pagehide', cancelDictation);
        document.removeEventListener('portal:section', leaveTasks);
    });
}

export function initializeTasksPage(root) {
    const find = (name) => root.querySelector('[data-tasks-' + name + ']');
    const dialog = (name) => root.querySelector('[data-tasks-dialog="' + name + '"]');
    const responsible = { user: 'Você', agent: root.dataset.tasksAgent };
    const responsibleAliases = new Map([
        [responsible.agent.toLowerCase(), 'agent'], ['onmyōji', 'agent'], ['agente', 'agent'], ['agent', 'agent'],
        ['usuário', 'user'], ['usuario', 'user'], ['user', 'user'], ['você', 'user'], ['voce', 'user'],
    ]);
    const editor = find('editor');
    const field = (name) => editor.elements.namedItem(name);
    const quickForm = find('quick');
    const quick = quickForm.elements.quick;
    const quickModal = dialog('quick');
    const quickNotice = find('quick-feedback');
    const quickSummary = find('quick-summary');
    const dateTool = find('quick-date');
    const datePicker = root.querySelector('#tasks-quick-schedule');
    const dateText = quickForm.elements.date_text;
    const plannedTime = quickForm.elements.planned_time;
    const ownerTool = find('quick-owner');
    const ownerMenu = find('quick-owners');
    const highlight = find('quick-highlight');
    const suggestions = root.querySelector('#tasks-quick-options');
    const suggestionPanel = find('quick-suggestions');
    const viewport = window.visualViewport;
    const priorityTool = find('quick-priority');
    const priorityMenu = root.querySelector('#tasks-quick-priorities');
    const priorityChoices = [...priorityMenu.querySelectorAll('[data-priority]')];
    const quickTools = {
        folder: { control: find('quick-folder'), menu: find('quick-folders'), label: 'Pasta' },
        project: { control: find('quick-project'), menu: find('quick-projects'), label: 'Projeto' },
    };
    const formAction = find('action-form');
    const strip = find('dates');
    const list = find('items');
    const filters = [...root.querySelectorAll('[data-tasks-filter]')];
    const viewButtons = [...root.querySelectorAll('[data-tasks-view]')];
    const feedback = (value) => { find('feedback').textContent = value; };
    let data;
    let loadError;
    let usePanelRoute = false;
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
    let editorFolderPath;
    let fromQuick = false;
    let quickSelections = {};
    let quickKey;
    let quickPreview;
    let previewTimer;
    let previewRequest;
    let reviewRequest;
    let calendarMonth;
    let suggestionIndex = -1;
    let suggestionFrame;
    let newTags = [];
    let editRequest;
    let confirmAction;
    let refreshing = false;
    let pressTimer;
    let pressed;

    async function request(path = '', method = 'GET', body = undefined, signal = undefined) {
        const headers = { Accept: 'application/json' };
        if (method !== 'GET') headers['X-CSRF-Token'] = root.dataset.csrf;
        if (body !== undefined) headers['Content-Type'] = body instanceof Blob ? 'application/octet-stream' : 'application/json';
        const resource = '/api/tasks' + path;
        const payload = body === undefined || body instanceof Blob ? body : JSON.stringify(body);
        function send() {
            if (!usePanelRoute) return fetch(resource, { method, headers, signal, body: payload, cache: 'no-store' });
            const [route, query] = resource.split('?', 2);
            const params = new URLSearchParams({ 'tasks-api': route });
            if (query) params.set('tasks-query', query);
            const override = method === 'PATCH' || method === 'DELETE';
            if (override) params.set('tasks-method', method);
            return fetch('/?' + params, { method: override ? 'POST' : method, headers, signal, body: payload, cache: 'no-store' });
        }
        let response = await send();
        if (!usePanelRoute && path === '' && method === 'GET' && response.status === 404
            && !response.headers.get('Content-Type')?.includes('json')) {
            // Só a consulta inicial pode detectar a rejeição do lançador e ser repetida.
            usePanelRoute = true;
            quickKey = undefined;
            response = await send();
        }
        const result = await response.json().catch(() => ({}));
        if (response.ok) return result;
        const fallback = {
            401: 'Volte a entrar no painel para acessar Tarefas.', 403: 'Atualize a página para renovar sua sessão.',
            404: 'A rota de Tarefas não está disponível neste painel.',
            409: 'Os dados mudaram. Atualize a lista e tente novamente.', 503: 'O serviço de Tarefas está indisponível.',
        };
        const error = new Error(result.error?.message || fallback[response.status] || 'Não foi possível concluir a operação.');
        error.code = result.error?.code;
        throw error;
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
        for (const [key, tool] of Object.entries(quickTools)) {
            tool.choices = key === 'folder' ? folders : data.projects.filter(({ archived }) => !archived)
                .map(({ id, name }) => [id, name]);
            if (quickSelections[key] !== null && !tool.choices.some(([id]) => quickSelections[key] === id)) {
                delete quickSelections[key];
            }
            const choices = key === 'project' ? [[null, 'Sem projeto'], ...tool.choices] : tool.choices;
            tool.menu.replaceChildren(...choices.map(([id, label]) => {
                const choice = button(label, () => {
                    quickSelections[key] = id;
                    syncQuickCommands();
                    tool.menu.hidePopover();
                });
                choice.dataset.value = id ?? '';
                return choice;
            }));
            const clear = button('Limpar seleção', () => clearQuickSelection(key, tool.menu));
            clear.dataset.clearSelection = key;
            tool.menu.append(clear);
            if (key === 'project' && !tool.choices.length) {
                const empty = element('p', 'Nenhum projeto ativo.');
                empty.setAttribute('role', 'status');
                tool.menu.prepend(empty);
            }
        }
        syncQuickCommands();
        if (quickModal.open && document.activeElement === quick) updateSuggestions();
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
            if (loadError) {
                if (find('feedback').textContent === loadError) feedback('');
                if (quickNotice.textContent === loadError) quickNotice.textContent = '';
                loadError = undefined;
            }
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
            if (!data) {
                loadError = error.message;
                list.textContent = 'Aguardando o serviço de Tarefas.';
                for (const { menu } of Object.values(quickTools)) {
                    const status = menu.querySelector('[role="status"]');
                    if (status) status.textContent = loadError;
                }
                if (quickModal.open) quickNotice.textContent = loadError;
            }
            if (!silent || !data) {
                feedback(error.message);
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
        editorFolderPath = item.folder_path;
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
        const folderChoices = data.folders.map(({ id, path }) => [id, path]);
        if (editorFolderPath) folderChoices.push(['new-folder', 'Criar ' + escapedFolder(editorFolderPath)]);
        options(field('folder'), folderChoices);
        options(field('tags'), [...data.tags.map(({ id, name }) => [id, name]), ...newTags.map((name) => [name, name])]);
        for (const [name, value] of Object.entries({
            title: item.title, description: item.description, date: item.date, time: item.time, project: item.project,
            folder: editorFolderPath ? 'new-folder' : item.folder || (view === 'folder' && folder) || 'inbox',
            priority: item.priority || 4,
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
    function openQuick() {
        quickModal.showModal();
        syncQuickCommands();
        if (!data) {
            quickNotice.textContent = loadError || 'Carregando Tarefas…';
            void refresh();
        }
    }

    root.querySelector('[data-tasks-open=create]').addEventListener('click', openQuick);
    quickModal.addEventListener('close', () => {
        if (quickModal.open) return;
        hideSuggestions();
        clearTimeout(previewTimer);
        previewRequest?.abort();
        reviewRequest?.abort();
        quickKey = undefined;
        quickPreview = undefined;
        quickNotice.textContent = '';
    });
    dialog('edit').addEventListener('close', () => {
        if (!fromQuick || dialog('edit').open) return;
        fromQuick = false;
        if (root.isConnected) openQuick();
    });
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
    function syncQuickHighlight() {
        highlight.style.width = quick.clientWidth + 'px';
        highlight.scrollTop = quick.scrollTop;
    }

    function quickPayload() {
        return { text: quick.value, ...quickSelections };
    }

    function queueQuickPreview() {
        const live = { ...quickPayload(), draft: true };
        if (!live.text.trim() && live.date_text) live.text = 'Tarefa';
        const key = quickModal.open && live.text.trim() ? JSON.stringify(live) : '';
        if (key === quickKey) return;
        quickKey = key;
        quickPreview = undefined;
        quickNotice.textContent = '';
        find('date-feedback').textContent = '';
        dateText.removeAttribute('aria-invalid');
        clearTimeout(previewTimer);
        previewRequest?.abort();
        if (!key) return;
        previewTimer = setTimeout(async () => {
            const controller = new AbortController();
            previewRequest = controller;
            try {
                const result = await request('/preview', 'POST', JSON.parse(key), controller.signal);
                if (controller.signal.aborted || !quickModal.open || key !== quickKey) return;
                quickPreview = result.preview;
                quickNotice.textContent = result.warnings.join(' ');
                syncQuickCommands();
            } catch (error) {
                if (!controller.signal.aborted && quickModal.open && key === quickKey) showQuickError(error);
            }
        }, 180);
    }

    function showQuickError(error) {
        quickNotice.textContent = error.message;
        if (error.code === 'invalid_schedule') {
            find('date-feedback').textContent = error.message;
            dateText.setAttribute('aria-invalid', 'true');
        }
    }

    function setQuickTool(control, label, value) {
        control.title = value ? label + ': ' + value : label;
        control.setAttribute('aria-label', control.title);
        control.classList.toggle('tasks-tool-selected', Boolean(value));
    }

    function renderQuickSummary(selected) {
        const contents = document.createDocumentFragment();
        function row(tool, label, value) {
            const heading = element('dt', null);
            heading.append(tool.querySelector('svg:not([hidden]), img:not([hidden])').cloneNode(true), label);
            contents.append(heading, element('dd', value));
        }
        if (selected.priority) row(priorityTool, 'Prioridade', 'P' + selected.priority);
        if (selected.folderName) row(quickTools.folder.control, 'Pasta', selected.newFolder
            ? 'A pasta ' + selected.folderName + ' será criada.' : selected.folderName);
        if (selected.projectName) row(quickTools.project.control, 'Projeto', selected.projectName);
        row(ownerTool, 'Responsável', responsible[selected.responsible || 'user']);
        const schedule = quickPreview ?? quickSelections;
        const date = schedule.date;
        const dateLabel = date ? compactDate.format(new Date(date)) + (schedule.time ? ' às ' + schedule.time : '')
            : date === null ? 'Sem data' : undefined;
        setQuickTool(dateTool, 'Data', dateLabel);
        if (document.activeElement !== plannedTime) plannedTime.value = schedule.time ?? '';
        if (dateLabel) row(dateTool, 'Data', describeSchedule(schedule));
        if (date && dateTool.dataset.date !== date && datePicker.matches(':popover-open')) {
            calendarMonth = date.slice(0, 7) + '-01';
            paintQuickCalendar();
        }
        dateTool.dataset.date = date ?? '';
        quickSummary.replaceChildren(contents);
        quickSummary.hidden = !quickSummary.childElementCount;
    }

    function applyExactDate(date) {
        quickSelections.date = date;
        delete quickSelections.date_text;
        dateText.value = '';
        syncQuickCommands();
        datePicker.hidePopover();
    }

    function paintQuickCalendar() {
        if (!calendarMonth) return;
        const month = new Date(calendarMonth);
        find('calendar-month').textContent = calendarMonthFormat.format(month);
        const firstDay = month.getUTCDay();
        const content = document.createDocumentFragment();
        for (const label of ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb']) content.append(element('span', label));
        for (let index = 0; index < firstDay; index++) content.append(element('span'));
        const numberOfDays = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + 1, 0)).getUTCDate();
        for (let index = 0; index < numberOfDays; index++) {
            const date = shiftDay(calendarMonth, index);
            const choice = button(String(index + 1), () => applyExactDate(date));
            choice.dataset.date = date;
            choice.ariaLabel = fullDate.format(new Date(date));
            choice.setAttribute('aria-pressed', String(date === (quickPreview?.date ?? quickSelections.date)));
            if (date === data?.today) choice.setAttribute('aria-current', 'date');
            content.append(choice);
        }
        find('calendar-days').replaceChildren(content);
    }

    function moveQuickCalendar(offset) {
        const month = new Date(calendarMonth);
        month.setUTCMonth(month.getUTCMonth() + offset);
        calendarMonth = month.toISOString().slice(0, 10);
        paintQuickCalendar();
    }

    function syncQuickCommands() {
        const selected = { ...quickSelections };
        const winningCommands = new Map();
        const tagCommands = [];
        for (const match of quick.value.matchAll(quickCommand)) {
            const { priority, folder: slashFolder, prefix, quoted, bare } = match.groups;
            const key = priority ? 'priority' : slashFolder ? 'folder' : {
                '+': 'responsible', '#': 'project', '\\': 'folder', '@': 'tags', '%': 'tags',
            }[prefix];
            if (Object.hasOwn(quickSelections, key)) continue;
            const value = (quoted ?? bare ?? '').trim();
            if (priority) {
                selected.priority = Number(priority);
            } else if (prefix === '+') {
                const owner = responsibleAliases.get(value.toLowerCase());
                if (!owner) continue;
                selected.responsible = owner;
            } else if (slashFolder) {
                const path = slashFolder.replaceAll('\\ ', ' ').split('/').map((part) => part.trim());
                if (!path.every((part) => part && part !== '.' && part !== '..' && part.length <= 100)) continue;
                const name = ('\\' + path.join('\\')).toLowerCase();
                selected.folder = quickTools.folder.choices?.find(([, label]) => label.toLowerCase() === name)?.[0];
                selected.folderName = escapedFolder(path);
                selected.newFolder = !selected.folder;
            } else if (prefix === '#' || prefix === '\\') {
                const name = (key === 'folder' ? '\\' + value : value).toLowerCase();
                const matches = quickTools[key].choices?.filter(([, label]) => label.toLowerCase() === name) ?? [];
                if (matches.length !== 1) continue;
                selected[key] = matches[0][0];
                if (key === 'folder') {
                    selected.folderName = undefined;
                    selected.newFolder = false;
                }
            } else if (!value) {
                continue;
            }
            if (key === 'tags') tagCommands.push(match);
            else winningCommands.set(key, match);
        }
        const content = document.createDocumentFragment();
        let offset = 0;
        const highlighted = [...winningCommands.values(), ...tagCommands].sort((a, b) => a.index - b.index);
        for (const match of highlighted) {
            const [token] = match;
            content.append(quick.value.slice(offset, match.index), element('mark', token));
            offset = match.index + token.length;
        }
        const rest = quick.value.slice(offset);
        content.append(rest.endsWith('\n') ? rest + '\u200b' : rest);
        highlight.replaceChildren(content);
        syncQuickHighlight();

        const priority = selected.priority ?? 0;
        priorityTool.dataset.priority = String(priority);
        priorityTool.title = priority ? 'Prioridade ' + priority : 'Prioridade padrão';
        priorityTool.setAttribute('aria-label', priorityTool.title);
        for (const choice of priorityChoices) {
            choice.setAttribute('aria-pressed', String(Number(choice.dataset.priority) === priority));
        }
        for (const [key, { control, menu, label, choices }] of Object.entries(quickTools)) {
            const value = selected[key];
            const name = value === null ? 'Sem projeto' : selected[key + 'Name'] || choices?.find(([id]) => id === value)?.[1];
            selected[key + 'Name'] = name;
            setQuickTool(control, label, name);
            for (const choice of menu.querySelectorAll('[data-value]')) {
                choice.setAttribute('aria-pressed', String(value !== undefined && choice.dataset.value === (value ?? '')));
            }
        }
        const owner = selected.responsible || 'user';
        setQuickTool(ownerTool, 'Responsável', responsible[owner]);
        ownerTool.classList.toggle('tasks-tool-selected', Boolean(selected.responsible));
        ownerTool.querySelector('svg').toggleAttribute('hidden', owner === 'agent');
        ownerTool.querySelector('img').hidden = owner !== 'agent';
        for (const choice of ownerMenu.querySelectorAll('[data-value]')) {
            choice.setAttribute('aria-pressed', String(choice.dataset.value === owner));
        }
        queueQuickPreview();
        renderQuickSummary(selected);
    }

    quick.addEventListener('scroll', syncQuickHighlight);
    const highlightSize = new ResizeObserver(() => {
        syncQuickHighlight();
        scheduleSuggestionPosition();
    });
    highlightSize.observe(quick);
    highlightSize.observe(quickForm);
    function clearQuickSelection(key, menu) {
        delete quickSelections[key];
        syncQuickCommands();
        menu.hidePopover();
    }

    for (const choice of priorityChoices) {
        choice.addEventListener('click', () => {
            quickSelections.priority = Number(choice.dataset.priority);
            syncQuickCommands();
            priorityMenu.hidePopover();
        });
    }
    find('clear-priority').addEventListener('click', () => clearQuickSelection('priority', priorityMenu));
    for (const choice of ownerMenu.querySelectorAll('[data-value]')) {
        choice.addEventListener('click', () => {
            quickSelections.responsible = choice.dataset.value;
            syncQuickCommands();
            ownerMenu.hidePopover();
        });
    }
    find('clear-owner').addEventListener('click', () => clearQuickSelection('responsible', ownerMenu));
    datePicker.addEventListener('toggle', (event) => {
        if (event.newState !== 'open') return;
        const selected = quickPreview?.date || quickSelections.date || data?.today || new Date().toISOString();
        calendarMonth = selected.slice(0, 7) + '-01';
        paintQuickCalendar();
    });
    dateText.addEventListener('input', () => {
        quickSelections.date_text = dateText.value.trim() || undefined;
        delete quickSelections.date;
        syncQuickCommands();
    });
    dateText.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing) return;
        event.preventDefault();
        if (quickPreview && Object.hasOwn(quickPreview, 'date')) datePicker.hidePopover();
    });
    plannedTime.addEventListener('change', () => {
        quickSelections.time = plannedTime.value || undefined;
        syncQuickCommands();
    });
    find('calendar-previous').addEventListener('click', () => moveQuickCalendar(-1));
    find('calendar-next').addEventListener('click', () => moveQuickCalendar(1));
    for (const shortcut of datePicker.querySelectorAll('[data-date-shortcut]')) {
        shortcut.addEventListener('click', () => {
            const today = data?.today || new Date().toISOString().slice(0, 10);
            const monday = 7 - (new Date(today).getUTCDay() + 6) % 7;
            const offset = { today: 0, tomorrow: 1, 'next-week': monday, 'seven-days': 7 }[shortcut.dataset.dateShortcut];
            applyExactDate(shiftDay(today, offset));
        });
    }
    find('quick-clear-date').addEventListener('click', () => {
        delete quickSelections.date;
        delete quickSelections.date_text;
        delete quickSelections.time;
        dateText.value = '';
        syncQuickCommands();
        root.querySelector('#tasks-quick-schedule').hidePopover();
    });
    quickForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!data) {
            quickNotice.textContent = loadError || 'Aguarde o carregamento de Tarefas.';
            return;
        }
        hideSuggestions();
        void submitForm(quickForm, async () => {
            const controller = new AbortController();
            reviewRequest = controller;
            try {
                const { preview, warnings } = await request('/preview', 'POST', quickPayload(), controller.signal);
                if (controller.signal.aborted || !quickModal.open || !root.isConnected) return;
                quickModal.close();
                openEditor(preview, warnings, true);
            } catch (error) {
                if (!controller.signal.aborted) showQuickError(error);
            } finally {
                reviewRequest = undefined;
            }
        });
    });
    function hideSuggestions() {
        if (suggestionPanel.matches(':popover-open')) suggestionPanel.hidePopover();
        resetSuggestionFocus();
    }

    function resetSuggestionFocus() {
        suggestionIndex = -1;
        quick.removeAttribute('aria-activedescendant');
    }

    function positionSuggestions() {
        const prompt = quickForm.getBoundingClientRect();
        const top = prompt.bottom + 6;
        const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight;
        suggestionPanel.style.setProperty('--tasks-suggestions-top', top + 'px');
        suggestionPanel.style.setProperty('--tasks-suggestions-left', prompt.left + 'px');
        suggestionPanel.style.setProperty('--tasks-suggestions-width', prompt.width + 'px');
        suggestionPanel.style.setProperty('--tasks-suggestions-room', Math.max(0, bottom - top - 8) + 'px');
    }

    function scheduleSuggestionPosition() {
        if (suggestionFrame || !suggestionPanel.matches(':popover-open')) return;
        suggestionFrame = requestAnimationFrame(() => {
            suggestionFrame = undefined;
            if (suggestionPanel.matches(':popover-open')) positionSuggestions();
        });
    }

    viewport?.addEventListener('resize', scheduleSuggestionPosition);
    viewport?.addEventListener('scroll', scheduleSuggestionPosition);
    window.addEventListener('resize', scheduleSuggestionPosition);
    quickModal.addEventListener('scroll', scheduleSuggestionPosition, true);

    function chooseSuggestion(index) {
        suggestionIndex = index;
        for (const [position, choice] of [...suggestions.children].entries()) {
            choice.setAttribute('aria-selected', String(position === index));
        }
        const choice = suggestions.children[index];
        quick.setAttribute('aria-activedescendant', choice.id);
        choice.scrollIntoView({ block: 'nearest' });
    }

    function updateSuggestions() {
        resetSuggestionFocus();
        suggestions.replaceChildren();
        const caret = quick.selectionStart;
        const before = quick.value.slice(0, caret);
        const path = before.match(/(?:^|\s)(\/)((?:\\ |[^\s"\\])*)$/);
        const match = path ?? before.match(/(?:^|\s)([#@%+\\])(?:"([^"]*)|([^\s"]*))$/);
        if (!match) {
            hideSuggestions();
            return;
        }
        const [, prefix, quoted, bare] = match;
        const partial = (quoted ?? bare ?? '').toLowerCase();
        const folders = quickTools.folder.choices ?? [];
        const tags = data?.tags ?? [];
        const quote = (name) => /\s/.test(name) ? '"' + name + '"' : name;
        const choices = {
            '#': (quickTools.project.choices ?? []).map(([, label]) => [label, '#' + quote(label), quickTools.project.control.querySelector('svg')]),
            '@': tags.map(({ name }) => [name, '@' + quote(name)]),
            '%': tags.map(({ name }) => [name, '%' + quote(name)]),
            '+': Object.entries(responsible).map(([id, name]) => [
                name, '+' + (name.includes('"') ? id : quote(name)), ownerMenu.querySelector('[data-value=' + id + '] :is(img, svg)'),
            ]),
            '/': folders.map(([, label]) => {
                const escaped = escapedFolder(label.slice(1).split('\\'));
                return [escaped, escaped, quickTools.folder.control.querySelector('svg')];
            }),
            '\\': folders.map(([, label]) => [label.slice(1), '\\' + quote(label.slice(1))]),
        }[prefix];
        const start = match.index + match[0].indexOf(prefix);
        const needle = prefix === '/' ? '/' + partial : partial;
        for (const [name, command, icon] of choices.filter(([label]) => label.toLowerCase().startsWith(needle)).slice(0, 20)) {
            if (prefix !== '+' && name.includes('"')) continue;
            const choice = element('div');
            choice.addEventListener('click', () => {
                const suffix = quick.value.slice(caret);
                quick.setRangeText(command + (/^\s/.test(suffix) ? '' : ' '), start, caret, 'end');
                hideSuggestions();
                syncQuickCommands();
                quick.focus();
            });
            choice.id = 'tasks-quick-option-' + suggestions.childElementCount;
            choice.tabIndex = -1;
            choice.setAttribute('role', 'option');
            choice.setAttribute('aria-selected', 'false');
            const label = element('strong', name, 'tasks-quick-option-name');
            if (icon) label.prepend(icon.cloneNode(true));
            choice.append(label);
            choice.addEventListener('pointerdown', (event) => event.preventDefault());
            suggestions.append(choice);
        }
        if (suggestions.childElementCount && quickModal.open) {
            positionSuggestions();
            if (!suggestionPanel.matches(':popover-open')) suggestionPanel.showPopover();
        } else hideSuggestions();
    }

    quick.addEventListener('input', () => {
        syncQuickCommands();
        updateSuggestions();
    });
    quickForm.addEventListener('focusout', (event) => {
        if (event.relatedTarget !== quick && !suggestions.contains(event.relatedTarget)) hideSuggestions();
    });
    quick.addEventListener('keydown', (event) => {
        if (!suggestionPanel.matches(':popover-open') || event.isComposing) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            hideSuggestions();
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            const count = suggestions.childElementCount;
            const offset = event.key === 'ArrowDown' ? 1 : -1;
            chooseSuggestion(suggestionIndex === -1 ? (offset === 1 ? 0 : count - 1) : (suggestionIndex + offset + count) % count);
        } else if (event.key === 'Enter' && suggestionIndex >= 0) {
            event.preventDefault();
            suggestions.children[suggestionIndex].click();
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
                if (payload.folder === 'new-folder' && editorFolderPath) {
                    payload.folder_path = editorFolderPath;
                    delete payload.folder;
                }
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
                    dateText.value = '';
                    quickSelections = {};
                    fromQuick = false;
                    syncQuickCommands();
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
    installDictation(root, request, quick, (message) => { quickNotice.textContent = message; });
    void refresh();
    const poll = setInterval(() => {
        if (!root.isConnected) {
            clearInterval(poll);
            highlightSize.disconnect();
            viewport?.removeEventListener('resize', scheduleSuggestionPosition);
            viewport?.removeEventListener('scroll', scheduleSuggestionPosition);
            window.removeEventListener('resize', scheduleSuggestionPosition);
            if (suggestionFrame) cancelAnimationFrame(suggestionFrame);
            previewRequest?.abort();
            reviewRequest?.abort();
            clearTimeout(previewTimer);
        }
        else if (!document.hidden) void refresh(true);
    }, 4000);
}
