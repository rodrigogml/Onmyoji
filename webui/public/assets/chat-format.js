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

function appendInline(element, text) {
    const tokens = /`[^`\n]+`|\*\*[^*\n]+\*\*|\[([^\[\]\n]{1,300})\]\((https?:\/\/[^\s()<>]{1,2048})\)|https?:\/\/[^\s<>()]+/gi;
    let position = 0;
    for (const match of text.matchAll(tokens)) {
        const token = match[0];
        element.append(text.slice(position, match.index));
        if (token.startsWith('`') || token.startsWith('**')) {
            const bold = token.startsWith('**');
            const span = document.createElement(bold ? 'strong' : 'code');
            span.textContent = bold ? token.slice(2, -2) : token.slice(1, -1);
            element.append(span);
        } else {
            const url = match[2] ?? token.replace(/[.,;:!?]+$/, '');
            try {
                const link = document.createElement('a');
                link.href = new URL(url).href;
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                link.textContent = match[1] ?? url;
                element.append(link, match[2] ? '' : token.slice(url.length));
            } catch {
                element.append(token);
            }
        }
        position = match.index + token.length;
    }
    element.append(text.slice(position));
}

export function renderMessageText(container, text, codeTemplate) {
    const lines = text.split(/\r\n|\n|\r/);
    let paragraph = [];
    let list = null;
    function flushParagraph() {
        if (!paragraph.length) return;
        const block = document.createElement('p');
        appendInline(block, paragraph.join('\n'));
        container.append(block);
        paragraph = [];
    }
    for (let index = 0; index < lines.length; index++) {
        const line = lines[index];
        const fence = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`~]*)[^\r\n]*$/.exec(line);
        if (fence) {
            flushParagraph();
            list = null;
            const start = ++index;
            while (index < lines.length) {
                const close = /^ {0,3}(`+|~+)[ \t]*$/.exec(lines[index]);
                if (close && close[1][0] === fence[1][0] && close[1].length >= fence[1].length) break;
                index++;
            }
            const code = codeTemplate.content.firstElementChild.cloneNode(true);
            const label = fence[2] || 'Código';
            code.querySelector('[data-chat-code-label]').textContent = label;
            code.querySelector('pre').setAttribute('aria-label', label === 'Código' ? label : 'Código ' + label);
            code.querySelector('code').textContent = lines.slice(start, index).join('\n') + (index < lines.length && index > start ? '\n' : '');
            container.append(code);
            continue;
        }
        const bullet = /^ {0,3}(?:[-*+]\s+|(\d{1,9})[.)]\s+)(\S.*)$/.exec(line);
        if (bullet) {
            flushParagraph();
            const kind = bullet[1] ? 'ol' : 'ul';
            if (list?.localName !== kind) {
                list = document.createElement(kind);
                if (kind === 'ol') list.start = Number(bullet[1]);
                container.append(list);
            }
            const item = document.createElement('li');
            appendInline(item, bullet[2]);
            list.append(item);
            continue;
        }
        list = null;
        if (line.trim()) paragraph.push(line);
        else flushParagraph();
    }
    flushParagraph();
}

export function bindCodeCopy(chat) {
    const timers = new WeakMap();
    chat.addEventListener('click', async (event) => {
        const button = event.target.closest('[data-chat-copy]');
        const code = button?.closest('.chat-code')?.querySelector('pre > code');
        if (!code) return;
        const label = button.querySelector('span');
        let result;
        try {
            await navigator.clipboard.writeText(code.textContent);
            result = 'Copiado';
        } catch {
            const selection = window.getSelection();
            if (selection) {
                const range = document.createRange();
                range.selectNodeContents(code);
                selection.removeAllRanges();
                selection.addRange(range);
            }
            result = selection ? 'Selecionado para copiar' : 'Selecione o código';
        }
        label.textContent = result;
        const status = chat.querySelector('[data-chat-status]');
        if (status) status.textContent = result;
        clearTimeout(timers.get(button));
        timers.set(button, setTimeout(() => { label.textContent = 'Copiar'; }, 2400));
    });
}
