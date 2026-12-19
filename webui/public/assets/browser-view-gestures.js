export function bindBrowserViewGestures(surface, image, tap) {
    const pointers = new Map();
    let start;
    let moved;
    let scale = 1;
    let x = 0;
    let y = 0;

    function render() {
        const maxX = Math.max(0, (image.offsetWidth * scale - surface.clientWidth) / 2);
        const maxY = Math.max(0, (image.offsetHeight * scale - surface.clientHeight) / 2);
        x = Math.max(-maxX, Math.min(maxX, x));
        y = Math.max(-maxY, Math.min(maxY, y));
        image.style.transform = scale === 1 ? '' : `translate(${x}px, ${y}px) scale(${scale})`;
    }

    function pinch() {
        const [first, second] = pointers.values();
        const bounds = surface.getBoundingClientRect();
        return {
            x: (first.clientX + second.clientX - bounds.left - bounds.right) / 2,
            y: (first.clientY + second.clientY - bounds.top - bounds.bottom) / 2,
            distance: Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY),
        };
    }

    surface.addEventListener('pointerdown', (event) => {
        if (event.pointerType !== 'touch' || image.hidden || pointers.size >= 2) return;
        if (pointers.size === 0) {
            if (event.target !== image) return;
            start = event;
            moved = false;
        } else {
            moved = true;
        }
        event.preventDefault();
        surface.setPointerCapture(event.pointerId);
        pointers.set(event.pointerId, event);
    });

    surface.addEventListener('pointermove', (event) => {
        const previous = pointers.get(event.pointerId);
        if (!previous) return;
        const before = pointers.size === 2 ? pinch() : null;
        pointers.set(event.pointerId, event);
        if (before) {
            const after = pinch();
            const next = Math.max(1, Math.min(5, scale * after.distance / Math.max(1, before.distance)));
            const ratio = next / scale;
            x = after.x - (before.x - x) * ratio;
            y = after.y - (before.y - y) * ratio;
            scale = next;
            render();
        } else if (moved || Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) > 6) {
            const origin = moved ? previous : start;
            moved = true;
            if (scale > 1) {
                x += event.clientX - origin.clientX;
                y += event.clientY - origin.clientY;
                render();
            }
        }
    });

    surface.addEventListener('pointerup', (event) => {
        if (!pointers.delete(event.pointerId) || pointers.size || moved) return;
        if (Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) <= 6) tap(event);
    });
    for (const name of ['pointercancel', 'lostpointercapture']) {
        surface.addEventListener(name, (event) => {
            if (pointers.delete(event.pointerId)) moved = true;
        });
    }

    const size = new ResizeObserver(render);
    size.observe(surface);
    size.observe(image);
    return {
        reset() {
            pointers.clear();
            scale = 1;
            x = y = 0;
            render();
        },
    };
}
