export function bindBrowserCompact(dialog) {
    const container = dialog.parentElement;
    const timeline = container.querySelector('[data-chat-timeline]');
    const header = dialog.querySelector('[data-browser-view-drag]');
    const grip = dialog.querySelector('[data-browser-view-resize]');
    const mobile = matchMedia('(max-width: 820px)');
    let layout;
    let drag;
    const inset = 8;
    const clamp = (value, min, max) => Math.max(min, Math.min(value, max));

    function travel() {
        return {
            x: Math.max(0, container.clientWidth - dialog.offsetWidth - inset * 2),
            y: Math.max(0, timeline.clientHeight - dialog.offsetHeight - inset * 2),
        };
    }

    function position() {
        if (!layout || !dialog.open) return;
        if (mobile.matches) {
            const ratio = Math.round(dialog.offsetHeight / Math.max(1, container.clientHeight) * 100);
            grip.setAttribute('aria-valuenow', clamp(ratio, 15, 50));
            return;
        }
        dialog.style.setProperty('--browser-compact-max-height', `${Math.max(0, timeline.clientHeight - inset * 2)}px`);
        const space = travel();
        dialog.style.setProperty('--browser-compact-left', `${inset + space.x * (layout.x ?? 1)}px`);
        dialog.style.setProperty('--browser-compact-top', `${timeline.offsetTop + inset + space.y * (layout.y ?? 0)}px`);
    }

    function resize(ratio) {
        layout.ratio = clamp(ratio, 15, 50);
        container.style.setProperty('--browser-dock-height', `${layout.ratio}%`);
        position();
    }

    const observer = new ResizeObserver(position);
    function use(configuration) {
        if (layout === configuration) return;
        layout = configuration;
        drag = undefined;
        observer.disconnect();
        if (!layout) return;
        container.style.setProperty('--browser-dock-height', `${layout.ratio ?? 30}%`);
        position();
        observer.observe(container);
        observer.observe(dialog);
        observer.observe(timeline);
    }

    function start(event) {
        if (!layout || event.button !== 0 || (event.currentTarget === grip) !== mobile.matches) return;
        const box = dialog.getBoundingClientRect();
        drag = { x: event.clientX - box.left, y: event.clientY - box.top, height: box.height, startY: event.clientY };
        event.currentTarget.setPointerCapture(event.pointerId);
        event.preventDefault();
    }

    function move(event) {
        if (!layout || !drag || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
        if (event.currentTarget === grip) {
            resize(100 * (drag.height + event.clientY - drag.startY) / Math.max(1, container.clientHeight));
            return;
        }
        const space = travel();
        if (space.x) layout.x = clamp((event.clientX - container.getBoundingClientRect().left - drag.x - inset) / space.x, 0, 1);
        if (space.y) layout.y = clamp((event.clientY - timeline.getBoundingClientRect().top - drag.y - inset) / space.y, 0, 1);
        position();
    }

    for (const handle of [header, grip]) {
        handle.addEventListener('pointerdown', start);
        handle.addEventListener('pointermove', move);
        handle.addEventListener('lostpointercapture', () => { drag = undefined; });
    }
    grip.addEventListener('keydown', (event) => {
        if (!layout) return;
        const ratio = dialog.offsetHeight / Math.max(1, container.clientHeight) * 100;
        const next = { ArrowUp: ratio - 5, ArrowDown: ratio + 5, Home: 15, End: 50 }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        resize(next);
    });
    return { use };
}
