const labels = {auto: 'Automático', manual: 'Manual', off: 'Desligado', isolated: 'Isolado'};
const endpoint = '/api/conversations/learning';

export function bindLearning(chat, getDraft, request, syncControls, selectLearning) {
    const button = chat.querySelector('[data-chat-learning-open]');
    const menu = chat.querySelector('[data-chat-menu-action="learning"]');
    const list = chat.querySelector('[data-chat-menu]');
    const dialog = document.createElement('dialog');
    dialog.className = 'chat-learning';
    dialog.setAttribute('aria-labelledby', 'chat-learning-title');
    dialog.innerHTML = `
        <h2 id="chat-learning-title">Aprendizado da conversa</h2>
        <label class="form-field">Modo de aprendizado<select></select></label>
        <p class="form-field-hint" data-mode-info></p>
        <p role="status"></p>
        <details hidden><summary>Selecionar mensagens anteriores à atualização</summary><div></div></details>
        <div class="chat-learning-actions">
            <button type="button" class="primary-button secondary-button" data-close>Fechar</button>
            <button type="button" class="primary-button secondary-button" data-analyze>Analisar agora</button>
            <button type="button" class="primary-button" data-save>Salvar</button>
        </div>`;
    chat.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const select = find('select'), hint = find('[data-mode-info]'), status = find('[role=status]');
    const save = find('[data-save]'), run = find('[data-analyze]'), history = find('details');
    let thread, state, loading = false, lastLoad = 0, sequence = 0;
    const available = draft => draft === thread && Boolean(state?.enabled);
    const override = () => thread.id ? state.override : thread.learningMode || '';
    const effective = () => override() || state.inherited;
    function display() {
        if (!state?.enabled) return;
        const mode = select.value || state.inherited;
        hint.textContent = {
            auto: 'Analisa após ' + state.delay + ' minutos de pausa ou 10 turnos.' +
                (state.archive ? ' Arquivar antecipa a análise.' : '') + (state.review ? ' Você revisa antes de salvar.' : ''),
            manual: 'Só analisa quando você pedir, inclusive após arquivar. Cada proposta exige revisão.',
            off: 'Descarta as análises e sugestões pendentes. As memórias salvas continuam disponíveis.',
            isolated: 'Descarta pendências e inicia um contexto limpo, sem consultar nem criar memórias.'
        }[mode] + (['off', 'isolated'].includes(mode) ? ' Ao reativar, somente novos turnos entram na fila.' : '');
        const canAnalyze = thread.id && ['auto', 'manual'].includes(mode);
        run.hidden = !canAnalyze;
        history.hidden = !canAnalyze || !state.history.length;
        const chosen = history.querySelectorAll('input:checked').length;
        run.textContent = chosen ? 'Analisar seleção (' + chosen + ')' : 'Analisar agora';
        run.disabled = loading || select.value !== override() || !(chosen || state.pending);
        select.disabled = loading;
        save.disabled = loading || select.value === override();
    }
    function fill() {
        select.replaceChildren(new Option('Herdar · ' + labels[state.inherited], ''));
        for (const [key, name] of Object.entries(labels)) select.add(new Option(name, key));
        select.value = override();
        status.textContent = thread.id ? state.pending + ' turno(s) pendente(s).' +
            (state.expired ? ' Expirados: ' + state.expired + '.' : '') : 'A escolha vale desde a primeira mensagem.';
        const entries = history.querySelector('div');
        entries.replaceChildren();
        for (const entry of state.history) {
            const row = document.createElement('label'), check = document.createElement('input');
            check.type = 'checkbox';
            check.value = entry.id;
            row.append(check, 'Mensagem ' + entry.sequence + ' · ' + new Date(entry.at * 1000).toLocaleString('pt-BR'));
            entries.append(row);
        }
        display();
    }
    async function load(draft, action, fields = {}) {
        const serial = ++sequence;
        loading = true;
        lastLoad = Date.now();
        if (dialog.open) display();
        try {
            const binding = draft.id ? {conversation: draft.id} : {project: draft.record.project_id || null};
            const query = draft.id ? '?conversation=' + encodeURIComponent(draft.id)
                : binding.project ? '?project=' + encodeURIComponent(binding.project) : '';
            const data = action === 'draft' || action === 'options' ? await request(endpoint + query)
                : await request(endpoint, {action, ...binding, ...fields});
            if (serial !== sequence || thread !== draft) return;
            state = data;
            if (dialog.open && state.enabled) {
                fill();
                if (action === 'analyze') status.textContent = 'Análise solicitada. Revise as sugestões em Memória › Aprendizado.';
                if (action === 'save') status.textContent = 'Modo atualizado.';
            } else if (!state.enabled) dialog.close();
        } catch (error) {
            if (serial !== sequence) return;
            if (dialog.open) status.textContent = error.detail || 'Não foi possível acessar o aprendizado. Tente novamente.';
            else state = undefined;
        } finally {
            if (serial === sequence) {
                loading = false;
                if (dialog.open) display();
                if (chat.isConnected) syncControls();
            }
        }
    }
    function sync(draft) {
        if (thread !== draft) {
            dialog.close();
            state = undefined;
            thread = draft;
            void load(draft, draft.id ? 'options' : 'draft');
        } else if (!loading && !dialog.open && Date.now() - lastLoad > 60000) {
            void load(draft, draft.id ? 'options' : 'draft');
        }
        const enabled = available(draft);
        button.hidden = !enabled || !state.shortcut;
        menu.hidden = !enabled;
        button.disabled = Boolean(draft.sending || draft.mutating);
        if (!enabled) delete button.dataset.mode;
        if (enabled) {
            const label = 'Aprendizado · ' + labels[effective()];
            menu.querySelector('span').textContent = label;
            button.title = label;
            button.dataset.mode = effective();
            button.setAttribute('aria-label', label);
        }
        list.toggleAttribute('data-only-learning', !draft.id);
    }
    function open() {
        if (!available(getDraft()) || dialog.open) return;
        fill();
        dialog.showModal();
        void load(thread, thread.id ? 'options' : 'draft');
    }
    find('[data-close]').onclick = () => dialog.close();
    select.onchange = display;
    history.onchange = display;
    run.onclick = () => void load(thread, 'analyze', {
        selected: [...history.querySelectorAll('input:checked')].map(item => item.value)
    });
    save.onclick = () => {
        if (thread.id) return void load(thread, 'save', {mode: select.value, revision: state.revision});
        selectLearning(thread, select.value);
        syncControls();
        dialog.close();
    };
    button.onclick = open;
    return {sync, open, available};
}
