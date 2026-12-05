// O teclado pode reduzir apenas o viewport visual, sem alterar vh/dvh.
const shell = document.querySelector('[data-settings-shell]');
const viewport = window.visualViewport;
let frame;

function update() {
    frame = null;
    if (!shell || (viewport && Math.abs(viewport.scale - 1) > 0.01)) return;
    // Não adapte o layout ao pinch-zoom: preserve a ampliação do usuário.
    shell.style.setProperty('--chat-viewport-height', `${viewport?.height ?? window.innerHeight}px`);
    shell.style.setProperty('--chat-viewport-top', `${viewport?.offsetTop ?? 0}px`);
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
