import { renderMessageText } from './chat-format.js';
import purify from './purify.js';

const numberFormat = new Intl.Collator('pt-BR', { numeric: true, sensitivity: 'base' });
const renderedBlocks = new WeakMap();

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(label, action, type = 'button') {
    const node = element('button', label);
    node.type = type;
    if (action) node.addEventListener('click', action);
    return node;
}

function actionStatus() {
    const node = element('p', '', 'chat-block-status');
    node.setAttribute('role', 'status');
    return node;
}

function bindSubmit(form, status, label, submit, read) {
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (label.disabled) return;
        label.disabled = true;
        status.textContent = 'Enviando…';
        try {
            const args = await read();
            await submit(...args);
            status.textContent = 'Resposta enviada.';
        } catch (error) {
            status.textContent = error.message || 'Não foi possível enviar. Tente novamente.';
            label.disabled = false;
        }
    });
}

function question(part, block, submit) {
    const form = element('form', '', 'chat-block-form');
    const group = element('fieldset');
    const legend = element('legend', block.question);
    group.append(legend);
    if (block.answered || block.cancelled) {
        if (block.options.length) {
            const options = element('ul');
            block.options.forEach(option => options.append(element('li', option.label)));
            group.append(options);
        }
        const status = actionStatus();
        status.textContent = block.cancelled ? 'Pedido cancelado.' : 'Resposta enviada.';
        part.append(group, status);
        return;
    }
    const choices = element('div', '', 'chat-block-choices');
    for (const option of block.options) {
        const label = element('label', '', 'chat-block-choice');
        const field = element('input');
        field.type = block.multiple ? 'checkbox' : 'radio';
        field.name = 'answer';
        field.value = option.id;
        label.append(field, element('span', option.label));
        choices.append(label);
    }
    if (block.options.length) group.append(choices);
    let free;
    if (block.free_text) {
        const label = element('label', block.options.length ? 'Ou escreva sua resposta' : 'Sua resposta', 'chat-block-label');
        free = element('textarea');
        free.maxLength = 4000;
        free.rows = 3;
        label.append(free);
        group.append(label);
    }
    const status = actionStatus();
    const send = button('Enviar resposta', null, 'submit');
    form.append(group, element('div', '', 'chat-block-actions'), status);
    form.querySelector('.chat-block-actions').append(send);
    bindSubmit(form, status, send, submit, () => {
        const selected = [...group.querySelectorAll('input:checked')].map(input => input.value);
        const text = free?.value.trim() ?? '';
        if (!selected.length && !text) throw new Error('Escolha uma opção ou escreva sua resposta.');
        return [{ selected, text }];
    });
    part.append(form);
}

