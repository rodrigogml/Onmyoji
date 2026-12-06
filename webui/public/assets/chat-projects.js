export function bindChatProjects(chat, { request, changeFilter, selectDraft, openDraft, placeChildren }) {
    const filter = chat.querySelector('[data-chat-project-filter]');
    const picker = chat.querySelector('[data-chat-project-picker]');
    const selector = chat.querySelector('[data-chat-draft-project]');
    const context = chat.querySelector('[data-chat-project-context]');
    const container = chat.querySelector('[data-chat-project-groups]');
    const groups = new Map();
    const projects = new Map();
    function chooseFilter(requested) {
        if (requested && /^[A-Za-z0-9_-]{16,64}$/.test(requested)) {
            if (!Array.from(filter.options).some(({ value }) => value === requested)) filter.add(new Option('Projeto', requested));
            filter.value = requested;
        } else filter.value = 'all';
    }
    chooseFilter(new URL(location.href).searchParams.get('project'));
    let defaultWorkspace;
    let pending;
    let expires = 0;

    const lookup = (id) => projects.get(id);
    const activeProject = (id) => id && lookup(id) && !lookup(id).archived ? id : '';
    const defaultProject = () => activeProject(filter.value);
    const recordId = (thread) => thread.record.project_id || '';

    function setChoices(options, node) {
        const selected = node.value;
        const fixed = node.dataset.chatProjectFilter !== undefined ? Array.from(node.options).slice(0, 4) : [new Option('Sem projeto', '')];
        node.replaceChildren(...fixed, ...options.map(({ id, name }) => new Option(name, id)));
        if (Array.from(node.options).some(({ value }) => value === selected)) node.value = selected;
    }

    async function load() {
        if (Date.now() < expires) return;
        if (!pending) {
            pending = request('/api/projects').then((result) => {
                projects.clear();
                for (const project of result.projects) projects.set(project.id, project);
                defaultWorkspace = result.default_workspace;
                setChoices(result.projects, filter);
                setChoices(result.projects.filter((project) => !project.archived), selector);
                expires = Date.now() + 3000;
            }).catch(() => { expires = Date.now() + 3000; }).finally(() => { pending = undefined; });
        }
        await pending;
    }

    function group(id) {
        if (!groups.has(id)) {
            const element = document.createElement('details');
            element.className = 'chat-project-group';
            element.open = true;
            const heading = document.createElement('summary');
            const list = document.createElement('ul');
            const actions = document.createElement('div');
            actions.className = 'chat-project-actions';
            const start = document.createElement('button');
            start.type = 'button';
            start.className = 'chat-icon-button';
            start.textContent = 'Nova conversa neste projeto';
            start.addEventListener('click', () => openDraft(id));
            const browse = document.createElement('button');
            browse.type = 'button';
            browse.className = 'chat-icon-button';
            browse.textContent = 'Ver todas';
            browse.addEventListener('click', () => { filter.value = id || 'none'; changeFilter(); });
            actions.append(start, browse);
            element.append(heading, actions, list);
            groups.set(id, { element, heading, list, actions, start, browse });
        }
        return groups.get(id);
    }

    function render(ordered, { archived, searching, filterValue = filter.value }) {
        const grouped = projects.size > 0;
        container.hidden = !grouped;
        if (!grouped) return false;
        const byProject = new Map();
        for (const thread of ordered) {
            const id = recordId(thread);
            if (!byProject.has(id)) byProject.set(id, []);
            byProject.get(id).push(thread);
        }
        if (!searching && filterValue === 'all') {
            for (const project of projects.values()) {
                const count = archived ? project.total_conversation_count - project.conversation_count : project.conversation_count;
                if (count && !byProject.has(project.id)) byProject.set(project.id, []);
            }
        }
        /* Remova primeiro as linhas que mudaram de escopo para preservar os nós e o foco. */
        const displayed = [...byProject].sort(([left, a], [right, b]) =>
            (lookup(right)?.last_activity ?? b[0]?.record.updated_at ?? 0) - (lookup(left)?.last_activity ?? a[0]?.record.updated_at ?? 0)
            || (left < right ? -1 : 1));
        for (const [id, rows] of displayed) {
            const target = group(id);
            const project = lookup(id);
            const count = searching || filterValue === 'pinned' || !project ? rows.length
                : archived ? project.total_conversation_count - project.conversation_count : project.conversation_count;
            const name = project?.name || (id ? 'Projeto' : 'Sem projeto');
            const label = `${name} · ${count}`;
            if (target.heading.textContent !== label) target.heading.textContent = label;
            target.start.hidden = !id || archived || !activeProject(id);
            target.browse.hidden = filterValue !== 'all' || !project || count <= rows.length;
            target.actions.hidden = target.start.hidden && target.browse.hidden;
            if (searching) target.element.open = true;
            rows.sort((left, right) => Number(right.record.pinned) - Number(left.record.pinned));
            placeChildren(target.list, rows.map(({ row }) => row));
        }
        placeChildren(container, displayed.map(([id]) => groups.get(id).element));
        return true;
    }

    filter.addEventListener('change', changeFilter);
    selector.addEventListener('change', () => selectDraft(selector.value));
    return {
        filter, selector, chooseFilter, load, render, defaultProject, activeProject,
        revision: (id) => lookup(id)?.revision ?? 0,
        defaults(thread) {
            const project = lookup(recordId(thread));
            if (!project) return null;
            const values = Object.fromEntries(['model', 'reasoning_effort', 'service_tier'].filter((key) => project[key] != null).map((key) => [key, project[key]]));
            return { values };
        },
        sync(thread, existing, disabled) {
            selector.value = recordId(thread);
            selector.disabled = disabled;
            picker.hidden = existing || !projects.size;
            const project = lookup(recordId(thread));
            const path = project?.workspace ?? defaultWorkspace;
            context.hidden = !project;
            const label = [project?.name, path].filter(Boolean).join(' · ');
            if (context.textContent !== label) context.textContent = label;
            context.title = label;
        },
    };
}
