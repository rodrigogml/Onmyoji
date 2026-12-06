import { notifyChat } from './chat-notifications.js';
import { renderMessageText } from './chat-format.js';

const activityKinds = ['commentary', 'reasoning_summary', 'execution'];
let openCallButton;

function showMcpCall(dialog, item) {
    const call = item.details;
    dialog.querySelector('[data-chat-mcp-title]').textContent = call.tool;
    const status = document.createElement('p');
    const parts = [item.text.slice(call.tool.length + ' · '.length), call.server];
    if (Number.isSafeInteger(call.duration_ms)) parts.push(`${call.duration_ms} ms`);
    status.textContent = parts.filter(Boolean).join(' · ');
    const sections = [status];
    for (const [key, label] of [['arguments', 'Parâmetros'], ['result', 'Retorno'], ['error', 'Erro']]) {
        if (typeof call[key] !== 'string') continue;
        const heading = document.createElement('h3');
        heading.textContent = label;
        const pre = document.createElement('pre');
        pre.tabIndex = 0;
        pre.setAttribute('aria-label', label);
        pre.textContent = call[key];
        sections.push(heading, pre);
    }
    dialog.querySelector('[data-chat-mcp-body]').replaceChildren(...sections);
}

export function visibleActivityKinds({ show_activity, reasoning_summary, show_execution }) {
    const kinds = [];
    if (show_activity === true) kinds.push('commentary');
    if (['auto', 'concise', 'detailed'].includes(reasoning_summary)) kinds.push('reasoning_summary');
    if (show_execution === true) kinds.push('execution');
    return kinds;
}

function publicComments(message) {
    if (!Array.isArray(message?.activity) || message.role !== 'user') return [];
    return message.activity.filter((item) => activityKinds.includes(item?.kind)
        && Number.isSafeInteger(item.id) && item.id > 0
        && typeof item.text === 'string' && item.text.trim() && Number.isFinite(item.updated_at));
}

// A numeração cobre o log inteiro de cada turno. Filtrar os tipos na apresentação preserva a paginação.
function joinCommentWindows(known, page) {
    const byId = new Map(known.map((item) => [item.id, item]));
    for (const item of page) byId.set(item.id, item);
    return [...byId.values()].sort((left, right) => left.id - right.id);
}

function missingBefore(comments, start = 0) {
    let previous = start;
    for (const item of comments) {
        if (item.id > previous + 1) return item.id;
        previous = item.id;
    }
}

export function mergeCommentWindow(message, previous, visible) {
    const older = previous?.activity ?? [];
    let comments = visible ? publicComments(message) : [];
    if (comments.length && message.activity_before === comments[0].id && older.length) {
        comments = joinCommentWindows(older, comments);
    }
    message.activity_before = missingBefore(comments, message.activity_start);
    const unchanged = comments.length === older.length
        && comments.every((item, index) => item.id === older[index].id && item.kind === older[index].kind && item.text === older[index].text
            && Boolean(item.details) === Boolean(older[index].details)
            && (!item.details || item.updated_at === older[index].updated_at))
        && previous?.activity_before === message.activity_before;
    if (comments.length) message.activity = unchanged ? older : comments;
    else delete message.activity;
    return !unchanged;
}

export function prependCommentPage(current, page, before) {
    if (current?.activity_before !== before || page?.id !== current.id) return null;
    const older = publicComments(page).filter((item) => item.id < before);
    const activity = joinCommentWindows(older, current.activity);
    if (activity.length === current.activity.length) throw new Error('invalid_activity_page');
    return { ...current, activity, activity_before: missingBefore(activity, current.activity_start) };
}

