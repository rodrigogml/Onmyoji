import {insertSignatureImage, serializeSignature} from './mcp-email-signature-editor.js';

const crops = new WeakMap();
const label = (width, height, bytes) => `${width} × ${height} px · ${bytes.toLocaleString('pt-BR')} bytes`;
const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));
const fullArea = ({width, height}) => ({x: 0, y: 0, width, height});
const isFull = ({rect, bitmap}) => rect.x === 0 && rect.y === 0 && rect.width === bitmap.width && rect.height === bitmap.height;

function cropFields(container) {
    const panel = container.querySelector('[data-signature-crop]');
    return {
        container,
        file: container.querySelector('[data-signature-file]'),
        source: container.querySelector('[data-signature-source]'),
        viewport: container.querySelector('[data-signature-viewport]'),
        selection: container.querySelector('[data-signature-selection]'),
        outputSize: panel.querySelector('[data-signature-output-size]'),
        panel,
        cancel: container.querySelector('[data-signature-clear]'),
        prepare: container.querySelector('[data-signature-prepare]'),
        save: container.closest('dialog').querySelector('button[type="submit"]'),
        edges: [...container.querySelectorAll('[data-signature-edge]')],
        maxWidth: Number(panel.dataset.maxWidth),
        maxHeight: Number(panel.dataset.maxHeight),
        maxBytes: Number(panel.dataset.maxKib) * 1024,
    };
}

function report(container, message = '', warning = false) {
    const status = container.querySelector('[data-signature-status]');
    status.hidden = !message;
    status.textContent = message;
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
    crop.prepare.textContent = isFull(crop) ? 'Inserir imagem reduzida' : 'Inserir recorte';
}

function clearCrop(container) {
    const crop = crops.get(container) ?? cropFields(container);
    crop.bitmap?.close();
    crops.delete(container);
    crop.file.value = '';
    crop.panel.hidden = crop.cancel.hidden = true;
    crop.save.disabled = false;
    report(container);
}

async function pickImage(container) {
    const crop = cropFields(container);
    const file = crop.file.files[0];
    if (!file) return;
    crops.get(container)?.bitmap?.close();
    crops.set(container, crop);
    crop.panel.hidden = true;
    crop.cancel.hidden = false;
    crop.save.disabled = true;
    report(container, 'Carregando imagem…');
    try {
        if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 12 * 1024 * 1024) {
            throw new Error('Escolha um PNG, JPEG ou WebP de até 12 MiB.');
        }
        const bitmap = await createImageBitmap(file);
        if (crops.get(container) !== crop) return bitmap.close();
        crop.bitmap = bitmap;
        if (bitmap.width * bitmap.height > 20_000_000) throw new Error('Escolha uma imagem de até 20 megapixels.');
        crop.rect = fullArea(bitmap);
        crop.type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/png';
        const scale = Math.min(1, 640 / bitmap.width, 280 / bitmap.height);
        crop.source.width = Math.max(1, Math.round(bitmap.width * scale));
        crop.source.height = Math.max(1, Math.round(bitmap.height * scale));
        crop.panel.hidden = false;
        renderCrop(crop);
        const info = label(bitmap.width, bitmap.height, file.size);
        const above = bitmap.width > crop.maxWidth || bitmap.height > crop.maxHeight || file.size > crop.maxBytes;
        report(container, above ? `Original ${info}. Acima do limite de saída.` : `Original ${info}`, above);
        crop.panel.scrollIntoView({block: 'nearest'});
    } catch (error) {
        if (crops.get(container) !== crop) return;
        crop.bitmap?.close();
        crop.bitmap = null;
        const message = error instanceof DOMException ? 'Não foi possível abrir essa imagem.' : error.message;
        report(container, message, true);
    }
}

