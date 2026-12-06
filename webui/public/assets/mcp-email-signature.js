import {insertSignatureImage, serializeSignature} from './mcp-email-signature-editor.js';

const crops = new WeakMap();
const signatureDialogs = 'dialog:is(:has([data-signature-editor]), [data-signature-crop])[open]';
const label = (width, height, bytes) => `${width} × ${height} px · ${bytes.toLocaleString('pt-BR')} bytes`;
const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));
const fullArea = ({width, height}) => ({x: 0, y: 0, width, height});
const isFull = ({rect, bitmap}) => rect.x === 0 && rect.y === 0 && rect.width === bitmap.width && rect.height === bitmap.height;

const viewport = window.visualViewport;
let viewportFrame;

function fitSignatureDialogs() {
    if (!viewport || viewportFrame) return;
    viewportFrame = requestAnimationFrame(() => {
        viewportFrame = null;
        if (Math.abs(viewport.scale - 1) > 0.01) return;
        for (const dialog of document.querySelectorAll(signatureDialogs)) {
            dialog.style.setProperty('--signature-viewport-center', `${viewport.offsetTop + viewport.height / 2}px`);
            dialog.style.setProperty('--signature-viewport-height', `${viewport.height}px`);
            const writing = dialog.querySelector('[data-signature-writing]:focus');
            const selection = writing && document.getSelection();
            if (!selection?.rangeCount || !writing.contains(selection.focusNode)) continue;
            const cursor = selection.getRangeAt(0).cloneRange();
            cursor.setStart(selection.focusNode, selection.focusOffset);
            cursor.collapse(true);
            const caret = cursor.getBoundingClientRect();
            if (!caret.height) continue;
            const body = writing.closest('.portal-dialog-body');
            const {top, bottom} = body.getBoundingClientRect();
            if (caret.bottom > bottom - 8) body.scrollTop += caret.bottom - bottom + 8;
            else if (caret.top < top + 8) body.scrollTop += caret.top - top - 8;
        }
    });
}

viewport?.addEventListener('resize', fitSignatureDialogs);
viewport?.addEventListener('scroll', fitSignatureDialogs);
document.addEventListener('focusin', ({target}) => {
    if (target.closest(signatureDialogs)) fitSignatureDialogs();
});

function cropFields(container) {
    const panel = document.getElementById(container.dataset.signatureCropId);
    return {
        container, panel,
        file: container.querySelector('[data-signature-file]'),
        source: panel.querySelector('[data-signature-source]'),
        viewport: panel.querySelector('[data-signature-viewport]'),
        selection: panel.querySelector('[data-signature-selection]'),
        controls: panel.querySelector('[data-signature-crop-controls]'),
        original: panel.querySelector('[data-signature-original]'),
        status: panel.querySelector('[data-signature-crop-status]'),
        outputSize: panel.querySelector('[data-signature-output-size]'),
        full: panel.querySelector('[data-signature-full]'),
        prepare: panel.querySelector('[data-signature-prepare]'),
        edges: [...panel.querySelectorAll('[data-signature-edge]')],
        maxWidth: Number(panel.dataset.maxWidth),
        maxHeight: Number(panel.dataset.maxHeight),
        maxBytes: Number(panel.dataset.maxKib) * 1024,
    };
}

function report(status, message = '', warning = false) {
    status.textContent = message;
    status.hidden = !message;
    status.toggleAttribute('data-signature-warning', warning);
}

function outputScale({rect, maxWidth, maxHeight}) {
    return Math.min(1, maxWidth / rect.width, maxHeight / rect.height);
}

function scaledSize(rect, scale) {
    return [Math.max(1, Math.round(rect.width * scale)), Math.max(1, Math.round(rect.height * scale))];
}

