export function bindBrowserViewGestures(surface, image, { tap, canScroll, scroll }) {
    const pointers = new Map();
    let start;
    let moved;
    let pairStart;
    let gesture;
    let pinchTimer;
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
        const spanX = first.clientX - second.clientX;
        const spanY = first.clientY - second.clientY;
        return {
            x: (first.clientX + second.clientX) / 2,
            y: (first.clientY + second.clientY) / 2,
            spanX, spanY, distance: Math.hypot(spanX, spanY),
        };
    }

    function movePair(before, after) {
        if (!gesture) {
            const travel = Math.hypot(after.x - pairStart.x, after.y - pairStart.y);
            const spread = Math.hypot(after.spanX - pairStart.spanX, after.spanY - pairStart.spanY) / 2;
            if (travel >= 6 && travel > 1.4 * spread) gesture = 'scroll';
            else if (spread >= 6 && spread > 1.4 * travel) gesture = 'zoom';
            else {
                // Aguarda o outro pointermove antes de tratar um dedo parado como pinça.
                if (pinchTimer === undefined && Math.abs(after.distance - pairStart.distance) >= 12) {
                    pinchTimer = setTimeout(() => {
                        pinchTimer = undefined;
                        if (pointers.size !== 2 || gesture) return;
                        const latest = pinch();
                        if (Math.abs(latest.distance - pairStart.distance) < 12) return;
                        gesture = 'zoom';
                        movePair(pairStart, latest);
                    }, 50);
                }
                return;
            }
            before = pairStart;
        }
        if (gesture === 'scroll') {
            scroll(before.x - after.x, before.y - after.y, pairStart.x, pairStart.y);
            return;
        }
        const bounds = surface.getBoundingClientRect();
        const centerX = (bounds.left + bounds.right) / 2;
        const centerY = (bounds.top + bounds.bottom) / 2;
        const next = Math.max(1, Math.min(5, scale * after.distance / Math.max(1, before.distance)));
        const ratio = next / scale;
        x = after.x - centerX - (before.x - centerX - x) * ratio;
        y = after.y - centerY - (before.y - centerY - y) * ratio;
        scale = next;
        render();
    }

    surface.addEventListener('pointerdown', (event) => {
        if (event.pointerType !== 'touch' || image.hidden || pointers.size >= 2) return;
        if (pointers.size === 0) {
            if (event.target !== image) return;
            start = event;
            moved = false;
            gesture = undefined;
        } else {
            moved = true;
        }
        event.preventDefault();
        surface.setPointerCapture(event.pointerId);
        pointers.set(event.pointerId, event);
        if (pointers.size === 2) {
            pairStart = pinch();
            gesture = canScroll() ? undefined : 'zoom';
        }
    });

    surface.addEventListener('pointermove', (event) => {
        const previous = pointers.get(event.pointerId);
        if (!previous) return;
        const before = pointers.size === 2 ? pinch() : null;
        pointers.set(event.pointerId, event);
        if (before) {
            movePair(before, pinch());
        } else if (moved || Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) > 6) {
            const origin = moved ? previous : start;
            moved = true;
            if (scale > 1 && gesture !== 'scroll') {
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
            clearTimeout(pinchTimer);
            pinchTimer = undefined;
            scale = 1;
            x = y = 0;
            render();
        },
    };
}