async function prepareImage(crop) {
    const {rect, bitmap, container} = crop;
    const canvas = document.createElement('canvas');
    let ratio = outputScale(crop);
    crop.prepare.disabled = true;
    try {
        let blob;
        do {
            [canvas.width, canvas.height] = scaledSize(rect, ratio);
            const context = canvas.getContext('2d');
            context.imageSmoothingQuality = 'high';
            context.drawImage(bitmap, rect.x, rect.y, rect.width, rect.height, 0, 0, canvas.width, canvas.height);
            blob = await new Promise(resolve => canvas.toBlob(resolve, crop.type, 0.85));
            if (crops.get(container) !== crop || rect !== crop.rect) return;
            if (!blob) throw new Error('Não foi possível preparar essa imagem.');
            ratio *= 0.8;
        } while (blob.size > crop.maxBytes);
        const data = new Uint8Array(await blob.arrayBuffer());
        if (crops.get(container) !== crop || rect !== crop.rect) return;
        let binary = '';
        for (const byte of data) binary += String.fromCharCode(byte);
        clearCrop(container);
        insertSignatureImage(container, canvas, btoa(binary));
        report(container, label(canvas.width, canvas.height, blob.size));
    } catch (error) {
        if (crops.get(container) === crop) report(container, error.message, true);
    } finally {
        crop.prepare.disabled = false;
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

const activeCrop = target => crops.get(target.closest('[data-signature-editor]'));

document.addEventListener('change', ({target}) => {
    const container = target.closest('[data-signature-editor]');
    if (!container) return;
    if (target.matches('[data-signature-file]')) {
        void pickImage(container);
        return;
    }
    const crop = crops.get(container);
    if (!crop?.bitmap || !target.matches('[data-signature-edge]')) return;
    const {bitmap} = crop;
    const [left, top, width, height] = crop.edges.map(input => Math.round(input.valueAsNumber) || 0);
    const x = clamp(left, 0, bitmap.width - 1);
    const y = clamp(top, 0, bitmap.height - 1);
    selectArea(crop, {x, y, width: clamp(width, 1, bitmap.width - x), height: clamp(height, 1, bitmap.height - y)});
});

document.addEventListener('click', ({target}) => {
    const button = target.closest('[data-signature-full], [data-signature-clear], [data-signature-prepare]');
    if (!button) return;
    const container = button.closest('[data-signature-editor]');
    if (button.hasAttribute('data-signature-clear')) {
        clearCrop(container);
        container.querySelector('[data-signature-choose]').focus();
        return;
    }
    const crop = crops.get(container);
    if (!crop?.bitmap) return;
    if (button.hasAttribute('data-signature-full')) selectArea(crop, fullArea(crop.bitmap));
    else void prepareImage(crop);
});

document.addEventListener('pointerdown', event => {
    if (!event.target.closest('[data-signature-viewport]')) return;
    const crop = activeCrop(event.target);
    if (!crop?.bitmap || crop.drag || event.button !== 0) return;
    const handle = event.target.closest('[data-signature-handle]');
    const inside = crop.selection.contains(event.target);
    const mode = handle ? 'resize' : inside && !isFull(crop) ? 'move' : 'draw';
    crop.drag = {mode, corner: handle?.dataset.signatureHandle, start: point(event, crop), rect: crop.rect, pointer: event.pointerId};
    crop.viewport.setPointerCapture(event.pointerId);
});

document.addEventListener('pointermove', event => {
    const crop = activeCrop(event.target);
    if (!crop?.drag || crop.drag.pointer !== event.pointerId) return;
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
    if (!crop?.bitmap) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    const [dx, dy] = delta.map(value => value * step);
    const corner = event.target.dataset.signatureHandle;
    selectArea(crop, corner ? resized(crop.rect, corner, dx, dy, crop.bitmap) : translated(crop.rect, dx, dy, crop.bitmap));
});

document.addEventListener('submit', event => {
    const container = event.target.querySelector('[data-signature-editor]');
    if (!container) return;
    const crop = crops.get(container);
    const error = crop ? 'Insira ou cancele a imagem selecionada antes de salvar.' : serializeSignature(container);
    if (!error) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (crop) (crop.bitmap ? crop.prepare : crop.cancel).focus();
    report(container, error, true);
}, true);

document.addEventListener('reset', ({target}) => {
    const container = target.querySelector('[data-signature-editor]');
    if (container) queueMicrotask(() => clearCrop(container));
});
