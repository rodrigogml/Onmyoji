const editors = new WeakMap();
const label = (width, height, bytes) => `${width} × ${height} px · ${bytes.toLocaleString('pt-BR')} bytes`;

function editorFields(container) {
    const form = container.closest('form');
    return {
        container, form,
        file: container.querySelector('[data-signature-file]'),
        source: container.querySelector('[data-signature-source]'),
        preview: container.querySelector('[data-signature-preview]'),
        status: container.querySelector('[data-signature-status]'),
        crop: container.querySelector('[data-signature-crop]'),
        prepare: container.querySelector('[data-signature-prepare]'),
        upload: form.elements.signature_upload,
        edges: [...container.querySelectorAll('[data-signature-edge]')],
        limits: [...container.querySelectorAll('[data-signature-limit]')],
    };
}

function report(editor, message = '') {
    editor.status.hidden = !message;
    editor.status.textContent = message;
}

function invalidate(editor, message = 'Confirme o recorte ou a redução da imagem antes de salvar.') {
    editor.upload.value = '';
    editor.preview.hidden = true;
    editor.file.setCustomValidity(message);
}

function fullArea(image) {
    return {x: 0, y: 0, width: image.width, height: image.height};
}

function selectedArea(editor) {
    const {rect, bitmap} = editor;
    return rect.x !== 0 || rect.y !== 0 || rect.width !== bitmap.width || rect.height !== bitmap.height;
}

function renderCrop(editor) {
    const {source, bitmap, rect} = editor;
    const context = source.getContext('2d');
    context.drawImage(bitmap, 0, 0, source.width, source.height);
    const sx = source.width / bitmap.width;
    const sy = source.height / bitmap.height;
    const x = rect.x * sx;
    const y = rect.y * sy;
    const width = rect.width * sx;
    const height = rect.height * sy;
    context.fillStyle = 'rgba(11, 16, 28, 0.60)';
    context.fillRect(0, 0, source.width, y);
    context.fillRect(0, y, x, height);
    context.fillRect(x + width, y, source.width - x - width, height);
    context.fillRect(0, y + height, source.width, source.height - y - height);
    context.strokeStyle = '#fff';
    context.strokeRect(x, y, width, height);
    for (const field of editor.edges) field.value = rect[field.dataset.signatureEdge];
    editor.prepare.textContent = selectedArea(editor) ? 'Aplicar recorte' : 'Confirmar redução';
}

function resetImage(container) {
    const editor = editors.get(container) ?? editorFields(container);
    editor.bitmap?.close();
    editors.delete(container);
    editor.file.value = '';
    invalidate(editor, '');
    editor.crop.hidden = true;
    report(editor);
}

async function pickImage(container) {
    const editor = editorFields(container);
    const file = editor.file.files[0];
    editors.get(container)?.bitmap?.close();
    editors.set(container, editor);
    editor.crop.hidden = true;
    if (!file) return resetImage(container);
    invalidate(editor, 'Aguarde o carregamento da imagem.');
    report(editor, 'Carregando imagem…');
    try {
        if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 12 * 1024 * 1024) {
            throw new Error('Escolha um PNG, JPEG ou WebP de até 12 MiB.');
        }
        const bitmap = await createImageBitmap(file);
        if (editors.get(container) !== editor) return bitmap.close();
        editor.bitmap = bitmap;
        if (bitmap.width * bitmap.height > 20_000_000) throw new Error('Escolha uma imagem de até 20 megapixels.');
        editor.rect = fullArea(bitmap);
        editor.type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/png';
        const scale = Math.min(1, 640 / bitmap.width, 280 / bitmap.height);
        editor.source.width = Math.max(1, Math.round(bitmap.width * scale));
        editor.source.height = Math.max(1, Math.round(bitmap.height * scale));
        editor.crop.hidden = false;
        invalidate(editor);
        renderCrop(editor);
        const info = label(bitmap.width, bitmap.height, file.size);
        const above = bitmap.width > 600 || bitmap.height > 200 || file.size > 120 * 1024;
        report(editor, above ? `${info}. Acima da recomendação de 600 × 200 px ou 122.880 bytes. Recorte ou confirme a redução.` : info);
    } catch (error) {
        if (editors.get(container) !== editor) return;
        editor.bitmap?.close();
        editor.bitmap = null;
        const message = error instanceof DOMException ? 'Não foi possível abrir essa imagem.' : error.message;
        editor.file.setCustomValidity(message);
        report(editor, message);
    }
}

function resizePreview(editor, width, height) {
    const {preview, bitmap, rect} = editor;
    preview.width = width;
    preview.height = height;
    const context = preview.getContext('2d');
    context.imageSmoothingQuality = 'high';
    context.drawImage(bitmap, rect.x, rect.y, rect.width, rect.height, 0, 0, width, height);
}

