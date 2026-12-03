import { showPortalNotification } from './portal-notifications.js';
import { mountCodexLogin } from './codex-login.js';

const usageUrl = '/api/codex/usage';
const percent = new Intl.NumberFormat('pt-BR', { style: 'percent', maximumFractionDigits: 1 });
const localTime = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
const blockReasons = new Map([
    ['spend_control', 'O limite de gastos do Codex foi atingido.'],
    ['weekly_limit', 'A janela semanal do Codex está esgotada.'],
    ['window_limit', 'Uma janela de uso do Codex está esgotada.'],
    ['workspace_owner_credits_depleted', 'Os créditos do workspace se esgotaram.'],
    ['workspace_member_credits_depleted', 'Os créditos do membro do workspace se esgotaram.'],
    ['workspace_owner_usage_limit_reached', 'O limite de uso do workspace foi atingido.'],
    ['workspace_member_usage_limit_reached', 'O limite de uso do membro do workspace foi atingido.'],
    ['unknown', 'O Codex informou um bloqueio sem especificar o motivo.'],
]);
const resetSelections = new WeakMap();
let openCard;
let request;
let redeeming = false;
let closeLogin;

function refreshUsage() {
    if (!openCard?.isConnected) return;
    request?.abort();
    request = undefined;
    void readUsage(openCard);
}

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

function creditExpiry(credit) {
    if (credit.expiry_known && credit.expires_at === null) return 'Sem vencimento';
    if (credit.expiry_known && Number.isInteger(credit.expires_at)) {
        const expiry = new Date(credit.expires_at * 1000);
        if (Number.isFinite(expiry.getTime())) return `Vence em ${localTime.format(expiry)}`;
    }
    return 'Vencimento não informado';
}

function expiryOrder(credit) {
    if (!credit.expiry_known) return Number.MAX_SAFE_INTEGER;
    return Number.isInteger(credit.expires_at) ? credit.expires_at : Number.MAX_SAFE_INTEGER - 1;
}

function renderResetCredits(card, usage) {
    const count = card.querySelector('[data-codex-reset-count]');
    const total = usage.available_reset_credits;
    const detailed = Array.isArray(usage.reset_credits);
    count.hidden = detailed || !Number.isInteger(total) || total <= 0;
    count.textContent = count.hidden ? '' : `O Codex informou ${total} ${total === 1 ? 'cupom' : 'cupons'} sem detalhes individuais.`;

    const credits = detailed ? usage.reset_credits.filter((credit) => credit.status === 'available')
        .sort((left, right) => expiryOrder(left) - expiryOrder(right)) : [];
    const container = card.querySelector('[data-codex-reset-credits]');
    const list = container.querySelector('[data-codex-reset-list]');
    container.hidden = !credits.length;
    if (container.hidden) {
        list.replaceChildren();
        return;
    }
    const exhausted = usage.reset_window_exhausted === true;
    const reason = container.querySelector('[data-codex-reset-reason]');
    let blockReason = '';
    if (!exhausted) {
        blockReason = usage.reset_block_reason || 'O botão Usar fica disponível quando uma janela da franquia se esgota.';
    } else if (!credits[0].ref) {
        blockReason = 'O Codex não confirmou que o primeiro cupom pode ser usado.';
    }
    reason.hidden = !blockReason;
    reason.textContent = blockReason;
    const template = card.querySelector('[data-codex-reset-credit]');
    const dialog = card.querySelector('#codex-reset-confirmation');
    const rows = credits.map((credit, index) => {
        const row = template.content.cloneNode(true);
        const title = credit.title || 'Renovação extra';
        row.querySelector('[data-codex-reset-title]').textContent = title;
        row.querySelector('[data-codex-reset-expiry]').textContent = creditExpiry(credit);
        const use = row.querySelector('[data-codex-reset-use]');
        if (index !== 0) {
            use.remove();
            return row;
        }
        use.hidden = false;
        use.disabled = redeeming || !exhausted || !credit.ref;
        use.setAttribute('aria-label', `Usar cupom ${title}`);
        if (blockReason) use.setAttribute('aria-describedby', reason.id);
        use.addEventListener('click', () => {
            if (use.disabled || container.hidden) return;
            dialog.querySelector('[data-codex-reset-selection]').textContent = title;
            resetSelections.set(dialog, { reference: credit.ref, trigger: use });
            dialog.showModal();
        });
        return row;
    });
    list.replaceChildren(...rows);
}

