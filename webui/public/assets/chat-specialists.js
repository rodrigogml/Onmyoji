import { messageTextLimit } from './chat-shared-content.js';

const fold = text => text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('pt-BR');
const matches = (person, query) => fold(person.name + ' ' + person.specialist_id).includes(fold(query));
const typeName = type => ({production: 'Produção', audit: 'Auditoria'})[type] || type;
const category = person => person.category || 'Sem categoria';
const samePerson = (a, b) => a?.specialist_id === b?.specialist_id && a?.specialist_project_id === b?.specialist_project_id;
const mentionName = /^[\p{L}\p{N}\p{M}\p{Zs}\t_-]*$/u;

export const sameSpecialist = (a, b) => samePerson(a, b) && a?.work_id === b?.work_id;

export function specialistName(person, showGlobal = false) {
    return person.name + (person.specialist_project_id ? ' · Projeto' : showGlobal ? ' · Global' : '');
}

export function specialistLabel(person, showGlobal = false) {
    return [specialistName(person, showGlobal), person.work_id].filter(Boolean).join(' · ');
}

export function specialistSelection(person) {
    const fields = {specialist_id: person.specialist_id};
    if (person.specialist_project_id) fields.specialist_project_id = person.specialist_project_id;
    if (person.work_id != null) fields.work_id = person.work_id;
    return fields;
}

function draftTarget(person, workId) {
    const target = {specialist_id: person.specialist_id, name: person.name, work_id: workId ?? null};
    if (person.specialist_project_id) target.specialist_project_id = person.specialist_project_id;
    return target;
}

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
    return specialistSelection(target);
}

export function afterSpecialistSend(thread) {
    const state = thread.specialistDraft;
    if (!state?.target) return null;
    return {target: draftTarget(state.target, state.target.work_id)};
}

export function specialistMention(text, caret, agentName = '') {
    const prefix = text.slice(0, caret);
    if (/^\s*\/(?:goal|memor(?:y|ia))(?:\s|$)/i.test(text)) return null;
    const start = prefix.lastIndexOf('@');
    if (start < 0 || (start > 0 && !/\s/u.test(prefix[start - 1]))
        || (prefix.match(/(?<!\\)\x60+/g)?.length ?? 0) % 2) return null;
    const query = prefix.slice(start + 1);
    if (!mentionName.test(query)) return null;
    const name = fold(agentName);
    if (!/^[\p{L}\p{N}\p{M}_-]*$/u.test(query) && !name.startsWith(fold(query))) return null;
    const end = caret + /^[\p{L}\p{N}\p{M}_-]*/u.exec(text.slice(caret))[0].length;
    const nameEnd = start + 1 + agentName.length;
    const agentEnd = name && mentionName.test(agentName) && end <= nameEnd && name === fold(text.slice(start + 1, nameEnd))
        && !/^[\p{L}\p{N}\p{M}_-]/u.test(text.slice(nameEnd)) ? nameEnd : end;
    return {specialists: true, start, end, agentEnd, query};
}

