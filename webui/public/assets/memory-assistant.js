import { bindChatRecorder } from './chat-recorder.js';

export const sessionPath = '/api/conversations/memory-sessions';
const actions = {
    create: 'Criar memória', revise: 'Atualizar memória', revoke: 'Desativar memória', restore: 'Restaurar versão',
    merge: 'Unificar memórias', split: 'Dividir memória', change_scope: 'Alterar escopo',
};
const phases = {
    queued: 'Aguardando o agente…', processing: 'Analisando…', failed: 'Falha no processamento.',
    proposed: 'Aguardando sua revisão', cancelled: 'Análise cancelada', ready: 'Disponível',
};
const sources = {full:'Conversa completa', since:'Desde a última análise', selection:'Trecho selecionado'};
const introductions = {
    chat: 'Converse sobre suas preferências, consulte regras ou peça uma correção.',
    teach: 'Descreva o que você quer que eu aprenda e em quais situações devo aplicar.',
    search: 'Que orientação você quer consultar? Você pode perguntar pela origem e pelas versões anteriores.',
    review: 'Revise as orientações deste escopo. Você pode pedir ajustes em linguagem natural.',
    simulate: 'Descreva uma situação para testar as regras aplicáveis. A simulação não executa a tarefa.',
};

export function clientId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
}

function node(tag, text, cls) {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text) item.textContent = text;
    return item;
}

export function assistantAction(label, click, primary = false) {
    const button = node('button', label, 'primary-button' + (primary ? '' : ' secondary-button'));
    button.type = 'button';
    button.onclick = click;
    return button;
}

export function sessionLinks(sessions, open) {
    return sessions.map(item => {
        const label = item.title || 'Conversa com a memória';
        const button = assistantAction(label, () => open(item.id));
        const date = new Date(item.updated * 1000).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
        button.append(node('small', [date, phases[item.status]].join(' · ')));
        return button;
    });
}

function ruleFields(rule) {
    const fields = node('dl');
    for (const [label, value] of [
        ['Quando aplicar', rule.applies_when], ['Instrução', rule.instruction],
        ['Palavras-chave', rule.keywords?.join(' · ')],
    ]) {
        if (value) fields.append(node('dt', label), node('dd', value));
    }
    return fields;
}

function proposal(change, index, scope, edit) {
    const card = node('article', null, 'ma-proposal');
    const caption = [scope(change.scope)];
    if (change.action === 'restore') caption.push('Versão ' + change.version, change.active ? 'Ativa' : 'Desativada');
    if (change.action === 'merge') caption.push('As demais regras serão desativadas');
    card.append(node('h4', (index + 1) + '. ' + actions[change.action]), node('p', caption.join(' · '), 'ma-meta'));
    if (change.reason) card.append(node('p', change.reason));
    if (change.action === 'split') {
        for (const part of change.parts) card.append(ruleFields(part));
    } else card.append(ruleFields(change));
    const previous = [change.current, ...(change.source_rules ?? [])].filter(Boolean);
    if (previous.length) {
        const details = node('details');
        details.append(node('summary', 'Comparar com as versões atuais'));
        for (const rule of previous) {
            const state = rule.active === false ? 'Desativada' : 'Ativa';
            details.append(node('p', [scope(rule.scope), state, 'Versão ' + rule.version].join(' · '), 'ma-meta'), ruleFields(rule));
        }
        card.append(details);
    }
    card.append(assistantAction('Ajustar em conversa', () => edit(index + 1)));
    return card;
}

