const drafts = new WeakMap();

function editor(container) {
    let state = drafts.get(container);
    if (!state) {
        const writing = container.querySelector('[data-signature-writing]');
        state = {writing, original: [...writing.childNodes].map(node => node.cloneNode(true))};
        drafts.set(container, state);
    }
    return state;
}

function caretIn(writing) {
    const selection = document.getSelection();
    if (!selection.rangeCount) return null;
    const range = selection.getRangeAt(0);
    return writing.contains(range.commonAncestorContainer) ? range.cloneRange() : null;
}

function placeCaret(writing, range) {
    writing.focus({preventScroll: true});
    const selection = document.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
}

function insertText(writing, text) {
    const range = caretIn(writing);
    if (!range || !text) return;
    const node = document.createTextNode(text.replace(/\r\n?/g, '\n'));
    range.deleteContents();
    range.insertNode(node);
    range.setStart(node, node.length);
    range.collapse(true);
    placeCaret(writing, range);
    writing.dispatchEvent(new Event('input', {bubbles: true}));
}

export function insertSignatureImage(container, canvas, upload) {
    const {writing, insertion} = editor(container);
    const current = writing.querySelector('[data-signature-image]');
    const marker = container.querySelector('[data-signature-image-template]').content.firstElementChild.cloneNode(true);
    marker.prepend(canvas);
    marker.dataset.signaturePrepared = '';
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'Imagem da assinatura');
    const range = document.createRange();
    if (current) {
        current.replaceWith(marker);
    } else if (insertion && writing.contains(insertion.startContainer)) {
        insertion.collapse(true);
        insertion.insertNode(marker);
    } else {
        if (writing.textContent) writing.append('\n');
        writing.append(marker);
    }
    range.setStartAfter(marker);
    range.collapse(true);
    placeCaret(writing, range);
    editor(container).upload = upload;
    refreshToolbar(container);
}

function refreshToolbar(container) {
    const image = editor(container).writing.querySelector('[data-signature-image]');
    const button = container.querySelector('[data-signature-choose]');
    const label = image ? 'Substituir imagem' : 'Inserir imagem';
    button.setAttribute('aria-label', label);
    button.title = label;
    container.querySelector('[data-signature-saved]').hidden = !image || image.hasAttribute('data-signature-prepared');
}

export function serializeSignature(container) {
    const {writing, upload} = editor(container);
    const form = container.closest('form');
    let lines = '';
    let position = '';
    let image = null;
    function read(node) {
        if (node.nodeType === Node.TEXT_NODE) {
            lines += node.data.replaceAll('\u00a0', ' ');
            return;
        }
        if (!(node instanceof HTMLElement)) return;
        if (node.hasAttribute('data-signature-image')) {
            position = [...lines].length;
            image = node;
            return;
        }
        if (node.matches('br')) {
            lines += '\n';
            return;
        }
        if (node.matches('div, p') && (lines || image) && !lines.endsWith('\n')) lines += '\n';
        node.childNodes.forEach(read);
    }
    if (!(writing.childNodes.length === 1 && writing.firstChild.nodeName === 'BR')) writing.childNodes.forEach(read);
    if ([...lines].length > 4000) {
        writing.focus();
        return 'Use até 4.000 caracteres na assinatura.';
    }
    form.elements.signature_text.value = lines;
    form.elements.image_offset.value = position;
    form.elements.remove_signature_image.value = image ? '' : '1';
    form.elements.signature_upload.value = image?.hasAttribute('data-signature-prepared') ? upload : '';
    return '';
}

document.addEventListener('selectionchange', () => {
    const node = document.getSelection()?.anchorNode;
    const writing = (node instanceof Element ? node : node?.parentElement)?.closest('[data-signature-writing]');
    if (!writing) return;
    const container = writing.closest('[data-signature-editor]');
    editor(container).lastCaret = caretIn(writing);
});

document.addEventListener('click', ({target}) => {
    const button = target.closest('[data-signature-choose], [data-signature-remove]');
    if (!button) return;
    const container = button.closest('[data-signature-editor]');
    const state = editor(container);
    if (button.hasAttribute('data-signature-choose')) {
        state.insertion = caretIn(state.writing) ?? state.lastCaret;
        container.querySelector('[data-signature-file]').click();
        return;
    }
    const marker = button.closest('[data-signature-image]');
    const range = document.createRange();
    range.setStartBefore(marker);
    range.collapse(true);
    marker.remove();
    placeCaret(state.writing, range);
    refreshToolbar(container);
    const status = container.querySelector('[data-signature-status]');
    status.hidden = true;
    status.textContent = '';
});

document.addEventListener('input', ({target}) => {
    if (target.matches('[data-signature-writing]')) refreshToolbar(target.closest('[data-signature-editor]'));
});

document.addEventListener('focusin', ({target}) => {
    if (target.matches('[data-signature-writing]')) editor(target.closest('[data-signature-editor]'));
});

document.addEventListener('beforeinput', event => {
    if (!event.target.matches('[data-signature-writing]')) return;
    if (event.inputType === 'insertParagraph' || event.inputType === 'insertLineBreak') {
        event.preventDefault();
        insertText(event.target, '\n');
    } else if (event.inputType.startsWith('format')) {
        event.preventDefault();
    }
});

document.addEventListener('paste', event => {
    const writing = event.target.closest('[data-signature-writing]');
    if (!writing) return;
    event.preventDefault();
    insertText(writing, event.clipboardData?.getData('text/plain') ?? '');
});

document.addEventListener('drop', event => {
    if (event.target.closest('[data-signature-writing]')) event.preventDefault();
});

document.addEventListener('reset', ({target}) => {
    const container = target.querySelector('[data-signature-editor]');
    const state = container && drafts.get(container);
    if (!state) return;
    queueMicrotask(() => {
        state.writing.replaceChildren(...state.original.map(node => node.cloneNode(true)));
        state.lastCaret = state.insertion = null;
        state.upload = '';
        refreshToolbar(container);
    });
});
