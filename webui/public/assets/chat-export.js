import { notifyChat } from './chat-notifications.js';
import { specialistLabel } from './chat-specialists.js';
import { fieldValue, interactionLabels } from './chat-specialist-interactions.js';
import { nativeAvailable, exportMarkdown } from './native-bridge.js';

const turnFailures = new Map(Object.entries({
    credits_exhausted: ['Créditos do Codex esgotados',
        'O workspace ficou sem créditos. Adicione créditos ao workspace para voltar a executar mensagens.'],
    usage_limit_exceeded: ['Limite de uso do Codex atingido',
        'O Codex bloqueou a execução pelo limite de uso do workspace. Confira os créditos e os limites antes de tentar novamente.'],
    rate_limit_exceeded: ['Limite de requisições do Codex atingido',
        'O Codex recebeu mais requisições do que pode aceitar agora. Aguarde um pouco antes de tentar novamente.'],
    spend_limit_exceeded: ['Limite de gastos atingido',
        'O Codex recusou a execução por um limite de gastos da conta ou do projeto. Confira esse limite antes de tentar novamente.'],
    context_window_exceeded: ['Limite de contexto atingido',
        'A conversa excedeu o contexto aceito pelo modelo. Abra uma nova conversa com um resumo do que precisa continuar.'],
    session_budget_exceeded: ['Orçamento da sessão atingido',
        'O Codex parou ao atingir o orçamento desta sessão. Confira os limites configurados antes de retomar.'],
    server_overloaded: ['Codex temporariamente sobrecarregado',
        'O Codex estava com demanda acima da sua capacidade. Aguarde um pouco e confira o histórico antes de tentar novamente.'],
    turn_timed_out: ['Tempo limite da execução atingido',
        'A execução foi interrompida ao atingir o tempo máximo de um turno. Confira o que foi produzido antes de retomar.'],
    gateway_stopped: ['Execução interrompida pelo Gateway',
        'O Gateway encerrou durante a execução. Confira o que foi concluído antes de retomar.'],
    turn_interrupted: ['Execução interrompida',
        'O turno parou antes de concluir. Confira o que foi produzido antes de retomar.'],
    input_not_sent: ['Mensagem não enviada',
        'A mensagem não chegou a iniciar uma execução. Tente novamente ou use a mensagem como rascunho para editá-la.'],
    empty_result: ['O Codex terminou sem uma resposta',
        'O turno foi concluído sem uma resposta para exibir. Confira o Log do Trabalho, se disponível, antes de retomar.'],
    outcome_unknown: ['Resultado da execução incerto',
        'O Gateway ainda não conseguiu confirmar como a execução terminou. Use Tentar novamente para consultar o Codex.'],
    turn_failed: ['A execução falhou',
        'O histórico registrou uma falha genérica. Confira o que foi produzido antes de tentar novamente.'],
}));

export function turnFailure(message) {
    if (message.role !== 'user' || message.failure_code === 'cancelled') return null;
    if (message.state === 'uncertain') return turnFailures.get('outcome_unknown');
    if (message.state === 'interrupted') return turnFailures.get(message.failure_code) ?? turnFailures.get('turn_interrupted');
    if (message.state === 'failed') return turnFailures.get(message.failure_code) ?? turnFailures.get('turn_failed');
    return null;
}

const activityLabels = { commentary: 'Comentário', reasoning_summary: 'Resumo do raciocínio', execution: 'Log do Trabalho' };
const stepLabels = { pending: 'Pendente', inProgress: 'Em andamento', completed: 'Concluído' };
const fileLabels = { added: 'Adicionado', modified: 'Modificado', deleted: 'Excluído', renamed: 'Renomeado' };
const blockLabels = { file: 'Arquivo', image: 'Imagem', image_edit: 'Imagem', audio: 'Áudio', voice: 'Áudio', sticker: 'Figurinha' };
const timeFormat = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'medium' });

