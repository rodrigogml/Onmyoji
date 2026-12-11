import { marked } from './marked.js';
import purify from './purify.js';
import { highlightCode } from './skills-code-editor.js';
import { alertLabels } from './skills-markdown.js';

const tags = ('p br hr h1 h2 h3 h4 h5 h6 blockquote strong em u del ul ol li input a span pre code ' +
    'table thead tbody tr th td details summary img').split(' ');
const allowedUrl = /^(?:https?:\/\/|mailto:|onmyoji-(?:note|image):)/i;

export function notesUrl(id) { return id ? `?section=notas&nota=${encodeURIComponent(id)}` : '?section=notas'; }

export function noteAssetUrl(address) {
    const image = /^onmyoji-image:([0-9a-f]{32})$/.exec(address);
    return image ? `?section=notas&api=asset&id=${image[1]}` : null;
}

export function noteLink(address) {
    const direct = /^onmyoji-note:([0-9a-f]{32})$/.exec(address);
    if (direct) return { id: direct[1] };
    if (/^onmyoji-note:new\/[0-9a-f]{32}\/[^\s<>()]+$/.test(address)) return { pending: address };
    return null;
}

export function externalNoteLink(address) {
    try {
        const url = new URL(address);
        if (['http:', 'https:'].includes(url.protocol) && url.hostname) return url.href;
        if (url.protocol === 'mailto:' && url.pathname) return url.href;
    } catch {
        return null;
    }
    return null;
}

function annotateCode(code) {
    const language = /^language-([a-z\d_+#.-]{1,48})$/i.exec(code.className)?.[1];
    code.removeAttribute('class');
    if (!language) return;
    const text = code.textContent;
    const content = document.createDocumentFragment();
    let offset = 0;
    highlightCode(text, language, (from, to, style) => {
        if (from > offset) content.append(text.slice(offset, from));
        const span = document.createElement('span');
        span.className = style;
        span.textContent = text.slice(from, to);
        content.append(span);
        offset = to;
    });
    if (offset < text.length) content.append(text.slice(offset));
    code.replaceChildren(content);
    code.parentElement.setAttribute('aria-label', `Código ${language}`);
}

export function renderNotesMarkdown(container, body, onPendingLink, allowNavigation = true) {
    if (!purify.isSupported) {
        container.textContent = body;
        return;
    }
    const template = document.createElement('template');
    template.innerHTML = marked.parse(body, { gfm: true });
    const fragment = purify.sanitize(template.content, { ALLOWED_TAGS: tags,
        ALLOWED_ATTR: ['href', 'src', 'alt', 'class', 'type', 'checked', 'start', 'align'],
        ALLOWED_URI_REGEXP: allowedUrl, ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false, RETURN_DOM_FRAGMENT: true });
    for (const node of fragment.querySelectorAll('[class]:not(pre > code)')) node.removeAttribute('class');
    for (const anchor of fragment.querySelectorAll('a')) {
        const href = anchor.getAttribute('href') || '';
        const link = noteLink(href);
        const external = externalNoteLink(href);
        anchor.removeAttribute('href');
        if (external) {
            anchor.href = external;
            anchor.target = '_blank';
            anchor.rel = 'noopener noreferrer';
        } else if (allowNavigation && link?.id) anchor.setAttribute('href', notesUrl(link.id));
        else if (onPendingLink && link?.pending) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'notes-text-link';
            button.setAttribute('aria-label', `Abrir nota ${anchor.textContent}`);
            button.append(...anchor.childNodes);
            button.addEventListener('click', () => onPendingLink(link.pending));
            anchor.replaceWith(button);
        }
    }
    for (const image of fragment.querySelectorAll('img')) {
        const src = noteAssetUrl(image.getAttribute('src') || '');
        if (!src) image.replaceWith(image.alt);
        else {
            image.setAttribute('src', src);
            image.loading = 'lazy';
        }
    }
    for (const input of fragment.querySelectorAll('input')) {
        if (input.type === 'checkbox') {
            input.disabled = true;
            input.setAttribute('aria-label', input.parentElement?.textContent.trim() || 'Item da lista');
        } else input.remove();
    }
    for (const quote of fragment.querySelectorAll('blockquote')) {
        const lead = quote.firstElementChild?.firstChild;
        const alert = lead?.nodeType === Node.TEXT_NODE && /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:\s|$)/i.exec(lead.data);
        if (!alert) continue;
        const kind = alert[1].toLowerCase();
        lead.data = lead.data.slice(alert[0].length);
        const label = document.createElement('strong');
        label.textContent = alertLabels[kind];
        quote.className = `notes-alert notes-alert-${kind}`;
        quote.prepend(label);
    }
    for (const code of fragment.querySelectorAll('pre > code')) annotateCode(code);
    container.replaceChildren(fragment);
}