/** A sessão permanece no Gateway. O painel mantém somente o rascunho local de cada sessão. */
export function bindMemoryAssistant(host, {request, inChat = false, onChange = () => {}, onClose = () => {}}) {
    const dialog = node('dialog', null, 'memory-assistant');
    dialog.setAttribute('aria-label', 'Agente de memória');
    dialog.innerHTML = `
        <header>
            <div>
                <h2>Agente de memória</h2>
                <p class="ma-meta" data-scope></p>
                <p class="ma-meta" data-analysis-context></p>
            </div>
            <button type="button" data-expand title="Expandir" aria-label="Expandir"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5"/></svg></button>
            <button type="button" data-close title="Voltar" aria-label="Voltar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5l14 14M19 5 5 19"/></svg></button>
        </header>
        <div class="ma-toolbar">
            <button type="button" data-sessions>Conversas</button>
            <button type="button" data-new>Nova conversa</button>
            <button type="button" data-remove>Excluir diálogo</button>
        </div>
        <div class="ma-timeline" tabindex="0" aria-label="Interação com a memória"></div>
        <div class="ma-feedback">
            <p role="status"></p><p role="alert"></p>
            <button type="button" data-reload hidden>Atualizar</button>
            <button type="button" data-cancel hidden>Interromper</button>
        </div>
        <form class="ma-form">
            <textarea rows="2" maxlength="12000" aria-label="Mensagem para o agente de memória" placeholder="Escreva ou peça um ajuste…" data-chat-input></textarea>
            <input type="file" accept="audio/*" data-chat-audio-picker hidden>
            <div class="ma-controls">
                <button type="button" data-chat-record aria-label="Ditar mensagem" title="Ditar mensagem">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3m-4 0h8"/></svg>
                </button>
                <div data-chat-recording hidden>
                    <span data-chat-recording-label role="status"></span><span data-chat-recording-time></span>
                    <span data-chat-recording-waveform aria-hidden="true"></span>
                    <button type="button" data-chat-recording-finish>Transcrever</button>
                    <button type="button" data-chat-recording-transcribe hidden>Transcrever</button>
                    <button type="button" data-chat-recording-discard>Descartar</button>
                </div>
                <button class="primary-button" type="submit">Enviar</button>
            </div>
        </form>`;
    host.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const field = find('textarea'), timeline = find('.ma-timeline'), form = find('form');
    const error = find('[role=alert]'), status = find('[role=status]');
    const expand = find('[data-expand]'), refresh = find('[data-reload]');
    const context = find('[data-analysis-context]');
    const drafts = new Map();
    let session, binding, trigger, timer, historyKey, retry;
    let view = 0, busy = false, voice = false, listening = false, expanded = false;
    const running = () => ['queued', 'processing'].includes(session?.status);
    const current = serial => serial === view && dialog.open && host.isConnected;
    const scope = id => !id ? 'Global' : 'Projeto · ' + (session?.project === id && session.project_name || id);

    const recorder = bindChatRecorder(form, {
        getThread: () => session,
        canAttach: item => item && item === session && dialog.open && !busy && !running() && !listening && !retry,
        saveRecording: transcribe,
        addFiles: (item, files) => files.length && transcribe(item, files[0]),
        captureLimit: () => ({ bytes: 16 * 1024 * 1024, seconds: 300 }),
        changed: sync,
        report: (_, text) => { error.textContent = text; },
    });

    async function transcribe(item, file) {
        if (item !== session || busy || listening) return;
        const serial = view;
        listening = true;
        error.textContent = '';
        sync();
        try {
            const { text } = await request('/api/conversations/draft-transcription/attachments', file, 'POST', {timeoutMs:345000});
            if (!current(serial)) return;
            if (!text?.trim() || text.length + field.value.length + 1 > field.maxLength) {
                error.textContent = 'A fala não foi reconhecida ou excede o tamanho disponível.';
                return;
            }
            field.value += (field.value ? '\n' : '') + text;
            voice = true;
            field.focus();
        } catch (failure) {
            if (current(serial)) error.textContent = failure.detail || 'Não foi possível transcrever o áudio.';
        } finally {
            if (current(serial)) {
                listening = false;
                sync();
            }
        }
    }

    function sync() {
        recorder.sync();
        const capturing = session && recorder.active(session);
        const locked = busy || listening || Boolean(capturing) || Boolean(retry);
        field.readOnly = locked || !session;
        form.hidden = !session;
        find('[type=submit]').disabled = field.readOnly || running() || !field.value.trim();
        find('[data-remove]').hidden = !session;
        find('[data-cancel]').hidden = !running();
        for (const button of dialog.querySelectorAll('.ma-toolbar button, .ma-timeline button, [data-cancel]')) button.disabled = locked;
        if (retry) {
            find('[data-new]').disabled = false;
            find('[data-sessions]').disabled = false;
        }
        const confirm = find('[data-approve]');
        if (confirm && field.value.trim()) confirm.disabled = true;
        const progress = session?.progress;
        status.textContent = listening ? 'Transcrevendo áudio…' : busy ? 'Aguarde…' : running()
            ? phases[session.status] + (progress?.total ? ' ' + progress.done + ' de ' + progress.total : '')
            : voice ? 'Confira a transcrição. Para confirmar uma mudança, use o botão.' : '';
    }

    function remember() {
        if (!session) return;
        if (field.value) drafts.set(session.id, {text:field.value, voice});
        else drafts.delete(session.id);
    }

    function show(data) {
        if (data.id !== session?.id) {
            const draft = drafts.get(data.id);
            field.value = draft?.text || '';
            voice = Boolean(draft?.voice);
        }
        const changed = data.revision !== session?.revision || session?.status !== data.status;
        session = data;
        find('[data-scope]').textContent = scope(data.project);
        const source = data.analysis;
        context.textContent = source ? [
            sources[source.kind] || 'Contexto da conversa',
            source.total === 1 ? '1 mensagem' : source.total + ' mensagens',
            ...(source.redacted ? ['Dados sensíveis ocultados'] : []),
        ].join(' · ') : '';
        if (!changed) return;
        timeline.replaceChildren();
        if (!data.messages.length) timeline.append(node('p', source && running()
            ? 'O agente está analisando a conversa. Você poderá revisar as sugestões antes de salvar.'
            : introductions[data.mode] || introductions.chat, 'ma-intro'));
        for (const message of data.messages) {
            const user = message.role === 'user';
            const bubble = node('article', null, user ? 'ma-message ma-user' : 'ma-message');
            bubble.append(node('strong', user ? 'Você' : 'Agente de memória'), node('p', message.text));
            timeline.append(bubble);
        }
        if (data.status === 'proposed' && data.changes?.length) {
            const count = data.changes.length;
            const title = node('h3', (count > 1 ? count + ' propostas' : 'Proposta') + ' · Revisão ' + data.revision);
            timeline.append(title);
            data.changes.forEach((change, index) => timeline.append(proposal(change, index, scope, number => {
                if (!field.value) field.value = 'Na proposta ' + number + ', ';
                field.focus();
                sync();
            })));
            const controls = node('div', null, 'ma-controls');
            const approve = assistantAction(count > 1 ? 'Aprovar as ' + count + ' alterações' : 'Aprovar e salvar', () => send('approve'), true);
            approve.dataset.approve = '';
            controls.append(assistantAction('Descartar', () => send('reject')), approve);
            timeline.append(controls);
            timeline.scrollTop = title.offsetTop - timeline.offsetTop;
        } else {
            if (data.status === 'failed' || data.status === 'cancelled') {
                timeline.append(node('p', data.error || phases[data.status], 'ma-meta'),
                    assistantAction('Tentar novamente', () => send('retry')));
            }
            if (data.rules?.length) {
                for (const rule of data.rules) {
                    const state = rule.active ? 'Ativa' : 'Desativada';
                    timeline.append(node('p', [scope(rule.scope), state, 'Versão ' + rule.version, rule.id].join(' · '), 'ma-meta'),
                        assistantAction('Ver memória', () => open({...binding, rule:rule.id})));
                }
            }
            if (data.can_undo && !running()) timeline.append(assistantAction('Desfazer última alteração', () => send('undo')));
            timeline.scrollTop = timeline.scrollHeight;
        }
    }

    function reset() {
        remember();
        view++;
        clearTimeout(timer);
        session = null;
        listening = busy = voice = false;
        field.value = '';
        recorder.sync();
        context.textContent = '';
        error.textContent = '';
        refresh.hidden = true;
        retry = null;
    }

    function failed(failure, next, label = 'Atualizar') {
        if ([401, 403, 404].includes(failure.status)) {
            if (session) drafts.delete(session.id);
            field.value = '';
            reset();
            timeline.replaceChildren();
            next = null;
        }
        error.textContent = failure.detail || 'Não foi possível consultar o agente de memória. Tente novamente.';
        if (!session) {
            timeline.replaceChildren(node('h3', 'Não foi possível abrir o diálogo'),
                node('p', next ? 'Tente novamente para retomar a solicitação.'
                    : 'Volte para ajustar o pedido ou inicie outra conversa.', 'ma-intro'));
        }
        refresh.textContent = label;
        refresh.hidden = !next;
        retry = next;
        sync();
    }

    function schedule(serial) {
        if (!running() || !current(serial)) return;
        clearTimeout(timer);
        timer = setTimeout(() => poll(serial), 1300);
    }

    async function poll(serial) {
        if (!current(serial) || busy) return;
        const prior = session;
        try {
            const data = await request(sessionPath + '?id=' + encodeURIComponent(prior.id));
            if (!current(serial) || busy || prior !== session) return;
            show(data);
            sync();
            schedule(serial);
            if (data.analysis && !running()) onChange();
        } catch (failure) {
            if (current(serial) && !busy && prior === session) failed(failure, () => open({id:prior.id}));
        }
    }

    async function dispatch(body, onSuccess) {
        if (busy || !dialog.open) return;
        const serial = view;
        clearTimeout(timer);
        error.textContent = '';
        refresh.hidden = true;
        retry = null;
        busy = true;
        sync();
        try {
            const data = typeof body === 'string' ? await request(body) : await request(sessionPath, body);
            if (current(serial)) onSuccess(data);
        } catch (failure) {
            if (!current(serial)) return;
            const id = session?.id;
            if (id && failure.status === 409) {
                failed(failure, () => open({id}));
            } else if (failure.status >= 400 && failure.status < 500) {
                failed(failure, null);
            } else {
                // Reenvia exatamente a mesma operação após perder a confirmação HTTP.
                failed(failure, () => dispatch(body, onSuccess), 'Tentar novamente');
            }
        } finally {
            if (current(serial)) {
                busy = false;
                sync();
                if (!retry) schedule(serial);
            }
        }
    }

    function send(action) {
        if (!session || busy || listening || retry || recorder.active(session)) return;
        const body = {action, id:session.id, revision:session.revision, client_id:clientId()};
        if (action === 'send') {
            body.text = field.value.trim();
            if (running() || !body.text) return;
            if (voice) body.voice = true;
        }
        if (action === 'delete' && !window.confirm('Excluir este diálogo? As memórias salvas serão preservadas.')) return;
        if (action === 'undo' && !window.confirm('Desfazer a última alteração desta sessão e registrar uma nova versão?')) return;
        void dispatch(body, data => {
            if (data.deleted) {
                drafts.delete(body.id);
                field.value = '';
                void recent();
                onChange();
                return;
            }
            if (action === 'send') {
                field.value = '';
                voice = false;
                drafts.delete(body.id);
            }
            show(data);
            if (['approve', 'reject', 'undo'].includes(action) || (data.can_undo && !running())) onChange();
            if (!running()) field.focus({preventScroll:true});
        });
    }

    async function recent() {
        reset();
        find('[data-scope]').textContent = 'Conversas recentes';
        timeline.replaceChildren();
        const query = new URLSearchParams(binding);
        await dispatch(sessionPath + (query.size ? '?' + query : ''), data => {
            timeline.append(node('h3', 'Conversas dos últimos 30 dias'));
            if (!data.sessions.length) timeline.append(node('p', 'Você ainda não tem conversas neste escopo.'));
            const links = node('div', null, 'ma-links');
            links.append(...sessionLinks(data.sessions, id => open({id})));
            timeline.append(links);
        });
    }

    function layout() {
        const dock = inChat && host.clientWidth >= 1060 && !host.hasAttribute('data-chat-files-open') && !expanded;
        if (dialog.open && dialog.hasAttribute('data-docked') === dock) return;
        const focused = dialog.contains(document.activeElement) && document.activeElement;
        if (dialog.open) dialog.close();
        dialog.toggleAttribute('data-docked', dock);
        if (dock) dialog.show();
        else dialog.showModal();
        if (focused) focused.focus({preventScroll:true});
    }

    function close(back = true) {
        if (!dialog.open) return;
        reset();
        dialog.close();
        timeline.replaceChildren();
        if (back && historyKey && history.state?.memoryAssistant === historyKey) history.back();
        historyKey = null;
        if (trigger?.isConnected) trigger.focus({preventScroll:true});
        onClose();
    }

    async function open(options = {}, origin, accepted) {
        if (busy) return;
        const opening = !dialog.open;
        if (opening) {
            trigger = origin || document.activeElement;
            expanded = false;
            expand.setAttribute('aria-label', 'Expandir');
            expand.title = 'Expandir';
            dialog.removeAttribute('data-expanded');
            if (inChat && host.clientWidth < 1060) {
                historyKey = clientId();
                history.pushState({...history.state, memoryAssistant:historyKey}, '');
            }
            binding = options.conversation ? {conversation:options.conversation} : options.project ? {project:options.project} : {};
            layout();
        }
        if (options.recent) return recent();
        reset();
        timeline.replaceChildren(node('p', options.analysis ? 'Preparando a análise…' : 'Abrindo diálogo…', 'ma-intro'));
        find('[data-scope]').textContent = '';
        const body = options.id ? sessionPath + '?id=' + encodeURIComponent(options.id)
            : {action:'open', client_id:clientId(), ...options};
        await dispatch(body, data => {
            show(data);
            if (data.conversation) binding = {conversation:data.conversation};
            else binding = data.project ? {project:data.project} : {};
            accepted?.();
        });
        if (dialog.open && session && !busy) field.focus({preventScroll:true});
    }

    find('[data-new]').onclick = () => open(binding);
    find('[data-sessions]').onclick = recent;
    find('[data-cancel]').onclick = () => send('cancel');
    find('[data-remove]').onclick = () => send('delete');
    find('[data-close]').onclick = () => close();
    refresh.onclick = () => retry?.();
    expand.onclick = () => {
        expanded = !expanded;
        dialog.toggleAttribute('data-expanded', expanded);
        expand.title = expanded ? 'Reduzir' : 'Expandir';
        expand.setAttribute('aria-label', expand.title);
        layout();
    };
    form.onsubmit = event => {
        event.preventDefault();
        send('send');
    };
    field.oninput = () => {
        if (!field.value) voice = false;
        sync();
    };
    field.onkeydown = event => {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            send('send');
        }
    };
    dialog.oncancel = event => { event.preventDefault(); close(); };
    dialog.onkeydown = event => {
        if (event.key === 'Escape' && !event.isComposing) {
            event.preventDefault();
            close();
        }
    };
    const observer = new ResizeObserver(() => {
        if (!dialog.open) return;
        if (host.isConnected && host.clientWidth) layout();
        else close(false);
    });
    if (inChat) observer.observe(host);
    function back(event) {
        if (historyKey && historyKey !== event.state?.memoryAssistant) close(false);
    }
    window.addEventListener('popstate', back);
    return { open, close, get visible() { return dialog.open; }, dispose() {
        close(false);
        observer.disconnect();
        window.removeEventListener('popstate', back);
        dialog.remove();
    }};
}