function inline(value) {
    return String(value ?? '').replace(/\s+/g, ' ').trim().replace(/[\\`*_\[\]<>#|]/g, '\\$&');
}

function codeFence(text) {
    let length = 3;
    for (const [run] of text.matchAll(/~+/g)) length = Math.max(length, run.length + 1);
    return '~'.repeat(length);
}

function timestamp(value) {
    return Number.isFinite(value) ? timeFormat.format(new Date(value * 1000)) : inline(value);
}

function checkCursor(cursor, before) {
    if (!Number.isSafeInteger(cursor) || cursor <= 0 || (before !== null && cursor >= before)) {
        throw new Error('O histórico retornou um cursor inválido.');
    }
}

export async function readConversationForExport(endpoint, request) {
    const pages = [];
    let title;
    let protection;
    let before = null;
    do {
        const query = '?export=1' + (before === null ? '' : `&before=${before}`);
        const page = await request(endpoint + query);
        if (!Array.isArray(page.messages) || typeof page.conversation?.title !== 'string') {
            throw new Error('O histórico da conversa está indisponível.');
        }
        title ??= page.conversation.title;
        protection ??= page.interaction_protection;
        if (page.interaction_protection !== protection) throw new Error('A proteção mudou durante a exportação.');
        pages.push(page.messages);
        const previous = page.previous_cursor;
        if (previous !== null) checkCursor(previous, before);
        before = previous;
    } while (before !== null);

    const messages = pages.reverse().flat();
    const pending = new Map();
    for (const message of messages) {
        if (message.role === 'specialist_interaction') {
            const item = message.interaction;
            if (!item?.call_id || !item.payload || item.protection !== protection) {
                throw new Error('Não foi possível ler a interação completa.');
            }
            if (item.phase === 'request' && !pending.has(item.call_id)) pending.set(item.call_id, message);
            else if (item.phase !== 'response' || !pending.delete(item.call_id)) {
                throw new Error('Os registros da chamada são inconsistentes.');
            }
        }
        if (!message.activity_before) continue;
        const activityPages = [message.activity ?? []];
        let cursor = message.activity_before;
        checkCursor(cursor, null);
        while (cursor !== null) {
            const page = (await request(`${endpoint}/${encodeURIComponent(message.id)}?export=1&activity_before=${cursor}`)).message;
            if (!page || page.id !== message.id) throw new Error('A atividade da conversa está indisponível.');
            activityPages.push(page.activity ?? []);
            const previous = page.activity_before ?? null;
            if (previous !== null) checkCursor(previous, cursor);
            cursor = previous;
        }
        message.activity = activityPages.reverse().flat();
    }
    for (const message of pending.values()) message.unanswered = true;
    return { title, messages };
}

// O Markdown usa os nomes originais. O estado dos grupos recolhidos existe só na tela.
function interactionFields(data, indent = '') {
    const list = Array.isArray(data);
    const entries = Object.entries(data);
    if (!entries.length) return fieldValue(data);
    return entries.map(([key, value], index) => {
        const marker = list ? (index + 1) + '. ' : '- ';
        const label = list ? '' : '**' + inline(key || '""') + '**:';
        const start = indent + marker + label;
        const nested = indent + ' '.repeat(marker.length);
        if (value && typeof value === 'object' && Object.keys(value).length) {
            return start + '\n' + interactionFields(value, nested);
        }
        const text = fieldValue(value);
        if (/[\r\n\t]| {2}/.test(text) || text.trim() !== text) {
            const fence = codeFence(text);
            return [start, nested + fence, text.split('\n').map(line => nested + line).join('\n'), nested + fence].join('\n');
        }
        return start + (label ? ' ' : '') + inline(text);
    }).join('\n');
}

function formatBlock(block, files) {
    if (block.type === 'markdown' || block.type === 'text' && !block.id) return block.text;
    if (block.type === 'text' || block.type === 'notice') return block.text.split('\n').map(inline).join('\n');
    if (block.type === 'table' || block.type === 'grid') {
        const row = cells => '| ' + cells.map(inline).join(' | ') + ' |';
        const values = block.rows.map(values => [...values]);
        for (const change of block.accepted_changes ?? []) values[change.row][change.column] = change.value;
        return [inline(block.caption), row(block.columns), row(block.columns.map(() => '---')), ...values.map(row)]
            .filter(Boolean).join('\n');
    }
    if (block.type === 'question') {
        return [inline(block.question), ...block.options.map(option => '- ' + inline(option.label)),
            block.cancelled ? 'Pedido cancelado.' : block.answered ? 'Resposta enviada.' : ''].filter(Boolean).join('\n');
    }
    if (block.type === 'chart') {
        return [inline(block.caption), ...block.values.map(item =>
            '- ' + inline(item.label) + ' · ' + inline(item.value) + ' ' + inline(block.unit))].filter(Boolean).join('\n');
    }
    if (['html', 'svg', 'mermaid'].includes(block.type)) {
        const fence = codeFence(block.source);
        const format = block.type === 'svg' ? 'xml' : block.type;
        return [inline(block.caption || block.description), '', fence + format, block.source, fence].join('\n');
    }
    if (block.type === 'miniapp') return inline(block.title);
    const file = files.get(block.attachment_id);
    const label = blockLabels[block.type] ?? 'Anexo';
    return file ? `- ${label} ${inline(file.name)}${block.caption ? ` · ${inline(block.caption)}` : ''}` : inline(block.caption);
}

function formatMessage(message, agent, showGlobal) {
    const { role, created_at: created, attachments = [], blocks = [], activity = [], turn_details: details } = message;
    const time = timestamp(created);
    if (role === 'specialist_interaction') {
        const {sender, recipient, work, state} = interactionLabels(message.interaction, agent, showGlobal);
        const sections = ['## ' + inline(sender + ' → ' + recipient) + (time ? ' · ' + time : ''),
            '### ' + inline(work) + ' · ' + inline(state), interactionFields(message.interaction.payload)];
        if (message.unanswered) sections.push('**Sem resposta registrada.**');
        return sections.join('\n\n');
    }
    const author = message.specialist ? specialistLabel(message.specialist, showGlobal) : agent;
    const sender = role === 'model_change' ? 'Preferências de execução' : role === 'assistant' ? author
        : message.specialist ? 'Você → ' + author : 'Você';
    const sections = [`## ${inline(sender)}${time ? ` · ${time}` : ''}`];
    const files = new Map(attachments.map(file => [file.id, file]));
    if (blocks.length) sections.push(...blocks.map(block => formatBlock(block, files)).filter(Boolean));
    else if (message.text) sections.push(message.text);

    const included = new Set(blocks.map(block => block.attachment_id));
    const remainingFiles = attachments.filter(file => !included.has(file.id));
    if (remainingFiles.length) sections.push('### Anexos', remainingFiles.map(file => `- ${inline(file.name)}`).join('\n'));
    for (const item of activity) {
        const label = activityLabels[item.kind];
        if (!label) continue;
        const time = timestamp(item.updated_at);
        sections.push(`### ${label} · ${inline(author)}${time ? ` · ${time}` : ''}`, item.text);
    }
    if (details?.plan?.steps?.length) {
        const { explanation, steps } = details.plan;
        sections.push('### Plano de trabalho');
        if (explanation) sections.push(explanation);
        sections.push(steps.map(step => `- ${stepLabels[step.status] ?? 'Pendente'} · ${inline(step.step)}`).join('\n'));
    }
    if (details?.files?.length) {
        sections.push('### Arquivos alterados', details.files.map(file => {
            const path = inline(file.path);
            const label = fileLabels[file.kind] ?? 'Alterado';
            return `- ${label} · ${file.previous_path ? `${inline(file.previous_path)} → ` : ''}${path} (+${file.added ?? 0}, −${file.removed ?? 0})`;
        }).join('\n'));
    }
    const failure = turnFailure(message);
    if (failure) sections.push(`### ${failure[0]}`, failure[1]);
    if (message.failure_code === 'cancelled' || message.state === 'cancelled') sections.push('**Execução cancelada.**');
    if (message.voice_state === 'unavailable') sections.push('**Áudio indisponível.**');
    return sections.join('\n\n');
}

export function readDemoConversationForExport(title, history) {
    const messages = [...history.querySelectorAll('.chat-message')].map(node => {
        const body = node.querySelector('.chat-message-body');
        const pieces = [...body.children].filter(child => !child.matches('[data-chat-message-files], .chat-file-card'));
        return {
            role: node.matches('.chat-message-assistant') ? 'assistant' : 'user',
            created_at: node.querySelector('time')?.textContent,
            text: pieces.map(child => child.innerText).join('\n\n'),
            attachments: [...body.querySelectorAll('.chat-file-name, [data-chat-message-files] .chat-message-file')]
                .map(file => ({ name: file.textContent })),
        };
    });
    return { title, messages };
}

export function bindConversationExport(chat, openConversation) {
    const command = chat.querySelector('[data-chat-export]');
    const label = command.querySelector('span');
    const normalLabel = label.textContent;
    const trigger = chat.querySelector('[data-chat-conversation-menu]');
    return async () => {
        if (command.disabled) return;
        command.disabled = true;
        command.setAttribute('aria-busy', 'true');
        label.textContent = 'Exportando…';
        try {
            const conversation = await openConversation();
            if (!conversation) return;
            const { title, messages } = conversation;
            const showGlobal = messages.some(message => message.specialist?.specialist_project_id
                || message.interaction?.specialist?.specialist_project_id || message.interaction?.caller?.specialist_project_id);
            const lines = [`# ${inline(title) || 'Conversa'}`, ...messages.map(message => formatMessage(message, chat.dataset.chatAgent || 'Agente', showGlobal))];
            const documentBlob = new Blob([lines.join('\n\n') + '\n'], { type: 'text/markdown;charset=utf-8' });
            const download = document.createElement('a');
            const name = title.replace(/[\\/:*?"<>|\x00-\x1f]/g, ' ').trim().slice(0, 100).replace(/[. ]+$/g, '');
            download.download = name ? `Conversa - ${name}.md` : 'Conversa.md';
            if (nativeAvailable('downloads')) {
                await exportMarkdown(download.download, documentBlob);
                return;
            }
            const documentUrl = URL.createObjectURL(documentBlob);
            download.href = documentUrl;
            document.body.append(download);
            download.click();
            download.remove();
            setTimeout(() => URL.revokeObjectURL(documentUrl), 60000);
        } catch {
            notifyChat(trigger, { kind: 'error', text: 'Não foi possível exportar a conversa. Tente novamente.' }, { key: 'chat-export' });
        } finally {
            command.disabled = false;
            command.removeAttribute('aria-busy');
            label.textContent = normalLabel;
        }
    };
}
