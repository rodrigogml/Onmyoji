import { positionChatPopover } from './chat-menu.js';
import { paintProjectIcon } from './project-icons.js';

const foldName = (text) => text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('pt-BR');

export function bindChatProjects(chat, { request, changeFilter, selectDraft, openDraft, placeChildren }) {
    const filterPopup = chat.querySelector('[data-chat-project-filter]');
    const filterButton = chat.querySelector('[data-chat-filter-open]');
    const filterOptions = chat.querySelector('[data-chat-filter-options]');
    const fixedFilters = [
        ['all', 'Todas as conversas'],
        ['pinned', 'Fixadas'],
        ['none', 'Sem projeto'],
        ['archived-projects', 'Projetos arquivados'],
    ];
    const eventFilters = [
        ['events', 'Todos os eventos', 'all'],
        ['email-events', 'E-mail', 'email.received'],
    ];
    const catalogueFilters = [...fixedFilters, ...eventFilters];
    const eventType = (value) => eventFilters.find(([id]) => id === value)?.[2];
    const button = chat.querySelector('[data-chat-project-open]');
    const buttonDefault = button.querySelector('[data-chat-project-button-default]');
    const buttonIcon = button.querySelector('[data-chat-project-button-icon]');
    const popup = chat.querySelector('[data-chat-project-panel]');
    const options = chat.querySelector('[data-chat-project-options]');
    const context = chat.querySelector('[data-chat-project-context]');
    const contextIcon = context.querySelector('[data-chat-project-context-icon]');
    const contextName = context.querySelector('[data-chat-project-context-name]');
    const contextPath = context.querySelector('[data-chat-project-context-path]');
    const container = chat.querySelector('[data-chat-project-groups]');
    const template = chat.querySelector('[data-chat-project-group-template]');
    const groups = new Map();
    const projects = new Map();
    let selectedFilter;
    function setFilter(value) {
        selectedFilter = value;
        const label = catalogueFilters.find(([id]) => id === value)?.[1] ?? projects.get(value)?.name ?? 'Projeto';
        filterButton.title = 'Filtrar conversas: ' + label;
        filterButton.setAttribute('aria-label', filterButton.title);
        filterButton.toggleAttribute('data-chat-filter-active', value !== 'all');
    }
    function chooseFilter(requested) {
        setFilter(requested && /^[A-Za-z0-9_-]{16,64}$/.test(requested) ? requested : 'all');
    }
    chooseFilter(new URL(location.href).searchParams.get('project'));
    let defaultWorkspace;
    let pending;
    let expires = 0;

    const lookup = (id) => projects.get(id);
    const activeProject = (id) => id && lookup(id) && !lookup(id).archived ? id : '';
    const defaultProject = () => activeProject(selectedFilter);
    const recordId = (thread) => thread.record.project_id || '';

    function choices() {
        return [
            { text: 'Sem projeto', value: '' },
            ...[...projects.values()].filter(project => !project.archived)
                .map(({ id, name, icon, workspace }) => ({ text: name, value: id, icon,
                    workspace: workspace !== defaultWorkspace ? workspace : null })),
        ];
    }

    function canSelectDraft() {
        return !button.hidden && !button.disabled;
    }

    function close() {
        if (popup.matches(':popover-open')) popup.hidePopover();
    }

    function position() {
        if (popup.matches(':popover-open')) positionChatPopover(popup, button, 296);
        if (filterPopup.matches(':popover-open')) positionChatPopover(filterPopup, filterButton, 296);
    }

    function renderFilters(focusSelected = false) {
        const focused = filterOptions.contains(document.activeElement) ? document.activeElement.value : undefined;
        const makeItem = ([value, label]) => {
            const item = document.createElement('button');
            item.type = 'button';
            item.value = value;
            item.textContent = label;
            item.setAttribute('aria-pressed', String(value === selectedFilter));
            item.addEventListener('click', () => {
                filterPopup.hidePopover();
                filterButton.focus({ preventScroll: true });
                if (value === selectedFilter) return;
                setFilter(value);
                changeFilter();
            });
            return item;
        };
        const fixedItems = fixedFilters.map(makeItem);
        const eventItems = eventFilters.map(makeItem);
        const projectItems = [...projects.values()].map(({ id, name }) => makeItem([id, name]));
        const eventGroup = document.createElement('div');
        eventGroup.className = 'chat-catalogue-event-filters';
        eventGroup.setAttribute('role', 'group');
        eventGroup.setAttribute('aria-label', 'Eventos');
        const heading = document.createElement('p');
        heading.className = 'chat-group-label';
        heading.textContent = 'Eventos';
        eventGroup.append(heading, ...eventItems);
        filterOptions.replaceChildren(...fixedItems, eventGroup, ...projectItems);
        position();
        if (focusSelected || focused !== undefined) {
            const items = [...fixedItems, ...eventItems, ...projectItems];
            const next = items.find(item => item.value === (focused ?? selectedFilter)) ?? items[0];
            next.focus();
        }
    }

    filterPopup.addEventListener('toggle', (event) => {
        if (event.newState === 'open') renderFilters(true);
    });

    function renderOptions() {
        const focused = options.contains(document.activeElement) ? document.activeElement.dataset.chatProjectOption : undefined;
        const items = choices().map(({ text, value, icon }) => {
            const option = document.createElement('button');
            option.type = 'button';
            option.dataset.chatProjectOption = value;
            option.setAttribute('aria-pressed', String(value === button.dataset.chatProjectSelected));
            const emblem = document.createElement('span');
            if (value) paintProjectIcon(emblem, icon);
            const label = document.createElement('span');
            label.textContent = text;
            option.append(emblem, label);
            return option;
        });
        options.replaceChildren(...items);
        position();
        if (focused !== undefined) {
            const replacement = items.find(item => item.dataset.chatProjectOption === focused) ?? items[0];
            replacement.focus();
        }
    }

    async function load() {
        if (Date.now() < expires) return;
        if (!pending) {
            const loading = request('/api/projects').then((result) => {
                if (pending !== loading) return;
                const choicesChanged = projects.size !== result.projects.length
                    || [...projects.values()].some((previous, index) => {
                        const next = result.projects[index];
                        return ['id', 'name', 'icon', 'archived'].some(key => previous[key] !== next[key]);
                    });
                projects.clear();
                for (const project of result.projects) projects.set(project.id, project);
                defaultWorkspace = result.default_workspace;
                const stillAvailable = catalogueFilters.some(([id]) => id === selectedFilter) || projects.has(selectedFilter);
                setFilter(stillAvailable ? selectedFilter : 'all');
                if (choicesChanged && filterPopup.matches(':popover-open')) renderFilters();
                if (choicesChanged && popup.matches(':popover-open')) renderOptions();
                expires = Date.now() + 3000;
            }).catch(() => {
                if (pending === loading) expires = Date.now() + 3000;
            }).finally(() => {
                if (pending === loading) pending = undefined;
            });
            pending = loading;
        }
        await pending;
    }

    function group(id) {
        if (!groups.has(id)) {
            const element = template.content.firstElementChild.cloneNode(true);
            const heading = element.querySelector('[data-chat-project-group-name]');
            const icon = element.querySelector('[data-chat-project-group-icon]');
            const count = element.querySelector('[data-chat-project-group-count]');
            const list = element.querySelector('ul');
            const actions = element.querySelector('.chat-project-actions');
            const start = element.querySelector('[data-chat-project-start]');
            const browse = element.querySelector('[data-chat-project-browse]');
            element.toggleAttribute('data-chat-no-project', !id);
            start.addEventListener('click', (event) => {
                event.preventDefault();
                openDraft(id);
            });
            browse.addEventListener('click', () => { setFilter(id || 'none'); changeFilter(); });
            groups.set(id, { element, heading, icon, count, list, actions, start, browse });
        }
        return groups.get(id);
    }

    function render(ordered, { archived, searching, filterValue = selectedFilter }) {
        for (const thread of ordered) {
            const id = recordId(thread);
            const icon = thread.control.querySelector('[data-chat-thread-project-icon]');
            const email = thread.record.event_type === 'email.received';
            thread.control.querySelector('[data-chat-thread-email-icon]').hidden = !email;
            thread.control.querySelector('[data-chat-thread-default-icon]').hidden = Boolean(id) || email;
            icon.hidden = !id || email;
            if (!icon.hidden) paintProjectIcon(icon, lookup(id)?.icon);
        }
        const grouped = projects.size > 0 && !eventType(filterValue);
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
            if (target.heading.textContent !== name) {
                target.heading.textContent = name;
                target.start.setAttribute('aria-label', `Nova conversa em ${name}`);
            }
            if (id) paintProjectIcon(target.icon, project?.icon);
            if (target.count.textContent !== String(count)) {
                target.count.textContent = count;
                target.count.setAttribute('aria-label', `${count} ${count === 1 ? 'conversa' : 'conversas'}`);
            }
            target.start.hidden = !id || archived || !activeProject(id);
            target.browse.hidden = filterValue !== 'all' || !project || count <= rows.length;
            target.actions.hidden = target.browse.hidden;
            if (searching) target.element.open = true;
            rows.sort((left, right) => Number(right.record.pinned) - Number(left.record.pinned));
            placeChildren(target.list, rows.map(({ row }) => row));
        }
        placeChildren(container, displayed.map(([id]) => groups.get(id).element));
        return true;
    }

    popup.addEventListener('beforetoggle', ({ newState }) => {
        if (newState === 'open') renderOptions();
    });
    popup.addEventListener('toggle', ({ newState }) => {
        const open = newState === 'open';
        button.setAttribute('aria-expanded', String(open));
        if (open) {
            position();
            const selected = options.querySelector('[aria-pressed="true"]') ?? options.firstElementChild;
            selected.focus();
        }
    });
    popup.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        close();
        button.focus({ preventScroll: true });
    });
    options.addEventListener('click', (event) => {
        const choice = event.target.closest('[data-chat-project-option]');
        if (!choice || !canSelectDraft()) return;
        close();
        const id = choice.dataset.chatProjectOption;
        if (id !== button.dataset.chatProjectSelected) selectDraft(id);
        if (!button.hidden) button.focus({ preventScroll: true });
    });
    window.addEventListener('resize', position);
    window.visualViewport?.addEventListener('resize', position);
    window.visualViewport?.addEventListener('scroll', position);
    document.addEventListener('portal:projects-changed', () => {
        expires = 0;
        pending = undefined;
    });
    return {
        get filterValue() { return selectedFilter; },
        get eventTypeFilter() { return eventType(selectedFilter); },
        choices, close, chooseFilter, load, render, defaultProject, activeProject, canSelectDraft,
        async suggestions(query) {
            await load();
            const search = foldName(query.trim());
            const matches = choices().filter(item => foldName(item.text).includes(search));
            if (!search) return matches;
            const exact = matches.findIndex(item => foldName(item.text) === search);
            if (exact > 0) matches.unshift(...matches.splice(exact, 1));
            return matches;
        },
        suggestion(option, { text, value, icon, workspace }) {
            const emblem = document.createElement('span');
            emblem.className = 'chat-project-context-icon';
            if (value) paintProjectIcon(emblem, icon);
            else emblem.append(buttonDefault.firstElementChild.cloneNode(true));
            const name = document.createElement('strong');
            name.textContent = text;
            option.append(emblem, name);
            if (workspace) {
                const directory = document.createElement('p');
                directory.textContent = workspace;
                option.append(directory);
            }
        },
        revision: (id) => lookup(id)?.revision ?? 0,
        name: (id) => lookup(id)?.name,
        specialistScope(id) {
            if (!id) return '';
            const project = lookup(id);
            return JSON.stringify([id, project?.revision, project?.workspace ?? defaultWorkspace]);
        },
        defaults(thread) {
            const project = lookup(recordId(thread));
            if (!project) return null;
            const values = Object.fromEntries(['model', 'reasoning_effort', 'service_tier'].filter((key) => project[key] != null).map((key) => [key, project[key]]));
            return { values };
        },
        sync(thread, existing, disabled) {
            if (existing || disabled) close();
            const id = recordId(thread);
            const project = lookup(id);
            button.hidden = existing;
            button.disabled = disabled;
            button.dataset.chatProjectSelected = id;
            buttonDefault.hidden = Boolean(id);
            buttonIcon.hidden = !id;
            if (id) paintProjectIcon(buttonIcon, project?.icon);
            button.title = project ? `Projeto da conversa · ${project.name}` : 'Projeto da conversa';
            button.setAttribute('aria-label', button.title);
            const path = project ? (project.workspace ?? defaultWorkspace) || '' : '';
            const name = project?.name || '';
            context.hidden = !project;
            if (project) paintProjectIcon(contextIcon, project.icon);
            if (contextName.textContent !== name) contextName.textContent = name;
            if (contextPath.textContent !== path) contextPath.textContent = path;
            context.title = [name, path].filter(Boolean).join(' · ');
        },
    };
}
