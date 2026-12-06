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

export function insertSignatureImage(container, image, ticket) {
    const {writing, insertion} = editor(container);
    const template = container.querySelector('[data-signature-image-template]');
    const marker = document.importNode(template.content.firstElementChild, true);
    marker.prepend(image);
    marker.dataset.signatureTicket = ticket;
    const range = document.createRange();
    if (insertion && writing.contains(insertion.startContainer)) {
        insertion.collapse(true);
        insertion.insertNode(marker);
    } else {
        if (writing.childNodes.length === 1 && writing.firstChild.nodeName === 'BR') writing.replaceChildren();
        if (writing.hasChildNodes()) writing.append('\n');
        writing.append(marker);
    }
    range.setStartAfter(marker);
    range.collapse(true);
    placeCaret(writing, range);
}

export function serializeSignature(container) {
    const {writing} = editor(container);
    const form = container.closest('form');
    let lines = '';
    const items = [];
    function read(node) {
        if (node.nodeType === Node.TEXT_NODE) {
            lines += node.data.replaceAll('\u00a0', ' ');
            return;
        }
        if (!(node instanceof HTMLElement)) return;
        if (node.hasAttribute('data-signature-image')) {
            const offset = [...lines].length;
            const {signatureTicket: ticket, signatureAsset: asset} = node.dataset;
            items.push(ticket ? {ticket, offset} : {asset, offset});
            return;
        }
        if (node.matches('br')) {
            lines += '\n';
            return;
        }
        if (node.matches('div, p') && (lines || items.length) && !lines.endsWith('\n')) lines += '\n';
        node.childNodes.forEach(read);
    }
    if (!(writing.childNodes.length === 1 && writing.firstChild.nodeName === 'BR')) writing.childNodes.forEach(read);
    if ([...lines].length > 4000) {
        writing.focus();
        return 'Use até 4.000 caracteres na assinatura.';
    }
    if (items.length > 100) {
        return 'Use até 100 imagens na assinatura. Remova algumas imagens antes de salvar.';
    }
    form.elements.signature_text.value = lines;
    form.elements.signature_items.value = JSON.stringify(items);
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
    const status = container.querySelector('[data-signature-status]');
    status.hidden = true;
    status.textContent = '';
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
    });
});
