import { messageTextLimit } from './chat-shared-content.js';

const fold = text => text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('pt-BR');
const matches = (person, query) => fold(person.name + ' ' + person.specialist_id).includes(fold(query));
const typeName = type => ({production: 'Produção', audit: 'Auditoria'})[type] || type;
const category = person => person.category || 'Sem categoria';

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}

function action(text, handler, className) {
    const node = element('button', text, className);
    node.type = 'button';
    node.onclick = handler;
    return node;
}

export function specialistFields(thread) {
    const state = thread.specialistDraft;
    const target = state?.target;
    if (!target) return state?.retained ? {specialist_prompt: true} : {};
    if (target.continue_from_message_id) return {continue_from_message_id: target.continue_from_message_id};
    return {specialist_id: target.specialist_id, work_id: target.work_id};
}

export function afterSpecialistSend(thread) {
    const state = thread.specialistDraft;
    if (!state?.keep || !state.target) return null;
    const {specialist_id, work_id, name} = state.target;
    return {keep: true, target: {specialist_id, work_id, name}};
}

export function specialistMention(text, caret) {
    const prefix = text.slice(0, caret);
    if (/^\s*\/(?:goal|memor(?:y|ia))(?:\s|$)/i.test(text)) return null;
    const match = /(?:^|\s)@([\p{L}\p{N}\p{M}_-]*)$/u.exec(prefix);
    if (!match || (prefix.match(/(?<!\\)\x60+/g)?.length ?? 0) % 2) return null;
    return {specialists: true, start: caret - match[1].length - 1,
        end: caret + /^[\p{L}\p{N}\p{M}_-]*/u.exec(text.slice(caret))[0].length, query: match[1]};
}

// Só um trecho cuja posição e conteúdo permanecem verificáveis pode ser retirado.
export function updateSpecialistPrompt(thread, text) {
    const state = thread.specialistDraft;
    if (!state || thread.draft === text) return;
    if (!text) {
        thread.specialistDraft = state.target ? {target: state.target, keep: state.keep} : null;
        return;
    }
    if (!state.block || state.edited) return;
    const previous = thread.draft;
    const shift = text.length - previous.length;
    if (text.startsWith(previous.slice(0, state.start + state.block.length))) return;
    if (text.endsWith(previous.slice(state.start))) {
        thread.specialistDraft = {...state, start: state.start + shift};
    } else {
        thread.specialistDraft = {...state, edited: true};
    }
}

