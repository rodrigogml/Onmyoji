(() => {
    const editors = new WeakMap();
    const inherit = ['', 'Padrão da instância'];
    const webChannels = new Set(['web_new', 'web_existing']);
    const effortLabels = { none: 'Nenhum', minimal: 'Mínimo', low: 'Baixo', medium: 'Médio', high: 'Alto', xhigh: 'Muito alto' };

    function options(select, choices, selected, preserve = false) {
        select.replaceChildren(...choices.map(([id, label]) => new Option(label, id)));
        if (selected && preserve && !choices.some(([id]) => id === selected)) {
            select.add(new Option(`${selected} (opção salva)`, selected));
        }
        select.value = [...select.options].some((option) => option.value === selected) ? selected : choices[0][0];
    }

    function execution(form, editor, preserve = false) {
        const fields = form.elements;
        const model = editor.models.find((item) => item.id === (fields.model.value || editor.defaults.model));
        const efforts = (model?.reasoning_efforts ?? []).map((id) => [id, effortLabels[id] ?? id]);
        const speeds = (model?.service_tiers ?? []).filter((item) => item.id !== 'default').map((item) => [item.id, item.label]);
        options(fields.reasoning_effort, [inherit, ...efforts], fields.reasoning_effort.value, preserve);
        options(fields.service_tier, [inherit, ['default', 'Padrão do Codex'], ...speeds], fields.service_tier.value, preserve);
    }

    function channel(form, editor) {
        const kind = form.elements.channel_type.value;
        const active = form.elements.enabled.value === '1';
        for (const fields of form.querySelectorAll('[data-email-monitor-channel]')) {
            const visible = fields.dataset.emailMonitorChannel === kind;
            fields.hidden = fields.disabled = !visible;
            for (const input of fields.querySelectorAll('input, select')) input.required = visible && active;
        }
        form.elements.instructions.required = active;
        const note = form.querySelector('[data-email-monitor-recipient]');
        note.hidden = !webChannels.has(kind);
        note.textContent = editor.web_recipient ? `Destinatário no painel · ${editor.web_recipient}` : 'Destinatário Web indisponível.';
    }

    function filterNote(form) {
        form.querySelector('[data-email-monitor-filter-note]').textContent = form.elements.filter_default.value === 'allow'
            ? 'As exceções ativas bloqueiam mensagens. Uma mensagem corresponde quando atende a todos os campos de uma regra.'
            : 'Só as mensagens que correspondem a uma exceção ativa são liberadas. A mensagem deve atender a todos os campos da regra.';
    }

    function addRule(form, values = {}) {
        const rules = form.querySelector('[data-email-monitor-rules]');
        const rule = form.querySelector('[data-email-monitor-rule-template]').content.firstElementChild.cloneNode(true);
        for (const field of rule.querySelectorAll('[data-email-monitor-rule-field]')) {
            const key = field.dataset.emailMonitorRuleField;
            field.value = key === 'enabled' ? (values.enabled === false ? '0' : '1') : values[key] ?? '';
        }
        rules.append(rule);
        form.querySelector('[data-email-monitor-add]').disabled = rules.childElementCount >= 100;
        return rule;
    }

    function configure(form, editor) {
        const fields = form.elements;
        const settings = editor.monitoring;
        const saved = settings.response_channel ?? {};
        const models = editor.models.map(({ id }) => [id, id]);
        const choices = [['telegram', 'Telegram'], ['email', 'E-mail via SMTP']];
        if (editor.web_recipient || webChannels.has(saved.type)) {
            choices.push(['web_new', 'Novo chat de notificação'], ['web_existing', 'Conversa Web existente']);
        }
        fields.namedItem('name').value = editor.name;
        fields.revision.value = editor.revision;
        fields.enabled.value = settings.enabled && editor.account_enabled ? '1' : '0';
        fields.enabled.options[1].disabled = !editor.account_enabled;
        const interval = settings.interval || '15M';
        form.querySelector('[data-email-monitor-amount]').value = interval.slice(0, -1);
        form.querySelector('[data-email-monitor-unit]').value = interval.slice(-1);
        frequency(form);
        fields.instructions.value = settings.instructions ?? '';
        fields.thread_policy.value = settings.thread_policy ?? 'new';
        fields.turn_access.value = settings.turn_access ?? 'restricted';
        fields.retention_mode.value = settings.retention?.mode ?? 'keep';
        fields.retention_days.value = settings.retention?.days ?? '';
        retention(form);
        options(fields.model, [inherit, ...models], settings.execution?.model, true);
        options(fields.reasoning_effort, [inherit], settings.execution?.reasoning_effort, true);
        options(fields.service_tier, [inherit], settings.execution?.service_tier, true);
        execution(form, editor, true);
        form.querySelector('[data-email-monitor-model-status]').hidden = models.length > 0;
        options(fields.channel_type, choices, saved.type || (editor.web_recipient ? 'web_new' : 'telegram'));
        const destinations = form.querySelectorAll('[data-email-monitor-destination]');
        destinations[0].value = saved.type === 'telegram' ? saved.value : '';
        destinations[1].value = saved.type === 'email' ? saved.value : '';
        fields.subject.value = saved.subject ?? 'Nova mensagem recebida';
        options(fields.smtp_account, [['', 'Selecione uma conta SMTP'], ...editor.smtp_accounts.map((name) => [name, name])], saved.account, true);
        options(fields.conversation, [['', 'Selecione uma conversa'], ...editor.web_conversations.map(({ id, title }) => [id, title])], saved.conversation, true);
        fields.filter_default.value = settings.filter?.default ?? 'allow';
        form.querySelector('[data-email-monitor-rules]').replaceChildren();
        form.querySelector('[data-email-monitor-add]').disabled = false;
        for (const rule of settings.filter?.rules ?? []) addRule(form, rule);
        filterNote(form);
        channel(form, editor);
    }

    function frequency(form) {
        const amount = form.querySelector('[data-email-monitor-amount]');
        amount.max = form.querySelector('[data-email-monitor-unit]').value === 'H' ? '8760' : '525600';
    }

    function retention(form) {
        const { retention_mode, retention_days } = form.elements;
        const dated = retention_mode.value === 'after_days';
        retention_days.closest('[data-email-retention-days]').hidden = !dated;
        retention_days.disabled = !dated;
        retention_days.required = dated;
        form.querySelector('#mcp-email-retention-help').hidden = retention_mode.value === 'keep';
    }

    function statusMessage(editor) {
        const notes = [];
        if (!editor.account_enabled) notes.push('Ative a conta para habilitar a checagem.');
        if (editor.status.scheduler_running === false) notes.push('O agendador do daemon está parado.');
        if (editor.status.ingress_enabled === false) notes.push('O ingresso de eventos do agente está desativado.');
        if (!Object.hasOwn(editor.status, 'ingress_enabled') && !Object.hasOwn(editor.status, 'scheduler_running')) {
            notes.push('Estado do daemon indisponível.');
        }
        if (editor.status.next_run_at) {
            const stamp = editor.status.next_run_at;
            const due = new Date(typeof stamp === 'number' ? stamp * 1000 : stamp);
            if (Number.isFinite(due.getTime())) notes.push(`Próxima checagem · ${due.toLocaleString('pt-BR')}`);
        }
        return notes.join(' ');
    }

    async function open(trigger, dialog) {
        const form = dialog.querySelector('form');
        const fields = form.querySelector('[data-email-monitor-fields]');
        const status = form.querySelector('[data-email-monitor-status]');
        const submit = dialog.querySelector('button[type="submit"]');
        const name = trigger.dataset.emailMonitorAccount;
        const request = {};
        const initial = !editors.has(form);
        editors.set(form, request);
        submit.disabled = true;
        fields.hidden = fields.disabled = true;
        status.hidden = false;
        status.textContent = 'Carregando checagem…';
        dialog.querySelector('h2').textContent = `Checagem automática · ${name}`;
        if (initial) form.addEventListener('formdata', ({ formData }) => collect(form, formData));
        try {
            const url = new URL(form.getAttribute('action'), location.href);
            url.searchParams.set('monitor_editor', name);
            const response = await fetch(url, { headers: { Accept: 'application/json' } });
            const result = await response.json();
            if (editors.get(form) !== request || !form.isConnected) return;
            if (!response.ok || !result.ok) {
                status.textContent = typeof result.message === 'string' ? result.message : 'Não foi possível carregar a checagem. Reabra o formulário.';
                return;
            }
            configure(form, result.editor);
            editors.set(form, result.editor);
            status.textContent = statusMessage(result.editor);
            status.hidden = !status.textContent;
            fields.hidden = fields.disabled = false;
            form.dispatchEvent(new Event('portal:form-ready', { bubbles: true }));
            submit.disabled = false;
        } catch {
            if (editors.get(form) !== request) return;
            status.textContent = 'Não foi possível carregar a checagem. Reabra o formulário.';
        }
    }

    function collect(form, data) {
        const amount = form.querySelector('[data-email-monitor-amount]').valueAsNumber;
        const unit = form.querySelector('[data-email-monitor-unit]').value;
        data.set('interval', `${amount}${unit}`);
        const destination = form.querySelector('[data-email-monitor-channel]:not([disabled]) [data-email-monitor-destination]');
        if (destination) data.set('destination', destination.value);
        const rules = [...form.querySelectorAll('[data-email-monitor-rule]')].map((rule) => Object.fromEntries(
            [...rule.querySelectorAll('[data-email-monitor-rule-field]')].filter((field) => field.value.trim()).map((field) => {
                const key = field.dataset.emailMonitorRuleField;
                return [key, key === 'enabled' ? field.value === '1' : field.value.trim()];
            })
        ));
        data.set('filter_rules', JSON.stringify(rules));
    }

    document.addEventListener('click', ({ target }) => {
        const trigger = target.closest('[data-email-monitor-account]');
        if (trigger) void open(trigger, document.getElementById('mcp-email-monitor'));
        const form = target.closest('#mcp-email-monitor-form');
        if (!form) return;
        if (target.closest('[data-email-monitor-add]')) addRule(form).querySelector('input').focus();
        if (target.closest('[data-email-monitor-remove]')) {
            const rule = target.closest('[data-email-monitor-rule]');
            const next = rule.nextElementSibling ?? rule.previousElementSibling;
            rule.remove();
            const add = form.querySelector('[data-email-monitor-add]');
            add.disabled = false;
            (next?.querySelector('input') ?? add).focus();
        }
    });

    document.addEventListener('change', ({ target }) => {
        const form = target.closest('#mcp-email-monitor-form');
        if (!form) return;
        const editor = editors.get(form);
        if (target.name === 'model') execution(form, editor);
        if (target.name === 'channel_type' || target.name === 'enabled') channel(form, editor);
        if (target.name === 'filter_default') filterNote(form);
        if (target.name === 'retention_mode') retention(form);
        if (target.matches('[data-email-monitor-unit]')) frequency(form);
    });
})();