function mountResetDialog(card) {
    const dialog = card.querySelector('#codex-reset-confirmation');
    if (!dialog) return;
    const form = dialog.querySelector('form');
    const submit = form.querySelector('button[value="redeem"]');
    const cancel = form.querySelector('button[value="cancel"]');
    const csrf = form.querySelector('[data-codex-reset-csrf]').value;
    const heading = card.querySelector('#codex-usage-title');
    dialog.addEventListener('cancel', (event) => {
        if (submit.disabled) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        resetSelections.get(dialog)?.trigger.focus({ preventScroll: true });
        resetSelections.delete(dialog);
    });
    form.addEventListener('submit', async (event) => {
        if (event.submitter !== submit) return;
        event.preventDefault();
        const selection = resetSelections.get(dialog);
        if (!selection || submit.disabled || redeeming) return;

        redeeming = true;
        submit.disabled = true;
        cancel.disabled = true;
        submit.setAttribute('aria-busy', 'true');
        submit.setAttribute('data-portal-busy', '');
        let outcome = { kind: 'error', text: 'Não foi possível confirmar o resgate. Consulte a franquia atualizada.' };
        try {
            const response = await fetch(usageUrl, {
                method: 'POST', cache: 'no-store', mode: 'same-origin', redirect: 'error',
                signal: AbortSignal.timeout(35000),
                headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
                body: JSON.stringify({ credit: selection.reference, confirm: true }),
            });
            const result = await response.json();
            if (response.ok && result.status === 'reset') {
                outcome = { kind: 'success', text: result.message || 'Cupom resgatado.' };
            } else if (result.error?.message) {
                outcome.text = result.error.message;
            } else if (response.status === 401) {
                outcome.text = 'Sessão expirada. Entre novamente no portal.';
            }
        } catch {
            // A leitura posterior da franquia pode esclarecer um resultado ainda desconhecido.
        } finally {
            redeeming = false;
            submit.disabled = false;
            cancel.disabled = false;
            submit.removeAttribute('aria-busy');
            submit.removeAttribute('data-portal-busy');
            resetSelections.delete(dialog);
            if (card.isConnected) {
                dialog.close();
                heading.focus({ preventScroll: true });
                showPortalNotification(outcome, { toFocus: heading });
            }
            refreshUsage();
        }
    });
}

function renderAccount(account, usage) {
    if (!account) return;
    const state = usage?.account_status || usage?.status;
    const details = account.parentElement;
    const action = details.querySelector('[data-codex-account-action]');
    const disconnect = details.querySelector('[data-codex-account-disconnect]');
    action.hidden = state !== 'connected' && state !== 'signed_out';
    action.disabled = action.hidden;
    disconnect.hidden = state !== 'connected';
    disconnect.disabled = disconnect.hidden;
    if (!action.hidden) {
        action.dataset.codexAccountAction = state === 'connected' ? 'replace' : 'start';
        action.textContent = state === 'connected' ? 'Alterar' : 'Fazer login';
        action.setAttribute('aria-label', state === 'connected' ? 'Alterar conta do Codex' : 'Fazer login no Codex');
    }
    const email = usage?.account_email;
    if (typeof email === 'string' && email.trim()) {
        account.textContent = email;
        return;
    }
    switch (state) {
        case 'signed_out': account.textContent = 'Não conectada'; break;
        case 'connected':
        case 'available':
        case 'unsupported': account.textContent = 'E-mail não informado'; break;
        default: account.textContent = 'Indisponível';
    }
}

function creditLabel(bucket) {
    if (bucket.unlimited_credits === true) return 'Créditos adicionais ilimitados.';
    if (typeof bucket.credit_balance === 'string') {
        return `Saldo de créditos adicionais ${bucket.credit_balance.replace('.', ',')}.`;
    }
    if (bucket.has_credits === true) return 'Créditos adicionais disponíveis. Saldo não informado.';
    return bucket.has_credits === false ? 'Sem créditos adicionais disponíveis.' : '';
}

