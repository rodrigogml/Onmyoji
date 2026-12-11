import { notifyChat } from './chat-notifications.js';
import { marked } from './marked.js';
import purify from './purify.js';

const fullDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'long' });

export function messageDaySeparator(epochSeconds, previousEpochSeconds) {
    const day = new Date(epochSeconds * 1000);
    if (!Number.isFinite(day.getTime())) return null;
    if (previousEpochSeconds != null && day.toDateString() === new Date(previousEpochSeconds * 1000).toDateString()) return null;

    const today = new Date();
    const yesterday = new Date(today);
    yesterday.setDate(today.getDate() - 1);
    const label = document.createElement('time');
    label.dateTime = [day.getFullYear(), String(day.getMonth() + 1).padStart(2, '0'), String(day.getDate()).padStart(2, '0')].join('-');
    label.textContent = day.toDateString() === today.toDateString() ? 'Hoje'
        : day.toDateString() === yesterday.toDateString() ? 'Ontem' : fullDate.format(day);
    const separator = document.createElement('div');
    separator.className = 'chat-date';
    separator.append(label);
    return separator;
}

const formattingTags = (
    'p br hr h1 h2 h3 h4 h5 h6 blockquote strong b em i u s del ins mark small sub sup ' +
    'ul ol li input dl dt dd a span div pre code kbd samp table caption thead tbody tfoot tr th td details summary'
).split(' ');

// A mensagem pode nomear a linguagem de um bloco. As classes do próprio painel são reservadas.
purify.addHook?.('uponSanitizeAttribute', (element, data) => {
    if (data.attrName === 'class') {
        data.keepAttr = element.localName === 'code' && /^language-[a-z\d_+#.-]{1,48}$/i.test(data.attrValue);
    } else if (data.attrName === 'align') {
        data.keepAttr = ['th', 'td'].includes(element.localName) && /^(?:left|center|right)$/.test(data.attrValue);
    } else if (['colspan', 'rowspan'].includes(data.attrName)) {
        data.keepAttr = ['th', 'td'].includes(element.localName) && /^[1-9]\d?$/.test(data.attrValue);
    } else if (data.attrName === 'start') {
        data.keepAttr = element.localName === 'ol' && /^-?\d{1,9}$/.test(data.attrValue);
    }
});

function snippet(pre, codeTemplate) {
    const block = codeTemplate.content.firstElementChild.cloneNode(true);
    const raw = pre.querySelector(':scope > code');
    const language = raw?.className.match(/^language-([a-z\d_+#.-]{1,48})$/i)?.[1];
    block.querySelector('[data-chat-code-label]').textContent = language || 'Código';
    block.querySelector('pre').setAttribute('aria-label', language ? 'Código ' + language : 'Código');
    block.querySelector('code').textContent = pre.textContent;
    return block;
}

function formatLink(link) {
    const href = link.getAttribute('href') || '';
    if (/^https?:\/\//i.test(href) && ['http:', 'https:'].includes(link.protocol) && link.hostname) {
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        return;
    }
    while (link.firstChild) link.before(link.firstChild);
    link.remove();
}

export function renderMessageText(container, text, codeTemplate) {
    if (!text) return;
    if (!purify.isSupported) {
        container.textContent = text;
        return;
    }
    try {
        const inert = document.createElement('template');
        inert.innerHTML = marked.parse(text, { gfm: true, breaks: true });
        const content = purify.sanitize(inert.content, {
            ALLOWED_TAGS: formattingTags,
            ALLOWED_ATTR: ['href', 'class', 'start', 'colspan', 'rowspan', 'align', 'type', 'checked'],
            ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, RETURN_DOM_FRAGMENT: true,
        });
        for (const pre of content.querySelectorAll('pre')) pre.replaceWith(snippet(pre, codeTemplate));
        for (const link of content.querySelectorAll('a')) formatLink(link);
        for (const field of content.querySelectorAll('input')) {
            field.replaceWith(field.type === 'checkbox' ? (field.defaultChecked ? '☑ ' : '☐ ') : '');
        }
        for (const table of content.querySelectorAll('table')) {
            const viewport = document.createElement('div');
            viewport.className = 'chat-table-scroll';
            viewport.tabIndex = 0;
            viewport.setAttribute('role', 'region');
            viewport.setAttribute('aria-label', table.caption?.textContent.trim() || 'Tabela da mensagem');
            table.replaceWith(viewport);
            viewport.append(table);
        }
        // Remove os separadores gerados entre blocos, preservando os espaços entre elementos de texto.
        content.normalize();
        for (const node of [...content.childNodes]) {
            if (node.nodeType === Node.TEXT_NODE && !node.textContent.trim() && node.textContent.includes('\n')) node.remove();
        }
        container.append(content);
    } catch {
        container.textContent = text;
    }
}

export async function copyMessageText(button, text) {
    let message;
    try {
        await navigator.clipboard.writeText(text);
        message = { kind: 'success', text: 'Mensagem copiada.' };
    } catch {
        message = { kind: 'warning', text: 'Não foi possível copiar a mensagem.' };
    }
    notifyChat(button, message, { key: 'chat-message-copy' });
}

export function bindCodeActions(chat) {
    chat.addEventListener('click', async (event) => {
        const wrap = event.target.closest('[data-chat-wrap]');
        if (wrap) {
            const block = wrap.closest('.chat-code');
            if (block) wrap.setAttribute('aria-pressed', String(block.classList.toggle('chat-code-wrapped')));
            return;
        }
        const button = event.target.closest('[data-chat-copy]');
        const code = button?.closest('.chat-code')?.querySelector('pre > code');
        if (!code) return;
        let message;
        try {
            await navigator.clipboard.writeText(code.textContent);
            message = { kind: 'success', text: 'Código copiado.' };
        } catch {
            const selection = window.getSelection();
            if (selection) {
                const range = document.createRange();
                range.selectNodeContents(code);
                selection.removeAllRanges();
                selection.addRange(range);
            }
            message = { kind: 'warning', text: selection ? 'Código selecionado para copiar.' : 'Selecione o código para copiar.' };
        }
        notifyChat(button, message, { key: 'chat-copy' });
    });
}
