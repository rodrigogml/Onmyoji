// O teclado pode reduzir apenas o viewport visual, sem alterar vh/dvh.
const shell = document.querySelector('[data-settings-shell]');
const viewport = window.visualViewport;
const following = new WeakMap();
let frame;

function update() {
    frame = null;
    if (!shell || (viewport && Math.abs(viewport.scale - 1) > 0.01)) return;
    const timeline = shell.classList.contains('chat-shell')
        ? shell.querySelector('[data-chat-timeline]') : null;
    // Meça antes de reduzir a altura: depois disso, a mesma posição já
    // parece estar afastada do fim. Guarde o estado se a área chegar a zero.
    const visible = timeline?.getClientRects().length;
    const scrollTop = timeline?.scrollTop;
    const atEnd = visible && (timeline.clientHeight
        ? timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop <= 2
        : following.get(timeline));
    // Não adapte o layout ao pinch-zoom: preserve a ampliação do usuário.
    shell.style.setProperty('--chat-viewport-height', `${viewport?.height ?? window.innerHeight}px`);
    shell.style.setProperty('--chat-viewport-top', `${viewport?.offsetTop ?? 0}px`);
    if (visible) {
        following.set(timeline, Boolean(atEnd));
        timeline.scrollTop = atEnd ? timeline.scrollHeight : scrollTop;
    }
}

function schedule() {
    if (frame == null) frame = requestAnimationFrame(update);
}

viewport?.addEventListener('resize', schedule);
viewport?.addEventListener('scroll', schedule);
window.addEventListener('resize', schedule);
window.addEventListener('pageshow', schedule);
document.addEventListener('focusin', schedule);
update();
