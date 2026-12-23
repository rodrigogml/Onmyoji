import { assistantAction, bindMemoryAssistant } from './memory-assistant.js';

const labels = {auto: 'Automático', manual: 'Manual', off: 'Desligado', isolated: 'Isolado'};
const endpoint = '/api/conversations/learning';
const modes = {ensinar: 'teach', consultar: 'search', corrigir: 'chat', esquecer: 'chat',
    analisar: 'chat', revisar: 'review', testar: 'simulate'};
const steps = {waiting:'Aguardando análise', requested:'Análise solicitada', running:'Em análise', review:'Aguardando revisão',
    failed:'Com falha', unchanged:'Sem sugestões', approved:'Aprovadas', rejected:'Rejeitadas'};

export function bindLearning(chat, getDraft, request, syncControls, selectLearning, notify) {
    const button = chat.querySelector('[data-chat-learning-open]');
    const menu = chat.querySelector('[data-chat-menu-action="learning"]');
    const list = chat.querySelector('[data-chat-menu]');
    const dialog = document.createElement('dialog');
    dialog.className = 'chat-learning';
    dialog.setAttribute('aria-labelledby', 'chat-learning-title');
    dialog.innerHTML = `
        <h2 id="chat-learning-title">Memória e aprendizado</h2>
        <div class="ma-links" data-assistant>
            <button type="button" class="primary-button" data-mode="chat">Conversar com a memória</button>
            <button type="button" class="primary-button secondary-button" data-mode="teach">Ensinar agora</button>
            <button type="button" class="primary-button secondary-button" data-mode="search">Consultar memórias</button>
            <button type="button" class="primary-button secondary-button" data-recent>Conversas recentes</button>
        </div>
        <label class="form-field">Modo de aprendizado<select></select></label>
        <p class="form-field-hint" data-mode-info></p>
        <p role="status"></p>
        <dl class="ma-counts" hidden></dl>
        <div class="ma-links" data-review hidden>
            <button type="button" class="primary-button secondary-button" data-suggestions>Revisar sugestões</button>
            <div class="ma-links" data-proposals></div>
        </div>
        <details hidden><summary>Selecionar mensagens anteriores à atualização</summary><div></div></details>
        <p><a href="/?section=mcp-memory&amp;tab=aprendizado">Configurações de aprendizado</a></p>
        <div class="chat-learning-actions">
            <button type="button" class="primary-button secondary-button" data-close>Fechar</button>
            <button type="button" class="primary-button secondary-button" data-analyze>Analisar agora</button>
            <button type="button" class="primary-button" data-save>Salvar</button>
        </div>`;
    chat.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const select = find('select'), hint = find('[data-mode-info]'), status = find('[role=status]');
    const save = find('[data-save]'), run = find('[data-analyze]'), history = find('details');
    const counts = find('.ma-counts'), proposals = find('[data-proposals]');
    const offer = chat.querySelector('[data-memory-offer]');
    const assistant = bindMemoryAssistant(chat, {inChat:true, request, onChange:() => {
        if (thread?.id) void load(thread, 'options');
    }});
    const picker = document.createElement('dialog');
    picker.className = 'memory-picker';
    picker.setAttribute('aria-label', 'Selecionar mensagens para aprendizado');
    chat.append(picker);
    let timer, offered;
    let thread, state, loading = false, lastLoad = 0, sequence = 0;
    const available = draft => draft === thread && Boolean(state?.enabled);
    const override = () => thread.id ? state.override : thread.learningMode || '';
    const effective = () => override() || state.inherited;
    const enabled = () => available(getDraft()) && effective() !== 'isolated';
    const canSelect = () => enabled() && effective() !== 'off' && !!thread.id;

    function launch(options, trigger = button, accepted) {
        if (!enabled()) return;
        dialog.close();
        picker.close();
        const binding = thread.id ? {conversation:thread.id} : thread.record.project_id ? {project:thread.record.project_id} : {};
        void assistant.open({...binding, ...options}, trigger, accepted);
    }

    function selectMessages(trigger) {
        if (!canSelect()) return;
        const chosen = trigger.closest('[data-chat-message]')?.dataset.chatMessage;
        const heading = document.createElement('h2');
        heading.textContent = 'Selecionar mensagens para aprendizado';
        const hint = document.createElement('p');
        hint.textContent = 'Escolha até 24 mensagens concluídas. As respostas servem de contexto. Você decide a orientação que será salva.';
        const items = document.createElement('div');
        items.dataset.items = '';
        for (const row of chat.querySelectorAll('[data-chat-live-history] [data-chat-message]')) {
            const message = thread.messages.get(row.dataset.chatMessage);
            if (!message?.text?.trim() || message.intermediate || message.state !== 'completed') continue;
            const label = document.createElement('label'), check = document.createElement('input');
            check.type = 'checkbox';
            check.value = message.id;
            check.checked = message.id === chosen;
            const text = message.text.trim();
            label.append(check, (message.role === 'user' ? 'Você · ' : 'Assistente · ') + text.slice(0, 260) + (text.length > 260 ? '…' : ''));
            items.append(label);
        }
        const selected = () => Array.from(items.querySelectorAll(':checked'), item => item.value);
        const actions = document.createElement('div');
        actions.className = 'ma-pick-actions';
        actions.append(assistantAction('Cancelar', () => picker.close()));
        for (const [mode, title] of [['chat','Corrigir orientação'], ['search','Analisar trecho'], ['teach','Ensinar agora']]) {
            actions.append(assistantAction(title, () => launch({message_ids:selected(), mode}, trigger), mode === 'teach'));
        }
        items.onchange = () => {
            const length = selected().length;
            for (const action of Array.from(actions.children).slice(1)) action.disabled = !length || length > 24;
        };
        items.onchange();
        picker.replaceChildren(heading, hint, items, actions);
        picker.showModal();
        items.querySelector(':checked')?.focus();
    }

    function command(text, accepted) {
        const match = /^\/(?:memoria|memory)(?:\s+([\s\S]*))?$/iu.exec(text.trim());
        if (!match) return false;
        if (!enabled()) {
            notify('O agente de memória não está disponível nesta conversa.', 'warning');
            return true;
        }
        const prompt = match[1]?.trim() || '';
        const verb = prompt.split(/\s/u)[0].toLowerCase();
        if (verb === 'analisar' && prompt.toLowerCase() === verb) {
            open();
            if (dialog.open) accepted();
        } else {
            const mode = Object.hasOwn(modes, verb) ? modes[verb] : 'chat';
            const value = prompt.toLowerCase() === verb && Object.hasOwn(modes, verb) ? ''
                : Object.hasOwn(modes, verb) && !['corrigir','esquecer'].includes(verb) ? prompt.slice(verb.length).trim() : prompt;
            launch({mode, ...(value ? {text:value} : {})}, button, accepted);
        }
        return true;
    }

    function suggest(draft, text) {
        if (!canSelect() || draft !== thread || !/\b(?:aprenda|memorize|guarde (?:isso|esta orientação)|(?:corrija|atualize|altere|esqueça|revogue) (?:a |essa |esta )?(?:memória|orientação|regra))\b/iu.test(text)) return;
        offered = text;
        offer.hidden = false;
    }
    offer.querySelector('[data-ignore]').onclick = () => { offered = ''; offer.hidden = true; };
    offer.querySelector('[data-teach]').onclick = () => {
        if (canSelect() && offered) launch({mode:'teach', text:offered});
        offered = '';
        offer.hidden = true;
    };

    async function suggestions(offset = 0) {
        const draft = thread;
        try {
            const page = await request(endpoint, {action:'pending', conversation:draft.id, offset});
            if (thread !== draft || !dialog.open || !canSelect()) return;
            proposals.replaceChildren();
            for (const item of page.items) {
                proposals.append(assistantAction(item.change.applies_when, () =>
                    launch({proposal:item.id, proposal_revision:item.revision})));
            }
            if (offset) proposals.append(assistantAction('Anteriores', () => suggestions(Math.max(0, offset - 20))));
            if (offset + page.items.length < page.total) proposals.append(assistantAction('Próximas', () => suggestions(offset + 20)));
            if (!page.total) proposals.textContent = 'Nenhuma sugestão pendente nesta conversa.';
        } catch (error) {
            if (draft === thread) status.textContent = error.detail || 'Não foi possível carregar as sugestões.';
        }
    }

    function activity() {
        counts.replaceChildren();
        counts.hidden = !state?.counts || !canSelect();
        if (!counts.hidden) {
            for (const [name, label] of Object.entries(steps)) {
                const value = state.counts[name] || 0;
                if (!value && ['unchanged','approved','rejected'].includes(name)) continue;
                const key = document.createElement('dt'), number = document.createElement('dd');
                key.textContent = label;
                number.textContent = value;
                counts.append(key, number);
            }
        }
        find('[data-review]').hidden = !canSelect() || !state?.counts?.review;
        const last = state?.last_run;
        if (canSelect() && last) status.textContent = last.status === 'failed' ? 'A última análise falhou.'
            : last.changes ? 'Última análise com ' + last.changes + ' sugestão(ões).' : 'Última análise concluída sem sugestões.';
    }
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
        find('[data-assistant]').hidden = !enabled() || mode === 'isolated';
        for (const action of dialog.querySelectorAll('.ma-links button')) action.disabled = loading || select.value !== override();
        run.hidden = !canAnalyze;
        history.hidden = !canAnalyze || !state.history.length;
        const chosen = history.querySelectorAll('input:checked').length;
        run.textContent = chosen ? 'Analisar seleção (' + chosen + ')' : 'Analisar agora';
        const pending = state.counts ? state.counts.waiting + state.counts.failed : state.pending;
        run.disabled = loading || select.value !== override() || !(chosen || pending);
        select.disabled = loading;
        save.disabled = loading || select.value === override();
    }
    function fill() {
        select.replaceChildren(new Option('Herdar · ' + labels[state.inherited], ''));
        for (const [key, name] of Object.entries(labels)) select.add(new Option(name, key));
        select.value = override();
        status.textContent = thread.id ? (state.expired ? state.expired + ' turno(s) expirado(s).' : '') : 'A escolha vale desde a primeira mensagem.';
        activity();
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
    async function load(draft, action, fields = {}, background = false) {
        const serial = ++sequence;
        clearTimeout(timer);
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
            if (state?.last_run?.at !== data.last_run?.at && data.last_run && background) {
                notify(data.last_run.status === 'failed' ? 'A análise da conversa falhou. Confira o aprendizado.'
                    : data.last_run.changes ? 'Análise concluída. Confira as sugestões em Aprendizado.'
                        : 'Análise concluída sem novas sugestões.', data.last_run.status === 'failed' ? 'error' : 'success');
            }
            state = data;
            if (dialog.open && state.enabled) {
                if (background) activity();
                else fill();
                if (action === 'analyze') status.textContent = 'Análise solicitada. Você pode fechar esta janela.';
                if (action === 'save') status.textContent = 'Modo atualizado.';
            } else if (!state.enabled) dialog.close();
        } catch (error) {
            if (serial !== sequence) return;
            if (dialog.open) status.textContent = error.detail || 'Não foi possível acessar o aprendizado. Tente novamente.';
            else if (!background) state = undefined;
        } finally {
            if (serial === sequence) {
                loading = false;
                if (dialog.open) display();
                if (chat.isConnected) syncControls();
                if (state?.counts?.requested || state?.counts?.running) timer = setTimeout(() => {
                    if (thread === draft && chat.isConnected && chat.getClientRects().length) void load(draft, 'options', {}, true);
                }, 3000);
            }
        }
    }
    function sync(draft) {
        if (thread !== draft) {
            dialog.close();
            picker.close();
            assistant.close(false);
            proposals.replaceChildren();
            offer.hidden = true;
            offered = '';
            state = undefined;
            thread = draft;
            void load(draft, draft.id ? 'options' : 'draft');
        } else if (!loading && !dialog.open && Date.now() - lastLoad > 60000) {
            void load(draft, draft.id ? 'options' : 'draft');
        }
        const enabled = available(draft);
        chat.toggleAttribute('data-chat-memory-context', canSelect());
        chat.toggleAttribute('data-chat-memory-enabled', enabled && effective() !== 'isolated');
        if (!canSelect()) {
            picker.close();
            offer.hidden = true;
            offered = '';
        }
        if (!enabled || effective() === 'isolated') assistant.close(false);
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
    for (const action of dialog.querySelectorAll('[data-mode]')) action.onclick = () => launch({mode:action.dataset.mode});
    find('[data-recent]').onclick = () => launch({recent:true});
    find('[data-suggestions]').onclick = () => void suggestions();
    chat.querySelector('[data-chat-live-history]').addEventListener('click', event => {
        const trigger = event.target.closest('[data-message-memory]');
        if (trigger) selectMessages(trigger);
    });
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
    return {sync, open, available, command, suggest};
}