// Só um trecho cuja posição e conteúdo permanecem verificáveis pode ser retirado.
export function updateSpecialistPrompt(thread, text) {
    const state = thread.specialistDraft;
    if (!state || thread.draft === text) return;
    if (!text) {
        thread.specialistDraft = state.target ? {target: state.target} : null;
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

function intactPrompt(state, text) {
    return Boolean(state?.block && !state.edited && text.startsWith(state.block, state.start));
}

function removePrompt(state, text) {
    return text.slice(0, state.start) + text.slice(state.start + state.block.length);
}

export function bindChatSpecialists(chat, {input, request, activeThread, projects, changeFilter, changed, profilesChanged, preserveSkills, refreshMention}) {
    const find = key => chat.querySelector('[data-specialist-' + key + ']');
    const button = find('open');
    const dialog = find('dialog');
    const icon = find('icon');
    const defaultIcon = icon.firstElementChild;
    const destination = element('span', null, 'specialist-destination');
    destination.setAttribute('role', 'status');
    input.before(destination);
    const filter = find('filter');
    const search = find('search');
    const type = find('type');
    const cards = find('cards');
    const clean = find('clean');
    const apply = find('apply');
    const withoutWork = find('without-work');
    const warning = find('warning');
    const sections = ['current', 'gallery', 'works', 'confirm-remove', 'recover'];
    const agent = {agent: true, name: chat.dataset.chatAgent};
    const agentAvatar = chat.querySelector('[data-chat-message-template="assistant"]').content.querySelector('.chat-message-avatar');
    let scope;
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
        return people.find(item => samePerson(item, target));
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
            const params = new URLSearchParams();
            if (person.specialist_project_id) params.set('project_id', person.specialist_project_id);
            if (revision) params.set('v', revision);
            image.src = '/api/specialists/' + encodeURIComponent(person.specialist_id) + '/profile'
                + (params.size ? '?' + params : '');
            avatar.append(image);
        }
        return avatar;
    }

    function key(person) {
        return person ? [person.specialist_id, person.specialist_project_id, person.name, lookup(person)?.profile_revision, loaded].join('|') : '';
    }

    function avatar(node, person) {
        if (!person) return;
        const holder = node.querySelector('.chat-message-avatar');
        if (holder.dataset.key === key(person)) return;
        holder.dataset.key = key(person);
        holder.replaceChildren(portrait(person));
    }

    function sync(thread) {
        if (scope !== projects.specialistScope(thread.record.project_id)) {
            void load();
            refreshMention();
        }
        if (panel && panel.owner !== thread) dialog.close();
        const state = thread.specialistDraft;
        const target = state?.target;
        const person = lookup(target);
        const unavailable = target && loaded && (!enabled || !person
            || (target.work_id != null && !person.works.some(work => work.work_id === target.work_id)));
        button.hidden = !enabled && !target;
        button.disabled = input.disabled || input.readOnly;
        const name = person?.name || target?.name;
        const label = target ? (unavailable ? 'Indisponível · ' : '') + specialistLabel({...target, name}, Boolean(thread.record.project_id)) : 'Especialistas';
        const notification = target ? (target.continue_from_message_id ? 'Continuar com ' : 'Para ') + label : '';
        if (destination.textContent !== notification) destination.textContent = notification;
        button.title = label + (target?.continue_from_message_id ? ' · Continuação' : '');
        button.setAttribute('aria-label', button.title);
        button.toggleAttribute('data-specialist-unavailable', Boolean(unavailable));
        button.toggleAttribute('data-specialist-selected', Boolean(target));
        if (icon.dataset.key !== key(target)) {
            icon.dataset.key = key(target);
            icon.replaceChildren(target ? portrait(target) : defaultIcon);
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
        const project = activeThread().record.project_id;
        const nextScope = projects.specialistScope(project);
        if (nextScope !== scope) {
            if (dialog.open) dialog.close();
            scope = nextScope;
            pending = null;
            people = [];
            profiles = '';
            loaded = failed = false;
            expires = 0;
        }
        if (pending) return pending;
        if (!force && Date.now() < expires) return Promise.resolve();
        const path = '/api/specialists' + (project ? '?project_id=' + encodeURIComponent(project) : '');
        const loading = request(path, undefined, 'GET', {timeoutMs: 20000, priority: 'low'})
            .then(data => {
                if (pending !== loading) return;
                if (typeof data.enabled !== 'boolean' || !Array.isArray(data.specialists)) throw new Error('invalid_catalogue');
                const changed = enabled !== data.enabled;
                people = data.specialists;
                enabled = data.enabled;
                loaded = true;
                failed = false;
                expires = Date.now() + 30000;
                sync(activeThread());
                const revisions = JSON.stringify(people.map(person => [
                    person.specialist_id, person.specialist_project_id, person.revision, person.profile_revision,
                ]));
                if (profiles !== revisions) profilesChanged();
                if (changed || profiles !== revisions) refreshMention();
                profiles = revisions;
            }).catch(() => {
                if (pending !== loading) return;
                failed = true;
                expires = Date.now() + 5000;
            }).finally(() => { if (pending === loading) pending = null; });
        pending = loading;
        return loading;
    }

    function bio(person, workCount) {
        const detail = element('span', null, 'specialist-detail');
        detail.append(element('strong', specialistName(person, Boolean(activeThread().record.project_id))), element('small',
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
                if (panel.mention) return selectMention(panel.mention, person);
                panel.previous = {control, top:find('body').scrollTop};
                showWorks(person, compatible(person));
            }, 'specialist-card');
            control.dataset.specialistCard = person.specialist_id;
            if (person.specialist_project_id) control.dataset.specialistProject = person.specialist_project_id;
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
        find('back').hidden = name === 'current' || name === 'recover' || (name === 'gallery' && !panel.manage);
        find('clean-option').hidden = true;
        withoutWork.hidden = name !== 'works';
        apply.hidden = !confirm;
        apply.disabled = false;
        apply.textContent = confirm;
        find('body').scrollTop = 0;
        warn('');
    }

    function previousPrompt() {
        const state = panel.owner.specialistDraft;
        if (!state?.block) return;
        clean.checked = intactPrompt(state, panel.text);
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
        stage('current', 'Especialista selecionado');
        const {target} = panel.owner.specialistDraft;
        const person = lookup(target);
        const work = person?.works.find(item => item.work_id === target.work_id);
        find('bio').replaceChildren(...bio(person || target));
        const free = target.work_id == null;
        find('current-work').textContent = free ? 'Sem trabalho selecionado'
            : [target.work_id, work?.description].filter(Boolean).join(' · ');
        find('switch').disabled = !enabled;
        find('switch-work').disabled = !person;
        find('switch-work').textContent = free ? 'Escolher trabalho' : 'Trocar trabalho';
        find('reinsert').hidden = free;
        find('reinsert').disabled = !work;
        if (!enabled || !person) warn('O especialista está indisponível. Troque ou remova a seleção para enviar a outro destinatário.');
        else if (!free && !work) warn('O trabalho está indisponível. Troque ou remova a seleção para enviar a outro destinatário.');
        find(enabled ? 'switch' : 'remove').focus();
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

    async function open(mention = null) {
        if (input.disabled || input.readOnly || dialog.open) return;
        const owner = activeThread();
        const context = {owner, text: input.value, mention, manage: !mention && Boolean(owner.specialistDraft?.target)};
        panel = context;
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
    }

    function selectMention(mention, person) {
        const {thread, text} = mention;
        if (thread !== activeThread() || text !== input.value || input.disabled || input.readOnly) {
            if (dialog.open) warn('O rascunho mudou. Cancele e abra os especialistas de novo.');
            return;
        }
        let {start, end} = mention;
        if (!person) end = mention.agentEnd;
        const state = thread.specialistDraft;
        const erase = !person && intactPrompt(state, text);
        let value = text;
        if (erase) {
            value = removePrompt(state, text);
            preserveSkills(thread, value);
            const adjust = position => position - Math.min(state.block.length, Math.max(0, position - state.start));
            start = adjust(start);
            end = adjust(end);
        }
        setSelection(thread, person, value.slice(0, start) + value.slice(end), {erase, caret: start});
    }

    function setSelection(owner, person, value, {work, erase = false, caret} = {}) {
        const state = owner.specialistDraft;
        const retained = Boolean(value && (state?.retained || state?.block && !erase));
        const block = work ? (value && !value.endsWith('\n') ? '\n' : '') + work.prompt.replace(/\r\n?/g, '\n') : '';
        const text = value + block;
        if (block && Array.from(text).length > messageTextLimit) {
            warn('O texto com o prompt ultrapassa ' + messageTextLimit.toLocaleString('pt-BR') + ' caracteres. Reduza o rascunho antes de inserir.');
            return;
        }
        if (value !== input.value) preserveSkills(owner, value);
        const previous = JSON.stringify(specialistFields(owner));
        const target = person ? draftTarget(person, work?.work_id) : null;
        owner.specialistDraft = target ? {target, block, start:value.length, retained} : retained ? {retained:true} : null;
        if (dialog.open) dialog.close();
        if (text !== owner.draft || previous !== JSON.stringify(specialistFields(owner))) changed(owner);
        owner.draft = text;
        input.value = text;
        input.setSelectionRange(caret ?? text.length, caret ?? text.length);
        input.dispatchEvent(new Event('input', {bubbles:true}));
        input.focus({preventScroll:true});
    }

    function confirm(event) {
        const {owner, text, stage: mode, person} = panel;
        if (owner !== activeThread() || text !== input.value || (input.readOnly && mode !== 'recover')) {
            warn('O rascunho mudou. Cancele e abra os especialistas de novo.');
            return;
        }
        const state = owner.specialistDraft;
        if (mode === 'recover') {
            panel.confirmed = true;
            dialog.close();
            return;
        }
        const remove = mode === 'confirm-remove';
        const useWork = !remove && event.currentTarget !== withoutWork;
        if (useWork && !panel.work) return;
        const erase = !find('clean-option').hidden && clean.checked && intactPrompt(state, text);
        const value = erase ? removePrompt(state, text) : text;
        setSelection(owner, remove ? null : person, value, {work: useWork ? panel.work : null, erase});
    }

    function confirmRecovery(owner, target, contextChanged) {
        const selected = owner.specialistDraft?.target;
        if (!contextChanged && sameSpecialist(selected, target)) return true;
        if (owner !== activeThread() || dialog.open) return false;
        const context = {owner, text: input.value, confirmed: false};
        panel = context;
        stage('recover', contextChanged ? 'O diretório do projeto mudou' : 'Trocar destinatário?',
            contextChanged ? 'Recuperar para editar' : 'Trocar e recuperar');
        const name = target ? specialistLabel(target, Boolean(owner.record.project_id)) : chat.dataset.chatAgent;
        find('recover-description').textContent = (contextChanged
            ? 'O reenvio usará a pasta atual do projeto e seus especialistas. ' : '')
            + 'Ao recuperar esta mensagem, você seleciona ' + name + ' para os próximos envios nesta conversa.';
        dialog.showModal();
        find('close').focus();
        return new Promise(resolve => dialog.addEventListener('close', () => resolve(context.confirmed), {once:true}));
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
    withoutWork.onclick = apply.onclick = confirm;
    filter.onchange = () => {
        chat.querySelector('[data-chat-filter-open]').toggleAttribute('data-specialist-filtered', Boolean(filter.value));
        chat.querySelector('[data-chat-project-filter]').hidePopover();
        changeFilter();
    };

    return {
        sync, load, activate, confirmRecovery, avatar,
        close() { if (dialog.open) dialog.close(); },
        get filtering() { return Boolean(filter.value); },
        addFilters(params) {
            if (filter.value.startsWith('id:')) {
                const [, id, project] = filter.value.split(':');
                params.set('specialist_id', id);
                if (project) params.set('specialist_project_id', project);
            } else if (filter.value) params.set('has_specialist', String(filter.value === 'with'));
        },
        participants(items = []) {
            const entries = items.map(person => {
                const project = person.specialist_project_id;
                const source = project ? 'Projeto ' + (projects.name(project) || project) : 'Global';
                return [person.name + ' · ' + source, 'id:' + person.specialist_id + (project ? ':' + project : '')];
            });
            const encoded = JSON.stringify(entries);
            if (knownParticipants === encoded) return;
            knownParticipants = encoded;
            const selected = filter.value;
            const label = filter.selectedOptions[0]?.textContent;
            filter.options.length = 3;
            for (const [name, id] of entries) filter.add(new Option(name, id));
            if (selected && ![...filter.options].some(option => option.value === selected)) filter.add(new Option(label, selected));
            filter.value = selected;
            find('filter-label').hidden = !enabled && !selected && !items.length;
        },
        mention(text, caret) {
            const mention = specialistMention(text, caret, agent.name);
            if (enabled || (mention && activeThread().specialistDraft?.target && fold(agent.name).includes(fold(mention.query)))) {
                return mention;
            }
            return null;
        },
        async suggestions(query) {
            await load(failed);
            const items = enabled && !failed ? people.filter(person => matches(person, query)) : [];
            const name = fold(agent.name);
            const search = fold(query);
            if (name === search) items.unshift(agent);
            else if (name.includes(search)) items.push(agent);
            if (failed) items.push({gallery:true, name:'Não foi possível carregar os especialistas. Tentar novamente'});
            else if (enabled) items.push({gallery:true, name:'Ver galeria e categorias'});
            return items;
        },
        suggestion(option, item) {
            if (item.agent) {
                const detail = element('span', null, 'specialist-detail');
                detail.append(element('strong', item.name), element('small', 'Remover especialista'));
                option.append(agentAvatar.cloneNode(true), detail);
            } else if (item.gallery) option.append(element('strong', item.name));
            else option.append(...bio(item, item.works.length));
        },
        select(mention, item) {
            if (item.gallery) void open(mention);
            else if (!dialog.open) selectMention(mention, item.agent ? null : item);
        },
        author(entry, item) {
            const person = item.specialist;
            if (!person) return;
            const assistant = item.role === 'assistant';
            if (assistant) avatar(entry.node, person);
            const byline = entry.node.querySelector('.chat-message-meta strong');
            const text = (assistant ? '' : 'Você → ') + specialistLabel(person, Boolean(activeThread().record.project_id));
            if (byline.textContent !== text) byline.textContent = text;
        },
        activity(node, person) {
            if (!person) return;
            const holder = node.querySelector('.chat-message-avatar');
            if (holder.dataset.key === key(person)) return;
            holder.dataset.key = key(person);
            holder.replaceChildren(portrait(person));
            node.querySelector('summary span').textContent = 'Log do Trabalho · ' + specialistName(person, Boolean(activeThread().record.project_id));
        },
    };
}