function clipboardText(columns, rows) {
    return [columns, ...rows].map((row) => row.map((value) =>
        /["\t\r\n]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value).join('\t')).join('\n');
}

function table(part, block, submit) {
    const grid = block.type === 'grid';
    const editable = grid && block.editable && !block.answered;
    const form = element('form', '', 'chat-block-form');
    const actions = element('div', '', 'chat-block-actions');
    const status = actionStatus();
    const viewport = element('div', '', 'chat-table-scroll');
    viewport.tabIndex = 0;
    viewport.setAttribute('role', 'region');
    viewport.setAttribute('aria-label', block.caption || 'Tabela da mensagem');
    const matrix = element('table');
    if (block.caption) matrix.createCaption().textContent = block.caption;
    const header = matrix.createTHead().insertRow();
    const body = matrix.createTBody();
    const edits = new Map();
    const accepted = new Map((block.accepted_changes ?? []).map(({ row, column, value }) =>
        [row * block.columns.length + column, value]));
    let sort = null;
    let filter;
    const valueAt = (row, column) => {
        const index = row * block.columns.length + column;
        return edits.get(index) ?? accepted.get(index) ?? block.rows[row][column];
    };
    const visibleRows = () => {
        const query = (filter?.value ?? '').trim().toLocaleLowerCase('pt-BR');
        const rows = block.rows.map((_, index) => index).filter(row =>
            !query || block.columns.some((_, column) => valueAt(row, column).toLocaleLowerCase('pt-BR').includes(query)));
        if (sort) rows.sort((a, b) => sort.direction * numberFormat.compare(valueAt(a, sort.column), valueAt(b, sort.column)));
        return rows;
    };
    function updateRows() {
        body.replaceChildren();
        for (const row of visibleRows()) {
            const rowNode = body.insertRow();
            block.columns.forEach((name, column) => {
                const cell = rowNode.insertCell();
                if (!editable) {
                    cell.textContent = valueAt(row, column);
                    return;
                }
                const field = element('input');
                field.type = 'text';
                field.maxLength = 1000;
                field.value = valueAt(row, column);
                field.setAttribute('aria-label', `${name}, linha ${row + 1}`);
                field.addEventListener('input', () => {
                    const index = row * block.columns.length + column;
                    if (field.value === block.rows[row][column]) edits.delete(index);
                    else edits.set(index, field.value);
                    status.textContent = edits.size ? `${edits.size} célula(s) alterada(s).` : '';
                });
                field.addEventListener('keydown', (event) => {
                    if (!['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key)) return;
                    event.preventDefault();
                    const next = event.key === 'ArrowUp' ? rowNode.previousElementSibling : rowNode.nextElementSibling;
                    next?.cells[column]?.querySelector('input')?.focus();
                });
                cell.append(field);
            });
        }
        if (!body.rows.length) {
            const cell = body.insertRow().insertCell();
            cell.colSpan = block.columns.length;
            cell.textContent = 'Nenhuma linha encontrada.';
        }
    }
    block.columns.forEach((name, column) => {
        const cell = element('th');
        cell.scope = 'col';
        if (grid) cell.append(button(name, () => {
            sort = { column, direction: sort?.column === column ? -sort.direction : 1 };
            for (const head of header.cells) head.removeAttribute('aria-sort');
            cell.setAttribute('aria-sort', sort.direction === 1 ? 'ascending' : 'descending');
            updateRows();
        }));
        else cell.textContent = name;
        header.append(cell);
    });
    if (grid) {
        filter = element('input');
        filter.type = 'search';
        filter.placeholder = 'Filtrar linhas';
        filter.setAttribute('aria-label', 'Filtrar linhas');
        filter.addEventListener('input', updateRows);
        form.append(filter);
    }
    viewport.append(matrix);
    form.append(viewport);
    if (navigator.clipboard?.writeText) actions.append(button('Copiar tabela', async () => {
        try {
            const rows = visibleRows().map(row => block.columns.map((_, column) => valueAt(row, column)));
            await navigator.clipboard.writeText(clipboardText(block.columns, rows));
            status.textContent = 'Tabela copiada.';
        } catch {
            status.textContent = 'Não foi possível copiar a tabela.';
        }
    }));
    if (editable) {
        const send = button('Enviar alterações', null, 'submit');
        actions.append(button('Desfazer alterações', () => {
            edits.clear();
            status.textContent = '';
            updateRows();
        }), send);
        bindSubmit(form, status, send, submit, () => {
            if (!edits.size) throw new Error('Altere pelo menos uma célula.');
            const changes = [...edits].map(([index, value]) => ({
                row: Math.floor(index / block.columns.length), column: index % block.columns.length, value,
            }));
            return [{ changes }];
        });
    } else if (block.answered) status.textContent = 'Alterações enviadas.';
    updateRows();
    if (actions.children.length) form.append(actions);
    form.append(status);
    part.append(form);
}

function chart(part, block) {
    const values = element('ul', '', 'chat-block-chart');
    const formatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 6 });
    const maximum = Math.max(1, ...block.values.map(item => item.value));
    for (const item of block.values) {
        const row = element('li');
        const bar = element('meter');
        bar.max = maximum;
        bar.value = item.value;
        bar.setAttribute('aria-hidden', 'true');
        const value = `${formatter.format(item.value)} ${block.unit}`.trim();
        row.append(element('span', item.label), bar, element('span', value));
        values.append(row);
    }
    part.append(values);
}

function staticHtml(part, block) {
    const allowed = ['p', 'div', 'span', 'h2', 'h3', 'h4', 'strong', 'em', 'b', 'i', 'u', 'code', 'pre',
        'blockquote', 'ol', 'ul', 'li', 'details', 'summary', 'hr', 'br', 'sub', 'sup', 'dl', 'dt', 'dd', 'a'];
    if (!purify?.isSupported) {
        part.append(element('p', block.description));
        return;
    }
    const content = purify.sanitize(block.source, {
        ALLOWED_TAGS: allowed, ALLOWED_ATTR: ['href', 'open'], ALLOW_DATA_ATTR: false,
        ALLOW_ARIA_ATTR: false, RETURN_DOM_FRAGMENT: true,
    });
    for (const link of content.querySelectorAll('a')) {
        if (!/^https:\/\//i.test(link.getAttribute('href') ?? '')) link.replaceWith(...link.childNodes);
        else {
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
        }
    }
    part.append(content.textContent.trim() ? content : element('p', block.description));
}

function vector(part, block) {
    if (!purify?.isSupported) {
        part.append(element('p', block.description));
        return;
    }
    const fragment = purify.sanitize(block.source, {
        USE_PROFILES: { svg: true }, FORBID_TAGS: ['style', 'image', 'use', 'a', 'foreignObject', 'animate', 'set'],
        FORBID_ATTR: ['style', 'href', 'xlink:href', 'src'], RETURN_DOM_FRAGMENT: true,
    });
    const svg = fragment.querySelector('svg');
    if (!svg) {
        part.append(element('p', block.description));
        return;
    }
    const src = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' }));
    const preview = element('img', '', 'chat-block-vector');
    preview.alt = block.description;
    preview.addEventListener('load', () => URL.revokeObjectURL(src), { once: true });
    preview.addEventListener('error', () => {
        URL.revokeObjectURL(src);
        preview.replaceWith(element('p', block.description));
    }, { once: true });
    preview.src = src;
    part.append(preview);
}

function diagram(part, block) {
    const frame = element('iframe', '', 'chat-block-diagram');
    const renderer = new URL('./chat-diagram.html', import.meta.url);
    frame.title = block.description;
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.loading = 'lazy';
    frame.referrerPolicy = 'no-referrer';
    frame.addEventListener('load', () => {
        const channel = new MessageChannel();
        const timeout = setTimeout(() => channel.port1.close(), 8000);
        channel.port1.onmessage = ({ data }) => {
            if (data === 'rendered' || data === 'unavailable') frame.dataset.diagramState = data;
            clearTimeout(timeout);
            channel.port1.close();
        };
        frame.contentWindow.postMessage({ diagram: block.source }, '*', [channel.port2]);
    }, { once: true });
    frame.src = renderer.href;
    const source = element('details');
    source.append(element('summary', 'Código Mermaid'), element('pre', block.source));
    part.append(frame, source);
}

function imageEditor(part, block, url, submit) {
    if (block.answered) {
        part.append(element('p', 'Imagem editada enviada.', 'chat-block-status'));
        return;
    }
    const editor = element('details', '', 'chat-block-editor');
    const form = element('form', '', 'chat-block-form');
    const canvas = element('canvas', '', 'chat-block-canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'Prévia da imagem editada');
    const controls = element('div', '', 'chat-block-actions');
    const aspectLabel = element('label', 'Recorte', 'chat-block-label');
    const aspect = element('select');
    for (const [value, label] of [['0', 'Original'], ['1', 'Quadrado'], ['1.7777778', 'Paisagem'], ['0.8', 'Retrato']]) {
        const option = element('option', label);
        option.value = value;
        aspect.append(option);
    }
    aspectLabel.append(aspect);
    const status = actionStatus();
    const send = button('Enviar imagem editada', null, 'submit');
    const image = new Image();
    let angle = 0;
    let ready = false;
    let revision = 0;
    let encoded;
    const draw = () => {
        if (!ready) return;
        const sideways = angle % 180 !== 0;
        const width = sideways ? image.naturalHeight : image.naturalWidth;
        const height = sideways ? image.naturalWidth : image.naturalHeight;
        const ratio = Number(aspect.value);
        const croppedWidth = ratio ? Math.min(width, height * ratio) : width;
        const croppedHeight = ratio ? Math.min(height, width / ratio) : height;
        const scale = Math.min(1, 1600 / Math.max(croppedWidth, croppedHeight));
        canvas.width = Math.max(1, Math.round(croppedWidth * scale));
        canvas.height = Math.max(1, Math.round(croppedHeight * scale));
        const ctx = canvas.getContext('2d');
        ctx.translate(canvas.width / 2, canvas.height / 2);
        ctx.rotate(angle * Math.PI / 180);
        ctx.drawImage(image, -image.naturalWidth * scale / 2, -image.naturalHeight * scale / 2,
            image.naturalWidth * scale, image.naturalHeight * scale);
        revision += 1;
        encoded = undefined;
    };
    aspect.addEventListener('change', draw);
    image.addEventListener('load', () => { ready = true; draw(); });
    image.addEventListener('error', () => { status.textContent = 'A imagem original está indisponível.'; });
    editor.addEventListener('toggle', () => {
        if (editor.open && !image.src) image.src = url;
    });
    controls.append(aspectLabel, button('Girar 90°', () => { angle = (angle + 90) % 360; draw(); }),
        button('Restaurar', () => { angle = 0; aspect.value = '0'; draw(); }));
    const note = element('textarea');
    note.rows = 2;
    note.maxLength = 4000;
    note.setAttribute('aria-label', 'Comentário sobre a edição');
    note.placeholder = 'Comentário opcional';
    form.append(canvas, controls, note, send, status);
    bindSubmit(form, status, send, submit, async () => {
        if (!ready || (!angle && aspect.value === '0')) throw new Error('Gire a imagem ou escolha um recorte.');
        const current = revision;
        const file = encoded ?? await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
        if (revision !== current) throw new Error('A prévia mudou. Confira a imagem e tente novamente.');
        encoded = file;
        if (!encoded) throw new Error('Não foi possível preparar a imagem.');
        return [{ text: note.value.trim() }, encoded];
    });
    editor.append(element('summary', 'Editar imagem'), form);
    part.append(editor);
}

export function renderResponseBlocks(container, message, codeTemplate, { renderFile, imageUrl, submit }) {
    const attachments = new Map((message.attachments ?? []).map(file => [file.id, file]));
    const existing = new Map([...container.children].map(node => [renderedBlocks.get(node)?.key, node]));
    const ordered = [];
    for (const [index, block] of message.blocks.entries()) {
        const key = block.id ?? index;
        const file = attachments.get(block.attachment_id);
        const signature = JSON.stringify([block, file]);
        const previous = existing.get(key);
        if (renderedBlocks.get(previous)?.signature === signature) {
            ordered.push(previous);
            continue;
        }
        const part = element('section', '', 'chat-content-block');
        renderedBlocks.set(part, { key, signature });
        part.dataset.blockType = block.type;
        if (block.id) part.dataset.blockId = block.id;
        const reply = (value, file) => submit(block, value, file);
        if (block.type === 'markdown' || block.type === 'text' && !block.id) {
            renderMessageText(part, block.text, codeTemplate);
        } else if (block.type === 'text' || block.type === 'notice') {
            part.append(element('p', block.text, 'chat-block-plaintext'));
        } else if (block.type === 'table' || block.type === 'grid') {
            table(part, block, reply);
        } else if (block.type === 'chart') {
            chart(part, block);
        } else if (block.type === 'question') {
            question(part, block, reply);
        } else if (block.type === 'html') {
            staticHtml(part, block);
        } else if (block.type === 'svg') {
            vector(part, block);
        } else if (block.type === 'mermaid') {
            diagram(part, block);
        } else if (block.type === 'miniapp' && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(block.slug)) {
            const link = element('a', block.title);
            link.href = `/apps/${encodeURIComponent(block.slug)}`;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            part.append(link);
        } else if (block.attachment_id) {
            const media = renderFile(file, block.type, block.caption);
            if (media) part.append(media);
            else part.append(element('p', 'Anexo indisponível.'));
            if (block.type === 'image_edit' && media) imageEditor(part, block, imageUrl(file), reply);
        }
        if (block.caption && !['table', 'grid', 'sticker'].includes(block.type)) {
            part.append(element('p', block.caption, 'chat-block-caption'));
        }
        if (!part.hasChildNodes()) part.append(element('p', 'Este conteúdo está indisponível.'));
        ordered.push(part);
    }
    const retained = new Set(ordered);
    for (const child of [...container.childNodes]) {
        if (!retained.has(child)) child.remove();
    }
    let next = container.firstChild;
    for (const part of ordered) {
        if (part === next) next = next.nextSibling;
        else container.insertBefore(part, next);
    }
}