function renderCrop(crop) {
    const {source, bitmap, rect, selection} = crop;
    const context = source.getContext('2d');
    context.clearRect(0, 0, source.width, source.height);
    context.drawImage(bitmap, 0, 0, source.width, source.height);
    const x = source.width * rect.x / bitmap.width;
    const y = source.height * rect.y / bitmap.height;
    const width = source.width * rect.width / bitmap.width;
    const height = source.height * rect.height / bitmap.height;
    context.fillStyle = 'rgba(11, 16, 28, 0.58)';
    context.fillRect(0, 0, source.width, y);
    context.fillRect(0, y, x, height);
    context.fillRect(x + width, y, source.width - x - width, height);
    context.fillRect(0, y + height, source.width, source.height - y - height);
    selection.style.left = `${100 * rect.x / bitmap.width}%`;
    selection.style.top = `${100 * rect.y / bitmap.height}%`;
    selection.style.width = `${100 * rect.width / bitmap.width}%`;
    selection.style.height = `${100 * rect.height / bitmap.height}%`;
    selection.toggleAttribute('data-signature-full-area', isFull(crop));
    for (const field of crop.edges) field.value = rect[field.dataset.signatureEdge];
    const [outputWidth, outputHeight] = scaledSize(rect, outputScale(crop));
    crop.outputSize.textContent = `Saída prevista ${outputWidth} × ${outputHeight} px`;
    crop.prepare.textContent = isFull(crop)
        ? (outputScale(crop) < 1 || crop.originalFile.size > crop.maxBytes ? 'Inserir imagem reduzida' : 'Inserir imagem')
        : 'Inserir recorte';
}

async function pickImage(container) {
    const crop = cropFields(container);
    const file = crop.file.files[0];
    if (!file) return;
    crops.set(crop.panel, crop);
    crop.originalFile = file;
    crop.file.value = '';
    crop.controls.hidden = true;
    crop.prepare.disabled = true;
    crop.panel.querySelector('details').open = false;
    report(crop.status, 'Abrindo a imagem…');
    crop.panel.showModal();
    try {
        if (!file.size) throw new Error('O arquivo está vazio. Cancele e selecione outra imagem.');
        if (file.size > 12 * 1024 * 1024) {
            throw new Error('O original excede 12 MiB. Cancele e selecione um arquivo menor ou exporte uma cópia compactada.');
        }
        if (file.type && !['image/png', 'image/jpeg', 'image/webp', 'application/octet-stream'].includes(file.type)) {
            throw new Error('O formato do arquivo não é compatível. Exporte uma cópia em PNG, JPEG ou WebP.');
        }
        let bitmap;
        try {
            bitmap = await createImageBitmap(file, {imageOrientation: 'from-image'});
        } catch {
            throw new Error('O navegador não conseguiu abrir o arquivo. Exporte uma cópia em PNG, JPEG ou WebP e selecione-a novamente.');
        }
        if (crops.get(crop.panel) !== crop || !crop.panel.open) return bitmap.close();
        crop.bitmap = bitmap;
        if (bitmap.width * bitmap.height > 20_000_000) {
            throw new Error('A resolução original excede 20 megapixels. Exporte uma cópia menor e selecione-a novamente.');
        }
        crop.rect = fullArea(bitmap);
        const scale = Math.min(1, 640 / bitmap.width, 280 / bitmap.height);
        crop.source.width = Math.max(1, Math.round(bitmap.width * scale));
        crop.source.height = Math.max(1, Math.round(bitmap.height * scale));
        renderCrop(crop);
        const above = bitmap.width > crop.maxWidth || bitmap.height > crop.maxHeight || file.size > crop.maxBytes;
        report(crop.original, `Original ${label(bitmap.width, bitmap.height, file.size)}${above ? ' · acima do limite de saída' : ''}`, above);
        report(crop.status);
        crop.controls.hidden = false;
        crop.prepare.disabled = false;
    } catch (error) {
        if (crops.get(crop.panel) !== crop || !crop.panel.open) return;
        crop.bitmap?.close();
        crop.bitmap = null;
        report(crop.status, error.message, true);
    }
}

