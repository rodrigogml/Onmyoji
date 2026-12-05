const desktop = matchMedia('(width > 820px)');
const originKey = `${location.protocol.slice(0, -1)}-${location.port || (location.protocol === 'https:' ? '443' : '80')}`;

export function bindPanelResize({ panel, container, property, name, label, reserve, details }) {
    const cookie = `onmyoji-${name}-width-${originKey}`;
    const handle = document.createElement('div');
    handle.className = 'panel-resize-handle';
    handle.setAttribute('role', 'separator');
    handle.setAttribute('aria-orientation', 'vertical');
    handle.setAttribute('aria-label', label);
    handle.setAttribute('aria-controls', panel.id);
    handle.tabIndex = 0;
    handle.hidden = true;
    panel.append(handle);

    let preference;
    let min = 0;
    let max = 0;
    let width = 0;
    let drag;
    let frame;

    try {
        const value = document.cookie.split('; ').find((item) => item.startsWith(`${cookie}=`))?.slice(cookie.length + 1);
        if (/^[1-9]\d*$/.test(value ?? '')) preference = Number(value);
    } catch { /* O ajuste ainda funciona nesta página. */ }

    function setWidth(value) {
        width = Math.min(max, Math.max(min, Math.round(value)));
        container.style.setProperty(property, `${width}px`);
        handle.setAttribute('aria-valuenow', String(width));
        handle.setAttribute('aria-valuetext', `${width} pixels`);
    }

    function saveWidth() {
        preference = width;
        try {
            document.cookie = `${cookie}=${width}; Path=/; Max-Age=31536000; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`;
        } catch { /* A largura atual permanece aplicada. */ }
    }

    function refresh() {
        frame = undefined;
        if (!desktop.matches || !panel.getClientRects().length) {
            handle.hidden = true;
            container.style.removeProperty(property);
            return;
        }

        container.style.removeProperty(property);
        min = Math.ceil(panel.getBoundingClientRect().width);
        const detailWidth = details && getComputedStyle(details).position !== 'absolute' ? details.getBoundingClientRect().width : 0;
        max = Math.max(min, Math.min(2 * min, Math.floor(container.clientWidth - detailWidth - reserve)));
        handle.hidden = max <= min;
        handle.setAttribute('aria-valuemin', String(min));
        handle.setAttribute('aria-valuemax', String(max));
        setWidth(drag ? width : preference ?? min);
    }

    function schedule() {
        frame ??= requestAnimationFrame(refresh);
    }

    handle.addEventListener('pointerdown', (event) => {
        if (!event.isPrimary || event.button !== 0 || handle.hidden) return;
        drag = { id: event.pointerId, start: event.clientX, width };
        handle.setPointerCapture(event.pointerId);
        handle.setAttribute('data-panel-resizing', '');
        handle.focus({ preventScroll: true });
        event.preventDefault();
    });
    handle.addEventListener('pointermove', (event) => {
        if (drag?.id === event.pointerId && !handle.hidden) setWidth(drag.width + event.clientX - drag.start);
    });
    function finishDrag(event) {
        if (drag?.id !== event.pointerId) return;
        drag = undefined;
        handle.removeAttribute('data-panel-resizing');
        if (event.type === 'pointerup' && !handle.hidden) saveWidth();
        else schedule();
    }
    handle.addEventListener('pointerup', finishDrag);
    handle.addEventListener('pointercancel', finishDrag);
    handle.addEventListener('lostpointercapture', finishDrag);
    handle.addEventListener('keydown', (event) => {
        if (handle.hidden || event.altKey || event.ctrlKey || event.metaKey) return;
        const next = { ArrowLeft: width - 16, ArrowRight: width + 16, Home: min, End: max }[event.key];
        if (typeof next !== 'number') return;
        event.preventDefault();
        setWidth(next);
        saveWidth();
    });

    const observer = new ResizeObserver(schedule);
    observer.observe(container);
    observer.observe(panel);
    if (details) observer.observe(details);
    desktop.addEventListener('change', schedule);
    refresh();

    return () => {
        observer.disconnect();
        desktop.removeEventListener('change', schedule);
        cancelAnimationFrame(frame);
        handle.remove();
        container.style.removeProperty(property);
    };
}

const drawer = document.querySelector('[data-settings-drawer]');
if (drawer) bindPanelResize({ panel: drawer, container: drawer.parentElement, property: '--sidebar-preferred-width',
    name: 'menu', label: 'Largura do menu', reserve: 480 });

let chat;
let stopResizingChat;
function connectChat() {
    const current = document.querySelector('[data-chat]');
    if (current === chat) return;
    stopResizingChat?.();
    stopResizingChat = undefined;
    chat = current;
    const panel = chat?.querySelector('[data-chat-region="threads"]');
    if (!panel) return;
    panel.id ||= 'chat-catalogue';
    stopResizingChat = bindPanelResize({ panel, container: chat, property: '--chat-preferred-thread-width',
        name: 'conversations', label: 'Largura da lista de conversas', reserve: 360, details: chat.querySelector('[data-chat-region="files"]') });
}

document.addEventListener('portal:section', connectChat);
connectChat();
