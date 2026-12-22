/** Usa o intervalo observado pelo Gateway para não depender do relógio de parede do aparelho. */
export function executionClock(record, previous, now = performance.now()) {
    const start = record.execution_started_at;
    const observed = record.execution_observed_at;
    if (!Number.isFinite(start) || !Number.isFinite(observed)) return null;
    const since = now - Math.max(0, observed - start) * 1000;
    // Uma consulta mais lenta do histórico ou do catálogo não deve fazer o tempo regredir.
    return previous?.start === start && previous.since <= since ? previous : { start, since };
}

export function formatExecutionTime(elapsedMs) {
    const seconds = Math.max(0, Math.floor(elapsedMs / 1000));
    const minutes = Math.floor(seconds / 60);
    const hours = Math.floor(minutes / 60);
    return (hours ? hours + 'h ' : '') + (minutes ? minutes % 60 + 'm ' : '') + seconds % 60 + 's';
}

/** Um só temporizador atualiza os indicadores da conversa aberta e da lista, sem consultar a API. */
export function bindExecutionTimers(chat) {
    let timer;

    function update(element, now) {
        const text = ' ' + formatExecutionTime(now - Number(element.dataset.chatElapsed));
        if (element.textContent !== text) element.textContent = text;
    }

    function refresh() {
        const elements = !document.hidden && chat.isConnected && chat.getClientRects().length
            ? chat.querySelectorAll('[data-chat-elapsed]') : [];
        if (!elements.length) {
            clearInterval(timer);
            timer = undefined;
            return;
        }
        const now = performance.now();
        for (const element of elements) update(element, now);
        timer ??= setInterval(refresh, 1000);
    }

    document.addEventListener('visibilitychange', refresh);
    document.addEventListener('portal:section', refresh);
    return function showElapsed(badge, clock) {
        let element = badge.querySelector('[data-chat-elapsed]');
        if (!clock) {
            element?.remove();
            return;
        }
        if (!element) {
            element = document.createElement('span');
            // O leitor de tela anuncia a mudança de estado sem repetir cada segundo.
            element.setAttribute('aria-hidden', 'true');
            badge.append(element);
        }
        element.dataset.chatElapsed = String(clock.since);
        update(element, performance.now());
        timer ??= setInterval(refresh, 1000);
    };
}