async function requestImage(form, rect, file, signal) {
    const url = new URL(form.getAttribute('action'), document.baseURI);
    url.searchParams.set('signature_prepare', '1');
    url.searchParams.set('name', form.elements.name.value);
    for (const [key, value] of Object.entries(rect)) url.searchParams.set(key, value);
    let response;
    try {
        response = await fetch(url, {
            method: 'POST', body: file, signal, mode: 'same-origin', credentials: 'same-origin',
            headers: {'Content-Type': 'application/octet-stream', 'Accept': 'application/json', 'X-CSRF-Token': form.elements.csrf.value},
        });
    } catch {
        throw new Error('O envio foi interrompido. Verifique a conexão com o painel e tente novamente.');
    }
    const reply = await response.json().catch(() => null);
    if (!response.ok || !reply?.ok) {
        const messages = {
            401: 'A sessão expirou. Entre no painel novamente para inserir a imagem.',
            403: 'A sessão não autorizou o recorte. Recarregue o painel e tente novamente.',
            413: 'O original excede o limite de envio. Cancele e escolha um arquivo menor.',
        };
        throw new Error(reply?.error?.message || messages[response.status]
            || `O servidor não confirmou o processamento (HTTP ${response.status}). Tente novamente ou consulte o diagnóstico do painel.`);
    }
    return reply.image;
}

function loadPreview(form, metadata) {
    const url = new URL(form.getAttribute('action'), document.baseURI);
    url.searchParams.set('signature_image', form.elements.name.value);
    url.searchParams.set('ticket', metadata.ticket);
    const preview = new Image(metadata.width, metadata.height);
    preview.alt = 'Imagem da assinatura';
    preview.draggable = false;
    return new Promise((resolve, reject) => {
        preview.onload = () => resolve(preview);
        preview.onerror = () => reject(new Error('O recorte foi processado, mas a prévia não carregou. Verifique a conexão e tente inserir novamente.'));
        preview.src = url.href;
    });
}

async function prepareImage(crop) {
    const {container, panel, rect} = crop;
    const form = container.closest('form');
    crop.request = new AbortController();
    crop.prepare.disabled = crop.full.disabled = true;
    for (const field of crop.edges) field.disabled = true;
    panel.setAttribute('aria-busy', 'true');
    report(crop.status, 'Enviando a imagem e preparando o recorte…');
    try {
        const metadata = await requestImage(form, rect, crop.originalFile, crop.request.signal);
        if (crops.get(panel) !== crop || !panel.open) return;
        const preview = await loadPreview(form, metadata);
        if (crops.get(panel) !== crop || !panel.open || !container.isConnected) return;
        crop.inserted = true;
        panel.close();
        insertSignatureImage(container, preview, metadata.ticket);
        report(container.querySelector('[data-signature-status]'), `Imagem inserida · ${label(metadata.width, metadata.height, metadata.bytes)}`);
    } catch (error) {
        if (crops.get(panel) === crop && panel.open) {
            report(crop.status, error.message, true);
            crop.status.scrollIntoView({block: 'nearest'});
        }
    } finally {
        if (crops.get(panel) === crop) {
            crop.request = null;
            crop.prepare.disabled = crop.full.disabled = false;
            for (const field of crop.edges) field.disabled = false;
            panel.removeAttribute('aria-busy');
        }
    }
}

function selectArea(crop, rect) {
    crop.rect = rect;
    renderCrop(crop);
}

function translated(rect, dx, dy, bitmap) {
    return {...rect, x: clamp(rect.x + dx, 0, bitmap.width - rect.width), y: clamp(rect.y + dy, 0, bitmap.height - rect.height)};
}

function resized(rect, corner, dx, dy, bitmap) {
    const right = rect.x + rect.width;
    const bottom = rect.y + rect.height;
    const x = corner.endsWith('w') ? clamp(rect.x + dx, 0, right - 1) : rect.x;
    const y = corner.startsWith('n') ? clamp(rect.y + dy, 0, bottom - 1) : rect.y;
    const endX = corner.endsWith('e') ? clamp(right + dx, x + 1, bitmap.width) : right;
    const endY = corner.startsWith('s') ? clamp(bottom + dy, y + 1, bitmap.height) : bottom;
    return {x, y, width: endX - x, height: endY - y};
}

function point(event, {source, bitmap}) {
    const bounds = source.getBoundingClientRect();
    const x = clamp(Math.round((event.clientX - bounds.left) * bitmap.width / bounds.width), 0, bitmap.width);
    const y = clamp(Math.round((event.clientY - bounds.top) * bitmap.height / bounds.height), 0, bitmap.height);
    return {x, y};
}

const activeCrop = target => crops.get(target.closest('[data-signature-crop]'));

