import { renderMessageText } from './chat-format.js';
import { messageTextLimit } from './chat-shared-content.js';

// Resolve o campo a cada atalho: a navegação do portal pode substituir o chat.
document.addEventListener('keydown', (event) => {
    if (!event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey || event.isComposing
        || !(event.code === 'Slash' || event.key === '/' || event.key === '?')) return;

    const modal = document.querySelector('dialog:modal');
    const input = [...document.querySelectorAll('[data-chat-input]')].find((field) => {
        if (field.matches(':disabled') || field.readOnly || field.closest('[inert]')
            || (modal && !modal.contains(field)) || !field.getClientRects().length) return false;
        const style = getComputedStyle(field);
        return style.visibility === 'visible';
    });
    if (!input) return;
    input.focus();
    if (document.activeElement === input) event.preventDefault();
});

/** Acompanha quebras de linha e mudanças de largura em navegadores sem field-sizing. */
export function bindComposerSize(input) {
    if (CSS.supports('field-sizing', 'content')) return () => {};
    let lastValue;
    let lastWidth;
    function resize() {
        const width = input.offsetWidth;
        if (!width || (lastValue === input.value && lastWidth === width)) return;
        lastWidth = width;
        lastValue = input.value;
        const scroll = input.scrollTop;
        const following = scroll + input.clientHeight >= input.scrollHeight - 1;
        input.style.height = 'auto';
        input.style.height = input.scrollHeight + 'px';
        input.scrollTop = following ? input.scrollHeight : scroll;
    }
    new ResizeObserver(resize).observe(input);
    resize();
    return resize;
}

const previewFormatting = 'h1,h2,h3,h4,h5,h6,strong,b,em,i,u,del,s,ul,ol,blockquote,code,hr,a,table,details';

export function bindChatComposer(input, codeTemplate) {
    const resize = bindComposerSize(input);
    const preview = input.form.querySelector('[data-chat-markdown-preview]');
    const content = preview.querySelector('[data-chat-markdown-content]');
    let lastText;
    let frame;
    return () => {
        resize();
        if (frame || lastText === input.value) return;
        frame = requestAnimationFrame(() => {
            frame = null;
            if (lastText === input.value) return;
            lastText = input.value;
            const rendered = document.createDocumentFragment();
            if (lastText.length <= messageTextLimit * 2 && lastText.trim() && [...lastText].length <= messageTextLimit) {
                renderMessageText(rendered, lastText, codeTemplate);
            }
            preview.hidden = !rendered.querySelector(previewFormatting);
            if (preview.hidden) content.replaceChildren();
            else content.replaceChildren(rendered);
        });
    };
}

const longClipboardText = /^[\s\S]{3001}/u;
const bitmaps = new Set(['image/bmp', 'image/x-bmp', 'image/x-ms-bmp', 'image/x-windows-bmp']);
const clipboardImages = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp', ...bitmaps]);

export function bindComposerPaste(input, { pasteImages, attachText }) {
    let pasteAsText = false;
    const isPasteKey = (event) => event.code === 'KeyV' || event.key.toLowerCase() === 'v';
    input.addEventListener('keydown', (event) => {
        pasteAsText = isPasteKey(event) && (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey;
    });
    input.addEventListener('keyup', () => { pasteAsText = false; });
    input.addEventListener('blur', () => { pasteAsText = false; });
    input.addEventListener('paste', (event) => {
        const { clipboardData } = event;
        const forceText = pasteAsText;
        pasteAsText = false;
        if (!clipboardData || event.defaultPrevented || input.readOnly || input.disabled) return;
        const text = clipboardData.getData('text/plain');
        if (forceText && text) return;
        const files = clipboardData.files.length ? [...clipboardData.files]
            : [...clipboardData.items].filter((item) => item.kind === 'file').map((item) => item.getAsFile());
        const images = files.filter((file) => clipboardImages.has(file?.type));
        if (images.length) {
            event.preventDefault();
            pasteImages(images);
        } else if (longClipboardText.test(text)) {
            event.preventDefault();
            attachText(new File([text], 'texto-colado.txt', { type: 'text/plain' }));
        }
    });
}

export async function preparePastedImages(files) {
    const results = await Promise.allSettled(files.map(async (file) => {
        if (!bitmaps.has(file.type)) return file;
        // A Web UI exibe PNG no histórico e o gateway o reconhece como imagem do prompt.
        const bitmap = await createImageBitmap(file);
        const canvas = document.createElement('canvas');
        try {
            canvas.width = bitmap.width;
            canvas.height = bitmap.height;
            canvas.getContext('2d').drawImage(bitmap, 0, 0);
            const png = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
            if (!png) throw new Error('bitmap_conversion_failed');
            return new File([png], file.name.replace(/(?:\.bmp|\.dib)?$/i, '.png'), { type: 'image/png' });
        } finally {
            bitmap.close();
        }
    }));
    return { images: results.flatMap((result) => result.status === 'fulfilled' ? [result.value] : []),
        failed: results.some((result) => result.status === 'rejected') };
}

export function pastedTextInsertion(input, text) {
    const start = input.selectionStart;
    const insert = text.replace(/\r\n?/g, '\n');
    return {
        text: input.value.slice(0, start) + insert + input.value.slice(input.selectionEnd),
        caret: start + insert.length,
    };
}