async function prepareImage(editor) {
    if (!editor.limits.every(input => input.reportValidity())) return;
    const [width, height, kib] = editor.limits.map(input => input.valueAsNumber);
    const {rect, preview, upload, file} = editor;
    let ratio = Math.min(1, width / rect.width, height / rect.height);
    editor.prepare.disabled = true;
    try {
        let blob;
        do {
            resizePreview(editor, Math.max(1, Math.floor(rect.width * ratio)), Math.max(1, Math.floor(rect.height * ratio)));
            blob = await new Promise(resolve => preview.toBlob(resolve, editor.type, 0.85));
            if (editors.get(editor.container) !== editor || rect !== editor.rect) return;
            if (!blob) throw new Error('Não foi possível preparar essa imagem.');
            ratio *= 0.8;
        } while (blob.size > kib * 1024);
        const data = new Uint8Array(await blob.arrayBuffer());
        if (editors.get(editor.container) !== editor || rect !== editor.rect) return;
        let binary = '';
        for (const byte of data) binary += String.fromCharCode(byte);
        upload.value = btoa(binary);
        preview.hidden = false;
        file.setCustomValidity('');
        if (editor.form.elements.remove_signature_image) editor.form.elements.remove_signature_image.checked = false;
        report(editor, `Prévia pronta · ${label(preview.width, preview.height, blob.size)}. Salve a assinatura para aplicar.`);
    } catch (error) {
        if (editors.get(editor.container) !== editor) return;
        invalidate(editor);
        report(editor, error.message);
    } finally {
        editor.prepare.disabled = false;
    }
}

function selectArea(editor, area) {
    editor.rect = area;
    invalidate(editor);
    renderCrop(editor);
}

document.addEventListener('change', ({target}) => {
    const container = target.closest('[data-signature-editor]');
    if (!container) return;
    if (target.matches('[data-signature-file]')) {
        void pickImage(container);
        return;
    }
    const editor = editors.get(container);
    if (!editor?.bitmap) return;
    if (target.matches('[data-signature-limit]')) {
        editor.rect = {...editor.rect};
        invalidate(editor);
    } else if (target.matches('[data-signature-edge]')) {
        const {bitmap} = editor;
        const [left, top, width, height] = editor.edges.map(input => Math.round(input.valueAsNumber) || 0);
        const x = Math.max(0, Math.min(bitmap.width - 1, left));
        const y = Math.max(0, Math.min(bitmap.height - 1, top));
        selectArea(editor, {x, y, width: Math.max(1, Math.min(bitmap.width - x, width)), height: Math.max(1, Math.min(bitmap.height - y, height))});
    }
});

document.addEventListener('click', ({target}) => {
    const button = target.closest('[data-signature-full], [data-signature-clear], [data-signature-prepare]');
    if (!button) return;
    const container = button.closest('[data-signature-editor]');
    if (button.hasAttribute('data-signature-clear')) {
        resetImage(container);
        container.querySelector('[data-signature-file]').focus();
        return;
    }
    const editor = editors.get(container);
    if (!editor?.bitmap) return;
    if (button.hasAttribute('data-signature-full')) selectArea(editor, fullArea(editor.bitmap));
    else void prepareImage(editor);
});

function point(event, editor) {
    const bounds = editor.source.getBoundingClientRect();
    const x = Math.max(0, Math.min(editor.bitmap.width, Math.round((event.clientX - bounds.left) * editor.bitmap.width / bounds.width)));
    const y = Math.max(0, Math.min(editor.bitmap.height, Math.round((event.clientY - bounds.top) * editor.bitmap.height / bounds.height)));
    return {x, y};
}

document.addEventListener('pointerdown', event => {
    const editor = editors.get(event.target.closest('[data-signature-editor]'));
    if (!editor?.bitmap || event.target !== editor.source || event.button !== 0) return;
    editor.drag = point(event, editor);
    editor.source.setPointerCapture(event.pointerId);
});

document.addEventListener('pointermove', event => {
    const editor = editors.get(event.target.closest('[data-signature-editor]'));
    if (!editor?.drag) return;
    const start = editor.drag;
    const end = point(event, editor);
    const width = Math.abs(start.x - end.x);
    const height = Math.abs(start.y - end.y);
    if (width && height) selectArea(editor, {x: Math.min(start.x, end.x), y: Math.min(start.y, end.y), width, height});
});

for (const type of ['pointerup', 'pointercancel']) {
    document.addEventListener(type, ({target}) => {
        const editor = editors.get(target.closest('[data-signature-editor]'));
        if (editor) editor.drag = null;
    });
}

document.addEventListener('reset', ({target}) => {
    const container = target.querySelector('[data-signature-editor]');
    if (container) queueMicrotask(() => resetImage(container));
});