document.addEventListener('change', ({target}) => {
    if (target.matches('[data-signature-file]')) {
        void pickImage(target.closest('[data-signature-editor]'));
        return;
    }
    if (!target.matches('[data-signature-edge]')) return;
    const crop = activeCrop(target);
    if (!crop?.bitmap || crop.request) return;
    const {bitmap} = crop;
    const [left, top, width, height] = crop.edges.map(input => Math.round(input.valueAsNumber) || 0);
    const x = clamp(left, 0, bitmap.width - 1);
    const y = clamp(top, 0, bitmap.height - 1);
    selectArea(crop, {x, y, width: clamp(width, 1, bitmap.width - x), height: clamp(height, 1, bitmap.height - y)});
});

document.addEventListener('click', ({target}) => {
    const button = target.closest('[data-signature-full], [data-signature-clear], [data-signature-prepare]');
    if (!button) return;
    const panel = button.closest('[data-signature-crop]');
    if (button.hasAttribute('data-signature-clear')) {
        panel.close();
        return;
    }
    const crop = crops.get(panel);
    if (!crop?.bitmap || crop.request) return;
    if (button.hasAttribute('data-signature-full')) selectArea(crop, fullArea(crop.bitmap));
    else void prepareImage(crop);
});

document.addEventListener('close', ({target}) => {
    const crop = crops.get(target);
    if (!crop || target.open) return;
    crop.request?.abort();
    crop.bitmap?.close();
    crop.prepare.disabled = true;
    crop.full.disabled = false;
    for (const field of crop.edges) field.disabled = false;
    target.removeAttribute('aria-busy');
    crops.delete(target);
    if (!crop.inserted && crop.container.closest('dialog')?.open) {
        crop.container.querySelector('[data-signature-choose]').focus({preventScroll: true});
    }
}, true);

document.addEventListener('pointerdown', event => {
    if (!event.target.closest('[data-signature-viewport]')) return;
    const crop = activeCrop(event.target);
    if (!crop?.bitmap || crop.request || crop.drag || event.button !== 0) return;
    const handle = event.target.closest('[data-signature-handle]');
    const inside = crop.selection.contains(event.target);
    const mode = handle ? 'resize' : inside && !isFull(crop) ? 'move' : 'draw';
    crop.drag = {mode, corner: handle?.dataset.signatureHandle, start: point(event, crop), rect: crop.rect, pointer: event.pointerId};
    crop.viewport.setPointerCapture(event.pointerId);
});

document.addEventListener('pointermove', event => {
    const crop = activeCrop(event.target);
    if (!crop?.drag || crop.request || crop.drag.pointer !== event.pointerId) return;
    const {mode, start, rect, corner} = crop.drag;
    const end = point(event, crop);
    const dx = end.x - start.x;
    const dy = end.y - start.y;
    if (mode === 'move') selectArea(crop, translated(rect, dx, dy, crop.bitmap));
    else if (mode === 'resize') selectArea(crop, resized(rect, corner, dx, dy, crop.bitmap));
    else if (dx && dy) selectArea(crop, {x: Math.min(start.x, end.x), y: Math.min(start.y, end.y), width: Math.abs(dx), height: Math.abs(dy)});
});

for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    document.addEventListener(type, event => {
        const crop = activeCrop(event.target);
        if (crop?.drag?.pointer === event.pointerId) crop.drag = null;
    });
}

const arrows = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
document.addEventListener('keydown', event => {
    const delta = arrows[event.key];
    if (!delta || !event.target.matches('[data-signature-selection], [data-signature-handle]')) return;
    const crop = activeCrop(event.target);
    if (!crop?.bitmap || crop.request) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    const [dx, dy] = delta.map(value => value * step);
    const corner = event.target.dataset.signatureHandle;
    selectArea(crop, corner ? resized(crop.rect, corner, dx, dy, crop.bitmap) : translated(crop.rect, dx, dy, crop.bitmap));
});

document.addEventListener('submit', event => {
    const container = event.target.querySelector('[data-signature-editor]');
    if (!container) return;
    const error = serializeSignature(container);
    if (!error) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    report(container.querySelector('[data-signature-status]'), error, true);
}, true);
