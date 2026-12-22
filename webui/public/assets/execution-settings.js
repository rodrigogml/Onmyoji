import { showPortalNotification } from './portal-notifications.js';

let current;
let lifetime;

function mount(form, signal) {
    const fields = form.querySelector('.execution-panels');
    const duration = form.querySelector('.execution-duration');
    const warning = form.querySelector('[data-execution-warning]');
    const support = form.querySelector('[data-post-turn-unavailable]');
    const status = form.querySelector('[data-execution-status]');
    const reload = form.querySelector('[data-execution-reload]');
    const save = form.querySelector('[type=submit]');
    const inputs = form.elements;
    const numeric = ['max_parallel_conversations', 'max_pending_items', 'max_global_pending_items', 'interrupt_grace_seconds'];
    let snapshot;
    let pending = false;

    function seconds() {
        return inputs.hours.valueAsNumber * 3600 + inputs.minutes.valueAsNumber * 60 + inputs.seconds.valueAsNumber;
    }

    function showDuration(value) {
        inputs.hours.value = Math.floor(value / 3600);
        inputs.minutes.value = Math.floor(value / 60) % 60;
        inputs.seconds.value = value % 60;
    }

    function sync() {
        duration.disabled = inputs.turn_timeout_enabled.value === 'false';
        warning.hidden = !duration.disabled || inputs.max_parallel_conversations.valueAsNumber !== 1;
        const amount = seconds();
        inputs.seconds.setCustomValidity(!duration.disabled && (amount <= 0 || amount > 2147483647)
            ? 'Informe uma duração entre 1 e 2.147.483.647 segundos.' : '');
    }

    function settings() {
        const values = Object.fromEntries(numeric.map(key => [key, inputs[key].valueAsNumber]));
        values.turn_timeout_enabled = !duration.disabled;
        values.turn_timeout_seconds = seconds();
        values.post_turn_results = inputs.post_turn_results.checked;
        return values;
    }

    async function load(changes) {
        if (pending) return;
        pending = true;
        fields.disabled = save.disabled = reload.hidden = true;
        status.textContent = changes ? 'Salvando configurações…' : 'Consultando configurações…';
        const options = { cache: 'no-store', redirect: 'error', mode: 'same-origin', headers: { Accept: 'application/json' },
            signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]) };
        if (changes) {
            options.method = 'POST';
            options.headers['X-CSRF-Token'] = form.dataset.csrf;
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify({ settings: changes, revision: snapshot.revision });
        }
        try {
            const response = await fetch('/api/conversations/execution-settings', options);
            const data = await response.json();
            if (signal.aborted) return;
            if (!response.ok || !data?.settings || !data.revision) {
                status.textContent = response.status === 409
                    ? 'A configuração mudou em outra sessão. Recarregue os valores antes de salvar.'
                    : data?.error?.message || 'Não foi possível consultar as configurações. Verifique o Gateway.';
                reload.hidden = false;
                if (response.status === 400 && snapshot) fields.disabled = save.disabled = false;
                return;
            }
            snapshot = data;
            for (const key of numeric) inputs[key].value = data.settings[key];
            inputs.turn_timeout_enabled.value = String(data.settings.turn_timeout_enabled);
            inputs.post_turn_results.checked = data.settings.post_turn_results;
            support.hidden = data.post_turn_available;
            showDuration(data.settings.turn_timeout_seconds);
            fields.disabled = save.disabled = false;
            sync();
            status.textContent = 'As alterações entram em vigor ao salvar.';
            if (changes) showPortalNotification({ kind: 'success', text: 'Configurações de execução salvas.' });
        } catch {
            if (signal.aborted) return;
            status.textContent = changes ? 'Não foi possível confirmar a gravação. Recarregue para conferir os valores.'
                : 'Não foi possível consultar o Gateway. Verifique a conexão e tente novamente.';
            reload.hidden = false;
        } finally {
            pending = false;
        }
    }

    form.addEventListener('input', () => {
        if (inputs.turn_timeout_enabled.value === 'false' && !duration.disabled
            && (!Number.isInteger(seconds()) || seconds() < 1 || seconds() > 2147483647
                || [...duration.elements].some(input => !input.validity.valid))) {
            showDuration(snapshot.settings.turn_timeout_seconds);
        }
        sync();
    });
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (!save.disabled && form.reportValidity()) void load(settings());
    });
    reload.addEventListener('click', () => void load());
    void load();
}

function openExecutionSettings() {
    const form = document.querySelector('[data-execution-settings]');
    if (form === current) return;
    lifetime?.abort();
    current = form;
    if (form) {
        lifetime = new AbortController();
        mount(form, lifetime.signal);
    }
}

document.addEventListener('portal:section', openExecutionSettings);
openExecutionSettings();
