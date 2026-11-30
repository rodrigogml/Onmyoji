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
