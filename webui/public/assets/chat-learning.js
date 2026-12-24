import { assistantAction, bindMemoryAssistant } from './memory-assistant.js';

const labels = {auto: 'Automático', manual: 'Manual', off: 'Desligado', isolated: 'Isolado'};
const endpoint = '/api/conversations/learning';
const modes = {ensinar: 'teach', consultar: 'search', corrigir: 'chat', esquecer: 'chat', revisar: 'review', testar: 'simulate'};
const steps = {waiting:'Aguardando análise', requested:'Análise solicitada', running:'Em análise', review:'Aguardando revisão',
    failed:'Com falha', unchanged:'Sem sugestões', approved:'Aprovadas', rejected:'Rejeitadas'};
const messageCount = count => count === 1 ? '1 mensagem' : count + ' mensagens';

export function bindLearning(chat, getDraft, request, syncControls, selectLearning, notify) {
    const button = chat.querySelector('[data-chat-learning-open]');
    const menu = chat.querySelector('[data-chat-menu-action="learning"]');
    const list = chat.querySelector('[data-chat-menu]');
    const dialog = document.createElement('dialog');
    dialog.className = 'chat-learning';
    dialog.setAttribute('aria-labelledby', 'chat-learning-title');
    dialog.innerHTML = `
        <div class="ma-heading">
            <h2 id="chat-learning-title">Memória e aprendizado</h2>
            <button type="button" data-close aria-label="Fechar" title="Fechar">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5l14 14M19 5 5 19"/></svg>
            </button>
        </div>
        <section data-conversation hidden>
            <h3>Aprender com esta conversa</h3>
            <p class="ma-meta" data-analysis-summary></p>
            <div class="ma-links ma-options">
                <button type="button" class="primary-button" data-analysis="full">Analisar conversa completa</button>
                <button type="button" class="primary-button secondary-button" data-analysis="since">Analisar desde a última análise</button>
                <button type="button" class="primary-button secondary-button" data-analysis="selection">Selecionar mensagens</button>
                <button type="button" class="primary-button secondary-button" data-continue hidden>Continuar análise anterior</button>
            </div>
            <p class="ma-meta" data-analysis-info></p>
        </section>
        <section data-assistant>
            <h3>Agente de memória</h3>
            <div class="ma-links ma-options">
                <button type="button" class="primary-button secondary-button" data-mode="teach">Ensinar uma nova orientação</button>
                <button type="button" class="primary-button secondary-button" data-mode="chat">Conversar e corrigir memórias</button>
                <button type="button" class="primary-button secondary-button" data-mode="search">Consultar memórias</button>
                <button type="button" class="primary-button secondary-button" data-recent>Conversas recentes</button>
            </div>
        </section>
        <section data-review hidden>
            <h3>Sugestões</h3>
            <button type="button" class="primary-button secondary-button" data-suggestions>Revisar sugestões</button>
            <div class="ma-links" data-proposals></div>
        </section>
        <section>
            <label class="form-field">Modo de aprendizado<select></select></label>
            <p class="form-field-hint" data-mode-info></p>
            <details data-queue hidden>
                <summary>Fila de aprendizado</summary>
                <p class="ma-meta" data-last-run></p>
                <dl class="ma-counts" hidden></dl>
                <details data-history hidden><summary>Selecionar mensagens anteriores à atualização</summary><div></div></details>
                <button type="button" class="primary-button secondary-button" data-analyze>Analisar agora</button>
            </details>
            <p role="status"></p>
            <div class="chat-learning-actions">
                <a href="/?section=mcp-memory&amp;tab=aprendizado">Configurações de aprendizado</a>
                <button type="button" class="primary-button" data-save>Salvar</button>
            </div>
        </section>`;
    chat.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const select = find('select'), hint = find('[data-mode-info]'), status = find('[role=status]');
    const save = find('[data-save]'), run = find('[data-analyze]'), history = find('[data-history]');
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
    const override = () => thread.id ? state.override : thread.shortcutLearningMode ?? thread.learningMode;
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
        const draft = thread;
        const origin = trigger.closest('[data-chat-message]');
        const chosen = origin?.dataset.chatMessage;
        dialog.close();
        picker.innerHTML = `
            <h2>Selecionar mensagens para aprendizado</h2>
            <p class="ma-meta">Marque suas mensagens e as respostas que ajudam a entender o contexto.</p>
            <div class="ma-pick-tools">
                <button type="button" data-older hidden>Carregar anteriores</button>
                <button type="button" data-toggle-all disabled>Marcar exibidas</button>
            </div>
            <div data-items></div>
            <p class="ma-meta" role="status"></p>
            <div class="ma-pick-actions"></div>`;
        const items = picker.querySelector('[data-items]'), feedback = picker.querySelector('[role=status]');
        const older = picker.querySelector('[data-older]'), toggle = picker.querySelector('[data-toggle-all]');
        const actions = picker.querySelector('.ma-pick-actions');
        const selected = () => Array.from(items.querySelectorAll(':checked'), item => item.value);
        const use = options => launch({message_ids:selected(), ...options}, trigger);
        const analyze = assistantAction('Analisar trecho', () => use({mode:'teach', analysis:'selection'}));
        analyze.dataset.analyzeSelection = '';
        actions.append(assistantAction('Cancelar', () => picker.close()),
            assistantAction('Corrigir orientação', () => use({mode:'chat'})), analyze,
            assistantAction('Ensinar agora', () => use({mode:'teach'}), true));
        function update() {
            const length = selected().length;
            for (const action of Array.from(actions.children).slice(1)) action.disabled = !length;
            toggle.disabled = !items.childElementCount;
            toggle.textContent = length && length === items.childElementCount ? 'Limpar seleção' : 'Marcar exibidas';
            feedback.textContent = items.childElementCount ? messageCount(length) + (length === 1 ? ' selecionada' : ' selecionadas')
                : 'Nenhuma mensagem disponível para análise.';
        }
        // Uma mensagem antiga pode estar fora da última página do histórico.
        // Inclua respostas próximas sem perder a mensagem de origem na paginação.
        const originSequence = Number(origin?.dataset.chatSequence);
        let before = chosen && (draft.hasNewer || draft.nextCursor - originSequence >= 50)
            ? originSequence + 25 : undefined;
        function prepend(messages, cursor) {
            const rows = document.createDocumentFragment();
            for (const message of messages) {
                const label = document.createElement('label'), check = document.createElement('input');
                check.type = 'checkbox';
                check.value = message.id;
                check.checked = message.id === chosen;
                label.append(check, (message.role === 'user' ? 'Você · ' : 'Assistente · ') + message.text);
                rows.append(label);
            }
            items.prepend(rows);
            items.scrollTop = 0;
            before = cursor;
            older.hidden = !before;
            older.textContent = 'Carregar anteriores';
            update();
        }
        async function loadPage() {
            feedback.textContent = 'Carregando mensagens…';
            older.disabled = true;
            try {
                const page = await request(endpoint, {action:'messages', conversation:draft.id, before});
                if (!picker.open || !items.isConnected || draft !== thread) return;
                const initial = !items.childElementCount;
                prepend(page.items, page.before);
                if (initial && chosen) {
                    const marked = items.querySelector(':checked');
                    if (marked) marked.focus();
                    else feedback.textContent = 'A mensagem de origem não está disponível para aprendizado. Escolha outra mensagem.';
                }
            } catch (error) {
                feedback.textContent = error.detail || 'Não foi possível carregar as mensagens.';
                older.hidden = false;
                older.textContent = 'Tentar novamente';
            } finally {
                older.disabled = false;
            }
        }
        items.onchange = update;
        toggle.onclick = () => {
            const mark = Boolean(items.querySelector('input:not(:checked)'));
            for (const box of items.querySelectorAll('input')) box.checked = mark;
            update();
        };
        older.onclick = loadPage;
        update();
        picker.showModal();
        void loadPage();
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
        if (verb === 'analisar') {
            if (prompt.toLowerCase() === verb) {
                open();
                if (dialog.open) accepted();
            } else if (canSelect()) {
                launch({mode:'teach', analysis:'full', text:prompt.slice(verb.length).trim()}, button, accepted);
            } else notify('Escolha uma conversa com aprendizado automático ou manual para analisar.', 'warning');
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
        const pending = state.counts?.review || 0;
        find('[data-suggestions]').textContent = 'Revisar sugestões (' + pending + ')';
        if (!pending) proposals.replaceChildren();
        const last = state?.last_run;
        find('[data-last-run]').textContent = !last ? '' : last.status === 'failed' ? 'Falha ao processar a fila.'
            : !last.changes ? 'Último lote sem sugestões.' : 'Sugestões do último lote · ' + last.changes;
        const analysis = state.analysis;
        if (analysis) {
            const lastDate = analysis.last_at && new Date(analysis.last_at * 1000).toLocaleString('pt-BR', {dateStyle:'short', timeStyle:'short'});
            const total = messageCount(analysis.total);
            find('[data-analysis-summary]').textContent = lastDate
                ? total + ' · ' + analysis.new + (analysis.new === 1 ? ' nova' : ' novas') + ' · Última análise em ' + lastDate
                : total + (analysis.total === 1 ? ' disponível' : ' disponíveis');
            find('[data-analysis-info]').textContent = !analysis.total
                ? 'A análise fica disponível quando houver mensagens concluídas com o aprendizado ativo.'
                : 'O agente analisa o histórico disponível e conversa com você antes de salvar.';
        }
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
        const canAnalyze = canSelect() && ['auto', 'manual'].includes(mode);
        find('[data-assistant]').hidden = !enabled() || mode === 'isolated';
        find('[data-review]').hidden = !canAnalyze || !state.counts?.review;
        find('[data-queue]').hidden = !canAnalyze;
        find('[data-conversation]').hidden = !canAnalyze || !state.analysis;
        const locked = loading || select.value !== override();
        for (const action of dialog.querySelectorAll('.ma-links button, [data-suggestions]')) action.disabled = locked;
        for (const action of dialog.querySelectorAll('[data-analysis]')) {
            action.disabled = locked || !state.analysis?.total || (action.dataset.analysis === 'since'
                && (!state.analysis?.last_at || !state.analysis.new));
        }
        find('[data-continue]').hidden = !state.analysis?.last_id;
        history.hidden = !canAnalyze || !state.history.length;
        const chosen = history.querySelectorAll('input:checked').length;
        run.textContent = chosen ? 'Analisar seleção (' + chosen + ')' : 'Analisar pendências agora';
        const pending = state.counts ? state.counts.waiting + state.counts.failed : state.pending;
        run.disabled = locked || !(chosen || pending);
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
            find('[data-queue]').open = false;
            history.open = false;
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
        proposals.replaceChildren();
        fill();
        dialog.showModal();
        dialog.scrollTop = 0;
        void load(thread, thread.id ? 'options' : 'draft');
    }
    find('[data-close]').onclick = () => dialog.close();
    find('[data-analysis=full]').onclick = () => launch({mode:'teach', analysis:'full'});
    find('[data-analysis=since]').onclick = () => launch({mode:'teach', analysis:'since'});
    find('[data-analysis=selection]').onclick = () => selectMessages(button);
    find('[data-continue]').onclick = () => launch({id:state.analysis.last_id});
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
