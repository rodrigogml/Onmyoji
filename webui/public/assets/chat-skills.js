const skillName = /^[A-Za-z0-9][A-Za-z0-9_-]*(?::[A-Za-z0-9][A-Za-z0-9_-]*)*$/;
const tokenStart = /(?<![\p{L}\p{N}_$/\\.'"-])\$([A-Za-z0-9_:-]*)$/u;
const tokenSuffix = /^(?:[A-Za-z0-9_-]|:(?=[A-Za-z0-9]))*/;
const emptySelection = { text: '', picks: [] };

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

export function bindChatSkills(chat, { input, activeThread, loadCatalogue }) {
    const panel = chat.querySelector('[data-chat-skill-panel]');
    const feedback = chat.querySelector('[data-chat-skill-feedback]');
    const options = chat.querySelector('[data-chat-skill-options]');
    let thread;
    let context;
    let dismissed;
    let choices = [];
    let selected = -1;
    let composing = false;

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
        const { start, end } = context;
        const marker = '$' + item.name;
        const separator = end === input.value.length || !/\s/u.test(input.value[end]) ? ' ' : '';
        hide();
        input.setRangeText(marker + separator, start, end, 'end');
        updateSelection(owner, input.value).picks.push({ id: item.id, name: item.name, start, end: start + marker.length });
        input.focus({ preventScroll: true });
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    async function show(current) {
        feedback.textContent = 'Consultando skills…';
        options.replaceChildren();
        panel.hidden = false;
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
        choices = (Array.isArray(catalogue.skills.items) ? catalogue.skills.items : [])
            .filter((item) => typeof item?.id === 'string' && typeof item.name === 'string' && skillName.test(item.name)
                && (item.name.toLocaleLowerCase('pt-BR').includes(current.query)
                    || (typeof item.description === 'string' && item.description.toLocaleLowerCase('pt-BR').includes(current.query))))
            .slice(0, 10);
        feedback.textContent = choices.length ? '' : 'Nenhuma skill encontrada.';
        options.replaceChildren(...choices.map((item, index) => {
            const option = document.createElement('div');
            option.id = 'chat-skill-option-' + index;
            option.dataset.chatSkillOption = index;
            option.setAttribute('role', 'option');
            option.setAttribute('aria-selected', 'false');
            const name = document.createElement('strong');
            name.textContent = '$' + item.name;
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

    function refresh() {
        if (!thread || input.disabled || input.readOnly || composing || document.activeElement !== input
            || input.selectionStart !== input.selectionEnd || /^\s*\/goal(?:\s|$)/iu.test(input.value)) {
            hide();
            return;
        }
        const token = tokenAt(input.value, input.selectionStart);
        if (!token || updateSelection(thread, input.value).picks.some((item) => item.start === token.start && item.end === token.end)) {
            hide();
            return;
        }
        const key = JSON.stringify([thread.id, input.value, input.selectionStart]);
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
        const option = event.target.closest('[data-chat-skill-option]');
        if (option) select(Number(option.dataset.chatSkillOption));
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
            hide();
        }
        if (!thread || input.disabled || input.readOnly) hide();
    }

    return {
        sync, hide, keydown,
        update(owner) {
            dismissed = undefined;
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
        reset(owner) { delete owner.skillDraft; },
    };
}
