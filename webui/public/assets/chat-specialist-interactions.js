import { specialistName } from './chat-specialists.js';

const states = new Map(Object.entries({
    requested: 'Pedido',
    completed: 'Concluído',
    continue: 'Em andamento',
    needs_creator: 'Aguardando decisão',
    failed: 'Falha',
    specialist_failed: 'Falha',
    uncertain: 'Resultado incerto',
    canceled: 'Cancelado',
    cancelled: 'Cancelado',
    turn_cancelled: 'Cancelado',
    interrupted: 'Interrompido',
    incomplete: 'Resposta incompleta',
    invalid_output: 'Resposta inválida',
    invalid_specialist_output: 'Resposta inválida',
}));

export function participants(interaction) {
    const { phase, caller, specialist } = interaction;
    return phase === 'request' ? [caller, specialist] : [specialist, caller];
}

export function interactionLabels(interaction, agent, showGlobal) {
    const [sender, recipient] = participants(interaction).map(person => person ? specialistName(person, showGlobal) : agent);
    return {
        sender,
        recipient,
        work: interaction.work_name || interaction.work_id,
        state: states.get(interaction.status) || interaction.status,
    };
}

// Somente folhas e grupos vazios. Um texto vazio, por exemplo, deve ser distinguível de um valor ausente.
export function fieldValue(value) {
    if (value === '' || value === null || typeof value === 'object') return JSON.stringify(value);
    return String(value);
}

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

// Os dados de terceiros são texto literal. Nunca interpretar valores ou nomes de campo como HTML.
function renderFields(container, value, titles, path = '') {
    const list = Array.isArray(value);
    const entries = Object.entries(value);
    if (!entries.length) {
        container.append(element('span', fieldValue(value)));
        return;
    }
    const rows = element(list ? 'ol' : 'ul');
    container.append(rows);
    for (const [key, item] of entries) {
        const row = element('li');
        const pointer = path + '/' + key.replaceAll('~', '~0').replaceAll('/', '~1');
        const title = titles?.[pointer];
        const label = element('strong', title || key || '""');
        if (title && title !== key) {
            label.replaceChildren(element('span', title, 'specialist-title'), element('span', key || '""', 'specialist-key'));
        }
        if (item && typeof item === 'object' && Object.keys(item).length) {
            const count = Object.keys(item).length;
            const group = element('details');
            const heading = element('summary');
            if (!list || title) heading.append(label, ' · ');
            heading.append(count + (count === 1 ? ' item' : ' itens'));
            group.append(heading);
            const expand = () => renderFields(group, item, titles, pointer);
            if (count <= 8 && path.split('/').length < 4) {
                group.open = true;
                expand();
            } else {
                group.addEventListener('toggle', expand, {once:true});
            }
            row.append(group);
        } else {
            if (!list || title) row.append(label, ': ');
            row.append(element('span', fieldValue(item)));
        }
        rows.append(row);
    }
}

function renderData(container, data, titles) {
    const fields = element('div', undefined, 'specialist-values');
    if (titles && Object.keys(titles).length) {
        const control = element('label', undefined, 'specialist-check');
        const checkbox = element('input');
        checkbox.type = 'checkbox';
        checkbox.addEventListener('change', () => fields.toggleAttribute('data-original-keys', checkbox.checked));
        control.append(checkbox, 'Chaves originais');
        fields.append(control);
    }
    renderFields(fields, data, titles);
    container.append(fields);
}

export function renderInteraction(node, interaction, agent, showGlobal) {
    const { phase, status, payload, titles } = interaction;
    const { sender, recipient, work, state } = interactionLabels(interaction, agent, showGlobal);
    node.dataset.interaction = phase;
    node.querySelector('.chat-message-meta strong').textContent = sender;
    node.querySelector('[data-interaction-recipient]').textContent = recipient;
    const body = node.querySelector('.chat-message-body');
    const heading = body.querySelector('.specialist-work-heading');
    heading.textContent = work;
    heading.title = interaction.work_id;
    const badge = body.querySelector('.specialist-work-status');
    badge.textContent = state;
    badge.dataset.status = status;
    if (phase === 'request') {
        renderData(body, payload, titles);
        return;
    }
    const {summary, ...data} = payload;
    body.append(element('p', summary));
    const notice = data.result?.message_to_creator || data.result?.reason;
    if (typeof notice === 'string' && notice !== summary) body.append(element('p', notice, 'specialist-notice'));
    const details = element('details', undefined, 'specialist-result');
    details.append(element('summary', 'Ver resultado'));
    details.addEventListener('toggle', () => renderData(details, data, titles), {once:true});
    body.append(details);
}
