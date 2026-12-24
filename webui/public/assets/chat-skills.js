const skillName = /^[A-Za-z0-9][A-Za-z0-9_-]*(?::[A-Za-z0-9][A-Za-z0-9_-]*)*$/;
const tokenStart = /(?<![\p{L}\p{N}_$/\\.'"-])\$((?:[A-Za-z0-9][A-Za-z0-9_-]*:)*[A-Za-z0-9_-]*)$/u;
const tokenSuffix = /^(?:[A-Za-z0-9_-]|:(?=[A-Za-z0-9]))*/;
const emptySelection = { text: '', picks: [] };
const commands = [
    {
        name: '/goal',
        description: 'Definir ou gerenciar a meta da conversa.',
        parameters: [
            { name: '[meta]', description: 'Escrever o objetivo da meta.', freeText: true },
            { name: 'edit', description: 'Editar o objetivo atual.' },
            { name: 'pause', description: 'Pausar a meta ativa.' },
            { name: 'resume', description: 'Retomar a meta.' },
            { name: 'clear', description: 'Remover a meta da conversa.' },
        ],
    },
    {
        name: '/memoria',
        description: 'Conversar com o agente de memória.',
        parameters: [
            {name: 'ensinar', description: 'Ensinar uma orientação reutilizável.'},
            {name: 'consultar', description: 'Pesquisar regras salvas.'},
            {name: 'corrigir', description: 'Revisar uma preferência.'},
            {name: 'esquecer', description: 'Propor a desativação de uma regra.'},
            {name: 'analisar', description: 'Analisar a conversa atual.'},
            {name: 'revisar', description: 'Diagnosticar duplicidades e conflitos.'},
            {name: 'testar', description: 'Simular a aplicação de regras.'},
        ],
    },
];

function tokenAt(text, caret) {
    const prefix = text.slice(0, caret);
    const match = tokenStart.exec(prefix);
    if (!match || (prefix.match(/(?<!\\)\x60+/g)?.length ?? 0) % 2) return null;
    return {
        start: caret - match[1].length - 1,
        end: caret + tokenSuffix.exec(text.slice(caret))[0].length,
        query: match[1].toLocaleLowerCase('pt-BR'),
    };
}

function projectAt(text, caret) {
    if (/^\s*\/(?:goal|memor(?:y|ia))(?:\s|$)/i.test(text)) return null;
    const prefix = text.slice(0, caret);
    const match = /(?:^|\s)#((?:[\p{L}\p{N}\p{M}_-][\p{L}\p{N}\p{M}\p{Zs}\t_-]*)?)$/u.exec(prefix);
    if (!match || (prefix.match(/(?<!\\)\x60+/g)?.length ?? 0) % 2) return null;
    return { project: true, start: caret - match[1].length - 1,
        end: caret + /^[\p{L}\p{N}\p{M}_-]*/u.exec(text.slice(caret))[0].length, query: match[1] };
}

function commandAt(text, caret, memory) {
    const match = /^([ \t]*)(\/[a-z]*)(?:[ \t]+([a-z]*))?$/i.exec(text.slice(0, caret));
    if (!match) return null;
    const [, leading, typed, argument] = match;
    const end = caret + /^[a-z]*/i.exec(text.slice(caret))[0].length;
    const rest = text.slice(end);
    if (rest && !/^[ \t]/.test(rest)) return null;
    const query = typed.toLowerCase() === '/memory' ? '/memoria' : typed.toLowerCase();
    const available = memory ? commands : commands.filter(item => item.name !== '/memoria');
    let matches;
    if (argument === undefined) {
        matches = available.filter((item) => item.name.startsWith(query));
    } else if (!rest.trim()) {
        const exact = available.find((item) => item.name === query);
        const prefix = argument.toLowerCase();
        matches = exact?.parameters
            .filter((item) => item.name.startsWith(prefix))
            .map((item) => ({
                name: `${exact.name} ${item.name}`,
                description: item.description,
                draft: item.freeText ? `${exact.name} ` : undefined,
            }));
    }
    return matches?.length ? { start: leading.length, end, commands: matches, rootQuery: argument === undefined ? query : null } : null;
}

function updateSelection(thread, text) {
    const old = thread.skillDraft ?? emptySelection;
    if (old.text === text) return old;
    let first = 0;
    let suffix = 0;
    const limit = Math.min(old.text.length, text.length);
    while (first < limit && old.text[first] === text[first]) first++;
    while (suffix < limit - first && old.text.at(-suffix - 1) === text.at(-suffix - 1)) suffix++;
    const replacedEnd = old.text.length - suffix;
    const shift = text.length - old.text.length;
    const picks = [];
    for (const item of old.picks) {
        if (item.end > first && item.start < replacedEnd) continue;
        const position = item.start >= replacedEnd ? shift : 0;
        const start = item.start + position;
        const end = item.end + position;
        const token = tokenAt(text, end);
        if (token?.start === start && token.end === end && text.slice(start, end) === '$' + item.name) {
            picks.push({ ...item, start, end });
        }
    }
    thread.skillDraft = { text, picks };
    return thread.skillDraft;
}

export function bindChatSkills(chat, { input, activeThread, loadCatalogue, specialists, projects, selectDraft }) {
    const panel = chat.querySelector('[data-chat-skill-panel]');
    const feedback = chat.querySelector('[data-chat-skill-feedback]');
    const options = chat.querySelector('[data-chat-skill-options]');
    let thread;
    let context;
    let dismissed;
    let argumentPrefix;
    let choices = [];
    let selected = -1;
    let composing = false;

    function draftKey(owner) {
        return JSON.stringify([owner.id, input.value, input.selectionStart]);
    }

    function hide() {
        context = undefined;
        choices = [];
        selected = -1;
        panel.hidden = true;
        options.replaceChildren();
        input.removeAttribute('aria-activedescendant');
    }

    function setHighlight(index) {
        selected = index;
        for (const option of options.children) {
            option.setAttribute('aria-selected', String(option === options.children[index]));
        }
        const option = options.children[index];
        if (!option) {
            input.removeAttribute('aria-activedescendant');
            return;
        }
        input.setAttribute('aria-activedescendant', option.id);
        option.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }

    function select(index) {
        const item = choices[index];
        const owner = activeThread();
        if (!item || !context || context.thread !== owner || context.text !== input.value) return;
        if (context.project) {
            const { start, end } = context;
            hide();
            if (!projects.canSelectDraft() || projects.activeProject(item.value) !== item.value) return;
            input.setRangeText('', start, end, 'start');
            input.dispatchEvent(new Event('input', { bubbles: true }));
            if ((owner.record.project_id || '') !== item.value) selectDraft(item.value);
            input.focus({ preventScroll: true });
            return;
        }
        if (context.specialists) {
            const mention = context;
            dismissed = context.key;
            hide();
            specialists.select(mention, item);
            return;
        }
        const { start, end, commands: commandChoices } = context;
        const marker = commandChoices ? item.draft ?? item.name : '$' + item.name;
        const openParameters = Boolean(item.parameters && !input.value.slice(end).trim());
        const separator = commandChoices ? (openParameters && end === input.value.length ? ' ' : '')
            : (end === input.value.length || !/\s/u.test(input.value[end]) ? ' ' : '');
        hide();
        input.setRangeText(marker + separator, start, item.draft ? input.value.length : end, 'end');
        if (openParameters) input.setSelectionRange(input.value.length, input.value.length);
        if (commandChoices) {
            argumentPrefix = item.draft ? input.value : undefined;
            dismissed = openParameters ? undefined : draftKey(owner);
        } else updateSelection(owner, input.value).picks.push({ id: item.id, name: item.name, start, end: start + marker.length });
        input.focus({ preventScroll: true });
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    function renderChoices(items, kind = 'skill') {
        choices = items;
        feedback.textContent = items.length ? '' : kind === 'project-mention' ? 'Nenhum projeto encontrado.' : 'Nenhuma skill encontrada.';
        options.replaceChildren(...items.map((item, index) => {
            const option = document.createElement('div');
            option.id = `chat-${kind}-option-${index}`;
            option.setAttribute(`data-chat-${kind}-option`, index);
            option.setAttribute('role', 'option');
            option.setAttribute('aria-selected', 'false');
            if (kind === 'project-mention') {
                projects.suggestion(option, item);
                return option;
            }
            if (kind === 'specialist') {
                specialists.suggestion(option, item);
                return option;
            }
            const name = document.createElement('strong');
            name.textContent = kind === 'command' ? item.name : '$' + item.name;
            option.append(name);
            if (typeof item.scope === 'string' && item.scope) {
                const scope = document.createElement('span');
                scope.className = 'chat-skill-scope';
                scope.textContent = { user: 'Usuário', repo: 'Workspace', system: 'Sistema', admin: 'Administrador', plugin: 'Plugin' }[item.scope] ?? item.scope;
                option.append(scope);
            }
            if (typeof item.description === 'string' && item.description) {
                const description = document.createElement('p');
                description.textContent = item.description;
                option.append(description);
            }
            return option;
        }));
    }

    async function show(current) {
        panel.hidden = false;
        if (current.project) {
            options.setAttribute('aria-label', 'Sugestões de projetos');
            feedback.textContent = 'Consultando projetos…';
            const items = await projects.suggestions(current.query);
            if (context === current) renderChoices(items, 'project-mention');
            return;
        }
        if (current.specialists) {
            options.setAttribute('aria-label', 'Sugestões de especialistas');
            feedback.textContent = 'Consultando especialistas…';
            const items = await specialists.suggestions(current.query);
            if (context === current) renderChoices(items, 'specialist');
            return;
        }
        if (current.commands) {
            options.setAttribute('aria-label', 'Sugestões de comandos');
            renderChoices(current.commands, 'command');
            return;
        }
        options.setAttribute('aria-label', 'Sugestões de skills');
        feedback.textContent = 'Consultando skills…';
        options.replaceChildren();
        let catalogue;
        try {
            catalogue = await loadCatalogue();
        } catch {
            if (context === current) feedback.textContent = 'Não foi possível consultar as skills. Edite a referência para tentar novamente.';
            return;
        }
        if (context !== current) return;
        if (catalogue.skills?.available !== true) {
            feedback.textContent = 'O Codex configurado não disponibilizou a lista de skills.';
            return;
        }
        const available = (Array.isArray(catalogue.skills.items) ? catalogue.skills.items : [])
            .filter((item) => typeof item?.id === 'string' && typeof item.name === 'string' && skillName.test(item.name)
                && (item.name.toLocaleLowerCase('pt-BR').includes(current.query)
                    || (typeof item.description === 'string' && item.description.toLocaleLowerCase('pt-BR').includes(current.query))))
            .slice(0, 10);
        renderChoices(available);
    }

    function refresh() {
        if (!thread || input.disabled || input.readOnly || composing || document.activeElement !== input
            || input.selectionStart !== input.selectionEnd
            || (argumentPrefix && input.value.startsWith(argumentPrefix) && input.selectionStart >= argumentPrefix.length)) {
            hide();
            return;
        }
        const command = commandAt(input.value, input.selectionStart, chat.hasAttribute('data-chat-memory-enabled'));
        const token = command ?? specialists?.mention(input.value, input.selectionStart)
            ?? (projects.canSelectDraft() ? projectAt(input.value, input.selectionStart) : null)
            ?? (/^\s*\/goal(?:\s|$)/iu.test(input.value) ? null : tokenAt(input.value, input.selectionStart));
        if (!token || (!command && updateSelection(thread, input.value).picks.some((item) => item.start === token.start && item.end === token.end))) {
            hide();
            return;
        }
        const key = draftKey(thread);
        if (context?.key === key || dismissed === key) return;
        hide();
        context = { ...token, key, thread, text: input.value };
        void show(context);
    }

    input.addEventListener('focus', refresh);
    input.addEventListener('blur', hide);
    input.addEventListener('click', refresh);
    input.addEventListener('selectionchange', refresh);
    input.addEventListener('compositionstart', () => { composing = true; hide(); });
    input.addEventListener('compositionend', () => { composing = false; refresh(); });
    options.addEventListener('pointerdown', (event) => event.preventDefault());
    options.addEventListener('click', (event) => {
        const option = event.target.closest('[role="option"]');
        if (option?.parentElement === options) select([...options.children].indexOf(option));
    });

    function keydown(event) {
        if (!context || composing || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
        const { key } = event;
        if (key === 'Escape') {
            dismissed = context.key;
            hide();
        } else if (choices.length && (key === 'ArrowDown' || key === 'ArrowUp')) {
            setHighlight((selected < 0 ? (key === 'ArrowDown' ? 0 : choices.length - 1)
                : selected + choices.length + (key === 'ArrowDown' ? 1 : -1)) % choices.length);
        } else if (key === 'Enter' && selected < 0 && choices.length && (context.specialists || (context.project && context.query.trim()))) {
            select(0);
        } else if (key === 'Enter' && selected < 0 && context.rootQuery) {
            const exact = choices.findIndex((item) => item.name === context.rootQuery);
            if (exact < 0 && choices.length !== 1) return false;
            select(Math.max(exact, 0));
        } else if (selected >= 0 && (key === 'Enter' || key === 'Tab')) {
            select(selected);
        } else return false;
        event.preventDefault();
        return true;
    }

    function sync(owner) {
        if (owner !== thread) {
            thread = owner;
            dismissed = undefined;
            argumentPrefix = undefined;
            hide();
        }
        if (!thread || input.disabled || input.readOnly || (context?.project && !projects.canSelectDraft())) hide();
    }

    return {
        sync, hide, keydown,
        refreshMention() {
            sync(activeThread());
            if (context?.specialists) hide();
            refresh();
        },
        preserve: updateSelection,
        update(owner) {
            if (dismissed !== draftKey(owner)) dismissed = undefined;
            if (argumentPrefix && !input.value.startsWith(argumentPrefix)) argumentPrefix = undefined;
            updateSelection(owner, input.value);
            refresh();
        },
        selection(owner) {
            return [...new Set(updateSelection(owner, input.value).picks.map((item) => item.id))];
        },
        async recover(owner, ids, text) {
            delete owner.skillDraft;
            if (!Array.isArray(ids) || !ids.length) return true;
            let catalogue;
            try { catalogue = await loadCatalogue(); } catch { return false; }
            const items = catalogue.skills?.items;
            if (!Array.isArray(items)) return false;
            const picks = [];
            for (const id of ids) {
                const name = items.find((item) => item?.id === id)?.name;
                if (typeof name !== 'string' || !skillName.test(name)) continue;
                for (const match of text.matchAll(/\$[A-Za-z0-9][A-Za-z0-9_-]*(?::[A-Za-z0-9][A-Za-z0-9_-]*)*/g)) {
                    if (match[0] !== '$' + name || picks.some((item) => item.start === match.index)) continue;
                    const end = match.index + match[0].length;
                    if (tokenAt(text, end)?.start !== match.index) continue;
                    picks.push({ id, name, start: match.index, end });
                    break;
                }
            }
            owner.skillDraft = { text, picks };
            return picks.length === ids.length;
        },
        reset(owner) {
            delete owner.skillDraft;
            if (owner === thread) argumentPrefix = undefined;
        },
    };
}
