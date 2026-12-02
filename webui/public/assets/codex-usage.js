import { showPortalNotification } from './portal-notifications.js';

const percent = new Intl.NumberFormat('pt-BR', { style: 'percent', maximumFractionDigits: 1 });
const localTime = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
const feedback = { key: 'codex-usage' };
let openCard;
let request;

function durationLabel(window) {
    const minutes = window.duration_minutes;
    if (!Number.isInteger(minutes) || minutes <= 0) return window.kind === 'secondary' ? 'Limite secundário' : 'Limite principal';
    if (minutes % 1440 === 0) {
        const days = minutes / 1440;
        return `Janela de ${days} ${days === 1 ? 'dia' : 'dias'}`;
    }
    if (minutes % 60 === 0) return `Janela de ${minutes / 60} h`;
    return `Janela de ${minutes} min`;
}

function renderWindow(template, window) {
    const row = template.content.cloneNode(true);
    const label = durationLabel(window);
    row.querySelector('[data-codex-usage-duration]').textContent = label;
    const stat = row.querySelector('[data-codex-usage-stat]');
    const used = window.used_percent;
    stat.textContent = Number.isFinite(used) ? `${percent.format(used / 100)} usado` : 'Uso não informado';
    if (Number.isFinite(used)) {
        const meter = row.querySelector('meter');
        meter.value = used;
        meter.setAttribute('aria-label', label);
        meter.toggleAttribute('data-limit-reached', used >= 100);
        meter.hidden = false;
    }
    if (Number.isInteger(window.resets_at)) {
        const date = new Date(window.resets_at * 1000);
        if (Number.isFinite(date.getTime())) {
            const time = row.querySelector('[data-codex-usage-reset]');
            time.dateTime = date.toISOString();
            time.textContent = localTime.format(date);
            row.querySelector('[data-codex-usage-renewal]').hidden = false;
        }
    }
    return row;
}

function renderUsage(card, usage) {
    const limits = card.querySelector('[data-codex-usage-limits]');
    const bucketTemplate = card.querySelector('[data-codex-usage-bucket]');
    const windowTemplate = card.querySelector('[data-codex-usage-window]');
    const buckets = usage.buckets.filter((bucket) => bucket.windows.length);
    for (const bucket of buckets) {
        const group = bucketTemplate.content.cloneNode(true);
        const title = group.querySelector('[data-codex-usage-name]');
        title.textContent = [bucket.name, bucket.plan].filter(Boolean).join(' · ');
        title.hidden = !title.textContent || (buckets.length === 1 && title.textContent === 'Codex');
        group.querySelector('[data-codex-usage-windows]').append(...bucket.windows.map((window) => renderWindow(windowTemplate, window)));
        limits.append(group);
    }
    limits.hidden = !buckets.length;
    const credits = usage.available_reset_credits;
    card.querySelector('[data-codex-usage-credits]').textContent = Number.isInteger(credits) ? String(credits) : 'Não informado';
    card.querySelector('[data-codex-usage-summary]').hidden = false;
    if (usage.ordinary_usage_allowed === false) return 'Uso regular indisponível.';
    return buckets.length ? '' : 'O Codex não informou janelas de uso.';
}

async function readUsage(card, explicit = false) {
    if (request || !card.isConnected) return;
    const controller = new AbortController();
    const { signal } = controller;
    request = controller;
    const timeout = setTimeout(() => controller.abort(), 28000);
    const body = card.querySelector('[data-codex-usage-body]');
    const status = card.querySelector('[data-codex-usage-status]');
    const retry = card.querySelector('[data-codex-usage-retry]');
    const restoreFocus = explicit && retry === document.activeElement;
    let result = 'unavailable';
    let message = 'Limites do Codex indisponíveis.';
    status.textContent = 'Consultando limites do Codex…';
    status.hidden = false;
    retry.disabled = true;
    body.setAttribute('aria-busy', 'true');
    if (explicit) showPortalNotification(null, feedback);
    try {
        while (!signal.aborted) {
            const response = await fetch('/api/codex/usage', {
                signal, cache: 'no-store', mode: 'same-origin', redirect: 'error', headers: { Accept: 'application/json' },
            });
            if (response.status === 401) {
                message = 'Sessão expirada. Entre novamente no portal.';
                break;
            }
            if (!response.ok) break;
            const usage = await response.json();
            if (signal.aborted || !card.isConnected) break;
            result = usage.status;
            if (result === 'loading') {
                await new Promise((resolve) => setTimeout(resolve, 1200));
                continue;
            }
            if (result === 'available') message = renderUsage(card, usage);
            else if (result === 'signed_out') message = 'Conecte a conta ChatGPT no Codex para consultar a franquia.';
            else if (result === 'unsupported') message = 'A conta ou a versão do Codex não oferece esta consulta.';
            break;
        }
    } catch {
        result = 'unavailable';
    } finally {
        clearTimeout(timeout);
        if (request === controller) request = undefined;
        if (card.isConnected) {
            body.removeAttribute('aria-busy');
            status.textContent = message;
            status.hidden = !message;
            retry.disabled = false;
            retry.hidden = ['available', 'unsupported', 'signed_out'].includes(result);
            if (restoreFocus && document.activeElement === document.body) {
                (retry.hidden ? card.querySelector('#codex-usage-title') : retry).focus({ preventScroll: true });
            }
            if (explicit && !retry.hidden) {
                showPortalNotification({ kind: 'error', text: message }, { ...feedback, toFocus: retry });
            }
        }
    }
}

function openUsageCard() {
    const card = document.querySelector('[data-codex-usage]');
    if (card === openCard) return;
    request?.abort();
    request = undefined;
    openCard = card;
    if (card) {
        card.querySelector('[data-codex-usage-retry]').addEventListener('click', () => { void readUsage(card, true); });
        void readUsage(card);
    }
}

document.addEventListener('portal:section', openUsageCard);
openUsageCard();