export function bindChatSpecialists(chat, {input, request, activeThread, changeFilter, changed, profilesChanged, preserveSkills, refreshMention, alert}) {
    const find = key => chat.querySelector('[data-specialist-' + key + ']');
    const button = find('open');
    const dialog = find('dialog');
    const icon = find('icon');
    const defaultIcon = icon.firstElementChild;
    const destination = element('span', null, 'specialist-destination');
    destination.setAttribute('role', 'status');
    input.before(destination);
    const filter = find('filter');
    const header = find('header');
    const search = find('search');
    const type = find('type');
    const cards = find('cards');
    const keep = find('keep');
    const clean = find('clean');
    const apply = find('apply');
    const warning = find('warning');
    const sections = ['current', 'gallery', 'works', 'confirm-remove'];
    let people = [];
    let enabled = false;
    let loaded = false;
    let pending;
    let failed = false;
    let expires = 0;
    let panel;
    let knownParticipants = '';
    let profiles = '';

    function lookup(target) {
        return people.find(item => item.specialist_id === target?.specialist_id);
    }

    function portrait(person) {
        const avatar = element('span', null, 'specialist-portrait');
        avatar.setAttribute('aria-hidden', 'true');
        const current = lookup(person);
        const initials = person.name.trim().split(/\s+/u).slice(0, 2).map(word => word[0]).join('').toUpperCase();
        const revision = current?.profile_revision ?? person.profile_revision;
        if (revision === null || (loaded && !current)) {
            avatar.textContent = initials;
        } else {
            const image = element('img');
            image.alt = '';
            image.loading = 'lazy';
            image.onerror = () => { avatar.textContent = initials; };
            image.src = '/api/specialists/' + encodeURIComponent(person.specialist_id) + '/profile'
                + (revision ? '?v=' + encodeURIComponent(revision) : '');
            avatar.append(image);
        }
        return avatar;
    }

    function key(person) {
        return person ? [person.specialist_id, person.name, lookup(person)?.profile_revision, loaded].join('|') : '';
    }

    function overlay(container, person) {
        const prev = container.querySelector('[data-specialist-overlay]');
        if (prev?.dataset.specialistOverlay === key(person)) return;
        prev?.remove();
        if (!person) return;
        const badge = portrait(person);
        badge.dataset.specialistOverlay = key(person);
        badge.title = 'Última resposta de ' + person.name;
        badge.removeAttribute('aria-hidden');
        badge.setAttribute('aria-label', badge.title);
        badge.setAttribute('role', 'img');
        container.append(badge);
    }

    function sync(thread) {
        if (panel && panel.owner !== thread) dialog.close();
        const state = thread.specialistDraft;
        const target = state?.target;
        const person = lookup(target);
        const unavailable = target && loaded && (!enabled || !person?.works.some(work => work.work_id === target.work_id));
        button.hidden = !enabled && !target;
        button.disabled = input.disabled || input.readOnly;
        const name = person?.name || target?.name;
        const label = target ? (unavailable ? 'Indisponível · ' : '') + name + ' · ' + target.work_id : 'Especialistas';
        const notification = target ? (target.continue_from_message_id ? 'Continuar com ' : 'Para ') + label : '';
        if (destination.textContent !== notification) destination.textContent = notification;
        button.title = label + (target?.continue_from_message_id ? ' · Continuação' : '') + (state?.keep ? ' · Manter selecionado' : '');
        button.setAttribute('aria-label', button.title);
        button.toggleAttribute('data-specialist-unavailable', Boolean(unavailable));
        button.toggleAttribute('data-specialist-selected', Boolean(target));
        button.toggleAttribute('data-specialist-pinned', Boolean(state?.keep));
        if (find('label').textContent !== label) find('label').textContent = label;
        if (icon.dataset.key !== key(target)) {
            icon.dataset.key = key(target);
            icon.replaceChildren(target ? portrait(target) : defaultIcon);
        }
        const last = thread.record.last_specialist;
        header.hidden = !last;
        if (last) {
            const source = thread.control.querySelector('[data-chat-thread-project-icon]:not([hidden]) svg, [data-chat-thread-email-icon]:not([hidden]) svg, [data-chat-thread-default-icon]:not([hidden]) svg');
            const holder = find('conversation-icon');
            if (source && !source.isEqualNode(holder.firstElementChild)) holder.replaceChildren(source.cloneNode(true));
            overlay(header, last);
        }
        find('filter-label').hidden = !enabled && !filter.value && filter.options.length === 3;
    }

    function activate() {
        if (enabled) return;
        enabled = true;
        expires = 0;
        sync(activeThread());
        refreshMention();
    }

    function load(force = false) {
        if (pending) return pending;
        if (!force && Date.now() < expires) return Promise.resolve();
        pending = request('/api/specialists', undefined, 'GET', {timeoutMs: 20000, priority: 'low'})
            .then(data => {
                if (typeof data.enabled !== 'boolean' || !Array.isArray(data.specialists)) throw new Error('invalid_catalogue');
                const changed = enabled !== data.enabled;
                people = data.specialists;
                enabled = data.enabled;
                loaded = true;
                failed = false;
                expires = Date.now() + 30000;
                sync(activeThread());
                if (changed) refreshMention();
                const revisions = JSON.stringify(people.map(person => [person.specialist_id, person.profile_revision]));
                if (profiles !== revisions) profilesChanged();
                profiles = revisions;
            }).catch(() => {
                failed = true;
                expires = Date.now() + 5000;
            }).finally(() => { pending = null; });
        return pending;
    }

    function bio(person, workCount) {
        const detail = element('span', null, 'specialist-detail');
        detail.append(element('strong', person.name), element('small',
            category(person) + (workCount === undefined ? ' · ' + person.specialist_id
                : ' · ' + workCount + (workCount === 1 ? ' trabalho' : ' trabalhos'))));
        if (person.description) detail.append(element('span', person.description));
        return [portrait(person), detail];
    }

    function renderCards() {
        const compatible = person => person.works.filter(work => !type.value || work.category === type.value);
        const filtered = people.filter(person => matches(person, search.value.trim()) && compatible(person).length);
        const groups = [...new Set(people.map(category))].sort();
        const buttons = ['', ...groups].map(group => {
            const count = group ? filtered.filter(person => category(person) === group).length : filtered.length;
            const control = action((group || 'Todas') + ' · ' + count, () => {
                panel.category = group;
                renderCards();
                find('categories').querySelector('[aria-pressed="true"]').focus();
            });
            control.setAttribute('aria-pressed', String(group === panel.category));
            return control;
        });
        find('categories').replaceChildren(...buttons);
        const selected = filtered.filter(person => !panel.category || category(person) === panel.category);
        cards.replaceChildren(...selected.map(person => {
            const control = action('', () => {
                panel.previous = {control, top:find('body').scrollTop};
                showWorks(person, compatible(person));
            }, 'specialist-card');
            control.dataset.specialistCard = person.specialist_id;
            control.append(...bio(person, compatible(person).length));
            return control;
        }));
        find('retry').hidden = !failed;
        find('empty').textContent = failed ? 'Não foi possível atualizar o catálogo.'
            : !enabled ? 'Especialistas desabilitados.' : !people.length ? 'Nenhum especialista disponível. Verifique as pastas nas configurações.'
            : !selected.length ? 'Nenhum especialista corresponde à busca.' : '';
    }

    function warn(message) {
        warning.hidden = !message;
        warning.textContent = message;
    }

    function stage(name, label, confirm = '') {
        panel.stage = name;
        find('heading').textContent = label;
        sections.forEach(section => { find(section).hidden = section !== name; });
        find('back').hidden = name === 'current' || (name === 'gallery' && !panel.manage);
        find('clean-option').hidden = true;
        apply.hidden = !confirm;
        apply.disabled = false;
        apply.textContent = confirm;
        find('body').scrollTop = 0;
        warn('');
    }

    function previousPrompt() {
        const state = panel.owner.specialistDraft;
        if (!state?.block) return;
        clean.checked = !state.edited && panel.text.startsWith(state.block, state.start);
        find('clean-option').hidden = !clean.checked;
        if (!clean.checked) warn('O prompt anterior foi editado. Seu texto será preservado. Revise o pedido antes de enviar.');
    }

    function gallery(back = false) {
        stage('gallery', 'Especialistas');
        if (back && panel.previous) {
            find('body').scrollTop = panel.previous.top;
            panel.previous.control.focus({preventScroll: true});
            return;
        }
        type.replaceChildren(new Option('Todos os tipos', ''), ...[...new Set(people.flatMap(person =>
            person.works.map(work => work.category)))].sort().map(item => new Option(typeName(item), item)));
        search.value = panel.mention?.query || '';
        panel.category = '';
        renderCards();
        search.focus();
    }

    function current() {
        stage('current', 'Especialista selecionado', 'Concluir');
        const {target} = panel.owner.specialistDraft;
        const person = lookup(target);
        const work = person?.works.find(item => item.work_id === target.work_id);
        find('bio').replaceChildren(...bio(person || target));
        find('current-work').textContent = [target.work_id, work?.description].filter(Boolean).join(' · ');
        find('switch').disabled = !enabled;
        find('switch-work').disabled = !person;
        find('reinsert').disabled = !work;
        if (!work || !enabled) warn('O trabalho está indisponível. Troque ou remova a seleção para enviar a outro destinatário.');
        keep.focus();
    }

    function showWorks(person, works) {
        stage('works', 'Escolher trabalho', 'Usar trabalho');
        panel.person = person;
        panel.work = null;
        find('work-bio').replaceChildren(...bio(person));
        find('preview').hidden = true;
        find('all-works').hidden = works.length === person.works.length;
        apply.disabled = true;
        const buttons = works.map(work => {
            const control = action('', () => {
                panel.work = work;
                for (const option of buttons) option.setAttribute('aria-pressed', String(option === control));
                find('preview').hidden = false;
                find('prompt').textContent = work.prompt;
                find('missing').textContent = work.missing?.length ? 'Entradas a completar · ' + work.missing.join(', ') : '';
                apply.disabled = false;
            }, 'specialist-work');
            control.dataset.specialistWork = work.work_id;
            control.append(element('strong', work.description), element('small', typeName(work.category) + ' · ' + work.work_id));
            control.setAttribute('aria-pressed', 'false');
            return control;
        });
        find('work-list').replaceChildren(...buttons);
        if (buttons.length === 1) buttons[0].click();
        previousPrompt();
        buttons[0]?.focus({preventScroll: true});
    }

    async function open(mention = null, person = null) {
        if (input.disabled || input.readOnly || dialog.open) return;
        const owner = activeThread();
        const context = {owner, text: input.value, mention, manage: !mention && Boolean(owner.specialistDraft?.target)};
        panel = context;
        keep.checked = Boolean(owner.specialistDraft?.keep);
        stage('gallery', 'Especialistas');
        cards.replaceChildren();
        find('categories').replaceChildren();
        find('empty').textContent = 'Consultando especialistas…';
        find('retry').hidden = true;
        search.disabled = type.disabled = true;
        dialog.showModal();
        await load(!mention || failed);
        if (context !== panel || !dialog.open) return;
        search.disabled = type.disabled = false;
        if (context.manage) return current();
        gallery();
        if (person) {
            const available = lookup(person);
            if (available) showWorks(available, available.works);
        }
    }

    function setSelection(owner, state, text = input.value) {
        const previous = JSON.stringify(specialistFields(owner));
        owner.specialistDraft = state;
        if (text !== owner.draft || previous !== JSON.stringify(specialistFields(owner))) changed(owner);
        owner.draft = text;
        input.value = text;
        input.dispatchEvent(new Event('input', {bubbles:true}));
        input.focus({preventScroll:true});
        input.setSelectionRange(text.length, text.length);
    }

    function confirm() {
        const {owner, text, mention, stage: mode, work, person} = panel;
        if (owner !== activeThread() || text !== input.value || input.readOnly) {
            warn('O rascunho mudou. Cancele e abra os especialistas de novo.');
            return;
        }
        const state = owner.specialistDraft;
        if (mode === 'current') {
            dialog.close();
            setSelection(owner, {...state, keep:keep.checked});
            return;
        }
        const remove = mode === 'confirm-remove';
        if (!remove && !work) return;
        const erase = !find('clean-option').hidden && clean.checked && text.startsWith(state.block, state.start);
        const spans = [];
        if (erase) spans.push({start:state.start, end:state.start + state.block.length});
        if (mention && mention.text === text && !spans.some(span => span.start < mention.end && span.end > mention.start)) spans.push(mention);
        let value = text;
        const changes = [];
        for (const {start, end} of spans.sort((a, b) => b.start - a.start)) {
            value = value.slice(0, start) + value.slice(end);
            changes.push(value);
        }
        const retained = Boolean(value && (state?.retained || state?.block && !erase));
        const block = remove ? '' : (value && !value.endsWith('\n') ? '\n' : '') + work.prompt.replace(/\r\n?/g, '\n');
        if (Array.from(value + block).length > messageTextLimit) {
            warn('O texto com o prompt ultrapassa ' + messageTextLimit.toLocaleString('pt-BR') + ' caracteres. Reduza o rascunho antes de inserir.');
            return;
        }
        for (const step of changes) preserveSkills(owner, step);
        const target = remove ? null : {specialist_id: person.specialist_id, name: person.name, work_id: work.work_id};
        const next = target ? {target, keep: keep.checked, block, start:value.length, retained} : retained ? {retained:true} : null;
        dialog.close();
        setSelection(owner, next, value + block);
    }

    function resume(item) {
        const owner = activeThread();
        if (input.disabled || input.readOnly || owner.record.archived) return;
        const state = owner.specialistDraft;
        const target = {...item.specialist, continue_from_message_id:item.id};
        if (state?.block) alert(owner, 'O texto do rascunho foi mantido. Revise o pedido antes de continuar com ' + target.name + '.');
        setSelection(owner, {target, keep: Boolean(state?.keep), retained: Boolean(state?.block || state?.retained)});
        void load(true);
    }

    button.onclick = () => void open();
    find('cancel').onclick = find('close').onclick = () => dialog.close();
    // Um novo diálogo pode ter sido aberto antes de o navegador entregar o fechamento anterior.
    dialog.addEventListener('close', () => { if (!dialog.open) panel = null; });
    search.oninput = type.onchange = renderCards;
    find('retry').onclick = async () => { await load(true); if (panel?.stage === 'gallery') gallery(); };
    find('all-works').onclick = () => showWorks(panel.person, panel.person.works);
    find('switch').onclick = () => gallery();
    find('switch-work').onclick = () => {
        const person = lookup(panel.owner.specialistDraft.target);
        panel.previous = null;
        showWorks(person, person.works);
    };
    find('reinsert').onclick = () => {
        const target = panel.owner.specialistDraft.target;
        const person = lookup(target);
        panel.previous = null;
        showWorks(person, person.works.filter(item => item.work_id === target.work_id));
        clean.checked = false;
        apply.textContent = 'Inserir novamente';
    };
    find('remove').onclick = () => {
        stage('confirm-remove', 'Remover especialista', 'Remover especialista');
        previousPrompt();
        apply.focus();
    };
    find('back').onclick = () => {
        if (panel.stage === 'works' && (!panel.manage || panel.previous)) gallery(true);
        else current();
    };
    apply.onclick = confirm;
    filter.onchange = () => {
        chat.querySelector('[data-chat-filter-open]').toggleAttribute('data-specialist-filtered', Boolean(filter.value));
        chat.querySelector('[data-chat-project-filter]').hidePopover();
        changeFilter();
    };

    return {
        sync, load, activate,
        close() { if (dialog.open) dialog.close(); },
        get filtering() { return Boolean(filter.value); },
        addFilters(params) {
            if (filter.value.startsWith('id:')) params.set('specialist_id', filter.value.slice(3));
            else if (filter.value) params.set('has_specialist', String(filter.value === 'with'));
        },
        participants(items = []) {
            const encoded = JSON.stringify(items.map(item => [item.specialist_id, item.name]));
            if (knownParticipants === encoded) return;
            knownParticipants = encoded;
            const selected = filter.value;
            filter.options.length = 3;
            for (const person of items) filter.add(new Option(person.name, 'id:' + person.specialist_id));
            if (selected && ![...filter.options].some(option => option.value === selected)) filter.add(new Option(selected.slice(3), selected));
            filter.value = selected;
            find('filter-label').hidden = !enabled && !selected && !items.length;
        },
        mention(text, caret) { return enabled ? specialistMention(text, caret) : null; },
        async suggestions(query) {
            await load(failed);
            if (failed) return [{gallery:true, name:'Não foi possível carregar os especialistas. Tentar novamente'}];
            return [...people.filter(person => matches(person, query)), {gallery:true, name:'Ver galeria e categorias'}];
        },
        suggestion(option, item) {
            if (item.gallery) option.append(element('strong', item.name));
            else option.append(...bio(item, item.works.length));
        },
        select(mention, item) { void open(mention, item.gallery ? null : item); },
        threadIcon(thread) { overlay(thread.row.querySelector('.chat-thread-avatar'), thread.record.last_specialist); },
        author(entry, item, archived) {
            const person = item.specialist;
            if (!person) return;
            const assistant = item.role === 'assistant';
            const holder = entry.node.querySelector('.chat-message-avatar');
            if (assistant && holder.dataset.key !== key(person)) {
                holder.dataset.key = key(person);
                holder.replaceChildren(portrait(person));
            }
            const byline = entry.node.querySelector('.chat-message-meta strong');
            const text = (assistant ? '' : 'Você → ') + person.name + ' · ' + person.work_id;
            if (byline.textContent !== text) byline.textContent = text;
            if (!assistant || item.intermediate || item.state !== 'completed') return;
            if (!entry.continueWith) {
                entry.continueWith = action('Continuar com ' + person.name, () => resume(entry.item), 'chat-message-retry specialist-continue');
                entry.node.querySelector('.chat-message-actions').append(entry.continueWith);
            }
            entry.continueWith.hidden = Boolean(archived);
        },
        activity(node, person) {
            if (!person) return;
            const holder = node.querySelector('.chat-message-avatar');
            if (holder.dataset.key === key(person)) return;
            holder.dataset.key = key(person);
            holder.replaceChildren(portrait(person));
            node.querySelector('summary span').textContent = 'Log do Trabalho · ' + person.name;
        },
    };
}
