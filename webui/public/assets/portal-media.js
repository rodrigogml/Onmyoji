// O ditado e os players do portal também podem ocupar abas que nunca abriram o chat.
const recorders = new Set();
const playing = new Set();
const lockName = 'onmyoji.chat.media';
let releaseMedia;
let pending;
let automatic;

export function stopAutomatic() {
    pending = undefined;
    automatic?.pause();
    automatic = undefined;
}

// As ações manuais compartilham a reserva. O rádio só tenta a reserva exclusiva
// na chegada da resposta e nunca espera na fila por uma gravação ou outro player.
function mediaChanged() {
    if (!recorders.size && !playing.size) {
        releaseMedia?.();
        releaseMedia = undefined;
    } else if (!releaseMedia && navigator.locks) {
        const finished = new Promise(resolve => { releaseMedia = resolve; });
        void navigator.locks.request(lockName, { mode: 'shared' }, () => finished).catch(() => {});
    }
}

export async function playWhenIdle(player, stillFocused) {
    const available = () => player?.hasSource && player.audio.isConnected && stillFocused()
        && !recorders.size && !automatic && !playing.size
        && ![...document.querySelectorAll('audio, video')].some(media => !media.paused && !media.ended);
    if (pending || !available()) return;
    const attempt = {};
    pending = attempt;
    async function begin() {
        if (pending !== attempt || !available()) return;
        automatic = player.audio;
        const finish = trackPlayback(automatic);
        try {
            await player.play();
            if (player.audio.paused) finish();
        } catch {
            finish();
        }
    }
    try {
        if (navigator.locks) {
            await navigator.locks.request(lockName, { ifAvailable: true }, lock => {
                if (lock) void begin();
            });
        } else void begin();
    } catch {
        // Sem a reserva do navegador, a reprodução continua disponível no player.
    } finally {
        if (pending === attempt) pending = undefined;
    }
}

document.addEventListener('chat:recording', ({ detail }) => {
    if (detail.active) {
        recorders.add(detail.form);
        stopAutomatic();
    } else recorders.delete(detail.form);
    mediaChanged();
});

function trackPlayback(target) {
    playing.add(target);
    mediaChanged();
    // O player pode sair do DOM antes do fim da reprodução.
    const listeners = new AbortController();
    const finish = () => {
        if (listeners.signal.aborted) return;
        listeners.abort();
        if (automatic === target) automatic = undefined;
        playing.delete(target);
        mediaChanged();
    };
    for (const event of ['pause', 'ended', 'error', 'emptied']) {
        target.addEventListener(event, finish, { signal: listeners.signal });
    }
    return finish;
}

document.addEventListener('play', ({ target }) => {
    if (!(target instanceof HTMLMediaElement) || target.paused || playing.has(target)) return;
    stopAutomatic();
    trackPlayback(target);
}, true);