function renderUsage(card, usage) {
    const limits = card.querySelector('[data-codex-usage-limits]');
    const bucketTemplate = card.querySelector('[data-codex-usage-bucket]');
    const windowTemplate = card.querySelector('[data-codex-usage-window]');
    const summary = card.querySelector('[data-codex-usage-summary]');
    const overallBlock = summary ? '' : blockReasons.get(usage.ordinary_usage_block_reason) || '';
    const buckets = usage.buckets.filter((bucket) => bucket.windows.length
        || (!summary && (creditLabel(bucket) || blockReasons.has(bucket.block_reason))));
    limits.replaceChildren();
    for (const bucket of buckets) {
        const group = bucketTemplate.content.cloneNode(true);
        const title = group.querySelector('[data-codex-usage-name]');
        title.textContent = [bucket.name, bucket.plan].filter(Boolean).join(' · ');
        title.hidden = !title.textContent || (buckets.length === 1 && title.textContent === 'Codex');
        group.querySelector('[data-codex-usage-windows]').append(...bucket.windows.map((window) => renderWindow(windowTemplate, window)));
        if (!summary) {
            const block = group.querySelector('[data-codex-bucket-block]');
            const bucketBlock = blockReasons.get(bucket.block_reason) || '';
            block.textContent = bucketBlock;
            block.hidden = !bucketBlock || bucketBlock === overallBlock;
            const credits = group.querySelector('[data-codex-bucket-credits]');
            credits.textContent = creditLabel(bucket);
            credits.hidden = !credits.textContent;
        }
        limits.append(group);
    }
    limits.hidden = !buckets.length;
    if (summary) {
        const credits = usage.available_reset_credits;
        summary.querySelector('[data-codex-usage-credits]').textContent = Number.isInteger(credits) ? String(credits) : 'Não informado';
        summary.hidden = false;
    } else {
        renderResetCredits(card, usage);
    }
    if (usage.ordinary_usage_allowed === false) return overallBlock || 'Uso regular indisponível.';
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
    const summary = card.querySelector('[data-codex-usage-summary]');
    const resetCount = card.querySelector('[data-codex-reset-count]');
    const account = card.closest('[data-portal-view="codex"]')?.querySelector('[data-codex-account-email]');
    const resource = account ? usageUrl + '?details=1' : usageUrl;
    const restoreFocus = explicit && retry === document.activeElement;
    let accountSnapshot;
    let result = 'unavailable';
    let message = 'Limites do Codex indisponíveis.';
    status.textContent = 'Consultando limites do Codex…';
    status.hidden = false;
    retry.disabled = true;
    const resetCredits = card.querySelector('[data-codex-reset-credits]');
    if (resetCredits) resetCredits.hidden = true;
    if (resetCount) resetCount.hidden = true;
    if (account) {
        account.textContent = 'Consultando…';
        account.parentElement.querySelector('[data-codex-account-action]').disabled = true;
        account.parentElement.querySelector('[data-codex-account-disconnect]').disabled = true;
    }
    body.setAttribute('aria-busy', 'true');
    try {
        while (!signal.aborted) {
            const response = await fetch(resource, {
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
            accountSnapshot = usage;
            if (result === 'available') message = renderUsage(card, usage);
            else if (result === 'signed_out') message = 'Conecte a conta ChatGPT no Codex para consultar a franquia.';
            else if (result === 'unsupported') message = 'A conta ou a versão do Codex não oferece esta consulta.';
            break;
        }
    } catch {
        result = 'unavailable';
    } finally {
        clearTimeout(timeout);
        const current = request === controller;
        if (current) request = undefined;
        if (current && card.isConnected) {
            body.removeAttribute('aria-busy');
            status.textContent = message;
            status.hidden = !message;
            retry.disabled = false;
            retry.hidden = ['available', 'unsupported', 'signed_out'].includes(result);
            if (result !== 'available') {
                card.querySelector('[data-codex-usage-limits]').hidden = true;
                if (summary) summary.hidden = true;
            }
            renderAccount(account, accountSnapshot);
            if (restoreFocus && document.activeElement === document.body) {
                (retry.hidden ? card.querySelector('#codex-usage-title') : retry).focus({ preventScroll: true });
            }
        }
    }
}

function openUsageCard() {
    const card = document.getElementById('codex-usage');
    if (card === openCard) return;
    request?.abort();
    request = undefined;
    closeLogin?.();
    closeLogin = undefined;
    openCard = card;
    if (card) {
        const view = card.closest('[data-portal-view="codex"]');
        if (view) closeLogin = mountCodexLogin(view, refreshUsage);
        mountResetDialog(card);
        card.querySelector('[data-codex-usage-retry]').addEventListener('click', () => { void readUsage(card, true); });
        void readUsage(card);
    }
}

document.addEventListener('portal:section', openUsageCard);
openUsageCard();
