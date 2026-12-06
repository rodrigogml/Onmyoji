import { queryCodexUsage, usagePercent, usageStatusMessage } from './codex-usage-query.js';

const pollInterval = 20000;
const requestTimeout = 28000;
const shortMinutes = 5 * 60;
const weekMinutes = 7 * 24 * 60;
const resetDay = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: '2-digit' });
const resetTime = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

function windowSummary(window) {
    const { used_percent: used, resets_at: reset } = window;
    const usage = Number.isFinite(used) ? usagePercent.format(used / 100) : 'Uso não informado';
    if (!Number.isInteger(reset)) return usage;
    const date = new Date(reset * 1000);
    if (!Number.isFinite(date.getTime())) return usage;
    return `${usage} - ${resetDay.format(date)} ${resetTime.format(date)}`;
}

function codexWindows(usage) {
    const buckets = usage.buckets ?? [];
    const bucket = buckets.find(({ name }) => name === 'Codex') ?? (buckets.length === 1 ? buckets[0] : undefined);
    return [...(bucket?.windows ?? [])]
        .sort((a, b) => (a.duration_minutes ?? Infinity) - (b.duration_minutes ?? Infinity))
        .slice(0, 2);
}

export function mountTopbarCodexUsage({ isCardLoading, durationLabel }) {
    const button = document.querySelector('[data-topbar-codex-usage]');
    const popover = document.getElementById('topbar-codex-usage');
    if (!button || !popover) return null;

    const summary = popover.querySelector('[data-topbar-usage-summary]');
    const details = popover.querySelector('[data-topbar-usage-windows]');
    const rings = Object.fromEntries(['left', 'right', 'full'].map((part) => [part, {
        track: button.querySelector(`[data-topbar-usage-track="${part}"]`),
        fill: button.querySelector(`[data-topbar-usage-fill="${part}"]`),
    }]));
    let timer;
    let request;

    function render(usage) {
        const windows = usage.status === 'available' ? codexWindows(usage) : [];
        const [left, right] = windows;
        const split = windows.length === 2;
        for (const [part, window, shown] of [
            ['left', left, split], ['right', right, split], ['full', left, !split],
        ]) {
            const { track, fill } = rings[part];
            const used = window?.used_percent;
            track.toggleAttribute('hidden', !shown);
            fill.toggleAttribute('hidden', !shown || !Number.isFinite(used) || used <= 0);
            if (shown && Number.isFinite(used)) {
                fill.setAttribute('stroke-dasharray', `${Math.max(0, Math.min(100, used))} 100`);
            }
        }

        const label = ['Uso do Codex'];
        const rows = windows.map((window) => {
            const name = window.duration_minutes === shortMinutes ? '5 h'
                : window.duration_minutes === weekMinutes ? 'Semanal' : durationLabel(window);
            const text = windowSummary(window);
            label.push(`${name} ${text}`);
            const row = document.createElement('div');
            const term = document.createElement('dt');
            const value = document.createElement('dd');
            term.textContent = name;
            value.textContent = text;
            row.append(term, value);
            return row;
        });
        summary.textContent = usage.status === 'available'
            ? 'O Codex não informou janelas de uso.' : usageStatusMessage(usage.status);
        summary.hidden = Boolean(rows.length);
        details.replaceChildren(...rows);
        details.hidden = !rows.length;
        if (!rows.length) label.push(summary.textContent);
        const description = label.join(' · ');
        button.setAttribute('aria-label', description);
        button.title = description;
    }

    function schedule(delay) {
        clearTimeout(timer);
        if (!document.hidden) timer = setTimeout(refresh, delay);
    }

    function suspend() {
        clearTimeout(timer);
        request?.abort();
        request = undefined;
    }

    function update(usage) {
        suspend();
        render(usage);
        schedule(pollInterval);
    }

    async function refresh() {
        if (document.hidden || request || isCardLoading()) return;
        clearTimeout(timer);
        const controller = new AbortController();
        request = controller;
        const timeout = setTimeout(() => controller.abort(), requestTimeout);
        let usage = { status: 'unavailable' };
        try {
            usage = await queryCodexUsage(controller.signal);
        } catch {
            // O botão informa a indisponibilidade dentro da própria topbar.
        } finally {
            clearTimeout(timeout);
            if (request === controller) update(usage);
        }
    }

    document.addEventListener('visibilitychange', () => {
        if (document.hidden) suspend();
        else void refresh();
    });
    window.addEventListener('online', refresh);
    window.addEventListener('pagehide', suspend);
    window.addEventListener('pageshow', (event) => {
        if (event.persisted) void refresh();
    });
    popover.addEventListener('toggle', (event) => {
        if (event.newState === 'open') void refresh();
    });
    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || !popover.matches(':popover-open')) return;
        event.preventDefault();
        popover.hidePopover();
        button.focus({ preventScroll: true });
    }, true);
    schedule(0);
    return { refresh, suspend, update };
}