export function createCommentPanel(node, codeTemplate, placeChildren, loadPrevious, completed) {
    const details = node.querySelector('details');
    const summary = details.querySelector('summary');
    const list = node.querySelector('[data-chat-activity-list]');
    const more = node.querySelector('[data-chat-activity-more]');
    const pageRow = more.closest('li');
    const entries = new Map();
    let handledReply = completed;
    details.open = !completed;
    let lastComments;
    let lastKinds;
    more.addEventListener('click', async () => {
        const before = Number(more.dataset.before);
        more.disabled = true;
        more.textContent = 'Carregando…';
        notifyChat(more, null, { key: more });
        try {
            await loadPrevious(before);
            if (pageRow.hidden && node.isConnected) summary.focus({ preventScroll: true });
        } catch {
            more.textContent = 'Tentar carregar os registros anteriores';
            notifyChat(more, { kind: 'error', text: 'Não foi possível carregar os registros anteriores.' },
                { key: more });
        } finally {
            more.disabled = false;
            if (more.textContent === 'Carregando…') more.textContent = 'Ver registros anteriores';
        }
    });
    return {
        node,
        update(message, hasFinalReply, visibleKinds) {
            if (hasFinalReply && !handledReply) {
                handledReply = true;
                if (details.open && list.contains(document.activeElement)) summary.focus({ preventScroll: true });
                details.open = false;
            }
            pageRow.hidden = !message.activity_before;
            more.dataset.before = message.activity_before ?? '';
            const kinds = visibleKinds.join(',');
            if (lastComments === message.activity && lastKinds === kinds) return;
            const ordered = [];
            let visibleCount = 0;
            for (const item of message.activity) {
                if (item.id === message.activity_before) ordered.push(pageRow);
                let entry = entries.get(item.id);
                if (!entry) {
                    const row = document.createElement('li');
                    row.dataset.chatComment = '';
                    const heading = document.createElement('div');
                    heading.className = 'chat-activity-type';
                    const body = document.createElement('div');
                    body.className = 'chat-message-body';
                    body.dataset.chatMessageText = '';
                    row.append(heading, body);
                    entry = { row, heading, body };
                    entries.set(item.id, entry);
                }
                entry.row.hidden = !visibleKinds.includes(item.kind);
                if (!entry.row.hidden) visibleCount++;
                if (entry.row.dataset.chatActivityEntry !== item.kind) {
                    entry.row.dataset.chatActivityEntry = item.kind;
                    entry.heading.replaceChildren(node.querySelector(`[data-chat-activity-kind="${item.kind}"]`).content.cloneNode(true));
                }
                if (item.kind === 'execution' && typeof item.details?.tool === 'string') {
                    if (!entry.callButton) {
                        const button = document.createElement('button');
                        button.type = 'button';
                        button.className = 'chat-mcp-call';
                        button.setAttribute('aria-haspopup', 'dialog');
                        button.addEventListener('click', () => {
                            const dialog = document.querySelector('[data-chat-mcp-dialog]');
                            showMcpCall(dialog, entry.call);
                            openCallButton = button;
                            dialog.showModal();
                            dialog.addEventListener('close', () => { openCallButton = null; }, { once: true });
                        });
                        entry.callButton = button;
                        entry.body.replaceChildren(button);
                    }
                    if (entry.call !== item) {
                        entry.call = item;
                        entry.callButton.textContent = item.text;
                        if (openCallButton === entry.callButton) {
                            const dialog = document.querySelector('[data-chat-mcp-dialog]');
                            if (dialog.open) showMcpCall(dialog, item);
                        }
                    }
                } else if (entry.text !== item.text || entry.callButton) {
                    entry.callButton = null;
                    entry.body.replaceChildren();
                    renderMessageText(entry.body, item.text, codeTemplate);
                    entry.text = item.text;
                }
                ordered.push(entry.row);
            }
            if (pageRow.hidden) ordered.push(pageRow);
            placeChildren(list, ordered);
            for (const [id, entry] of entries) {
                if (entry.row.parentNode !== list) entries.delete(id);
            }
            node.hidden = visibleCount === 0 && pageRow.hidden;
            lastComments = message.activity;
            lastKinds = kinds;
        },
    };
}
