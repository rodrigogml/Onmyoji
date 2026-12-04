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
