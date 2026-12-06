import { showChatFeedback } from './chat-notifications.js';
import { discardShare, loadShare } from './chat-shared-content.js';

const messages = new Map([
    ['empty', 'O aplicativo de origem não entregou arquivos, texto ou link.'],
    ['limit', 'O compartilhamento excede o limite de texto ou de arquivos por mensagem.'],
    ['unavailable', 'O navegador não conseguiu receber este compartilhamento. Tente compartilhar novamente.'],
]);

export function bindChatSharePicker(chat, { draftFor, draftReady, projectChoices, showList, openDraft, addShare }) {
    const panel = chat.querySelector('[data-chat-share]');
    const text = panel.querySelector('[data-chat-share-text]');
    const files = panel.querySelector('[data-chat-share-files]');
    const prompt = panel.querySelector('[data-chat-share-prompt]');
    const feedback = panel.querySelector('[data-chat-share-feedback]');
    const create = panel.querySelector('[data-chat-share-new]');
    const dismiss = panel.querySelector('[data-chat-share-dismiss]');
    const project = panel.querySelector('[data-chat-share-project]');
    const projectControl = panel.querySelector('[data-chat-share-project-control]');
    const token = new URL(location.href).searchParams.get('share');
    let share;
    let busy = false;

    function clear() {
        share = undefined;
        panel.hidden = true;
        text.replaceChildren();
        files.replaceChildren();
        const url = new URL(location.href);
        if (url.searchParams.get('share') === token) {
            url.searchParams.delete('share');
            history.replaceState(history.state, '', url);
        }
    }

    function setBusy(value) {
        busy = value;
        create.disabled = value;
        dismiss.disabled = value;
        project.disabled = value;
        if (value) panel.setAttribute('aria-busy', 'true');
        else panel.removeAttribute('aria-busy');
    }

    function sync() {
        if (!share) return;
        const draft = draftFor(project.value);
        const hasDraft = Boolean(draft.draft.trim() || draft.attachmentDraft.length);
        const label = hasDraft ? 'Adicionar ao rascunho de nova conversa' : 'Nova conversa';
        if (create.textContent !== label) create.textContent = label;
    }

    async function loadSelectedDraft() {
        await draftReady(draftFor(project.value));
        sync();
    }

    async function choose(thread) {
        if (!share || busy) return;
        setBusy(true);
        showChatFeedback(feedback);
        try {
            const result = await addShare(thread, token, share.files.length > 0);
            if (result.warning) {
                showChatFeedback(feedback, result.warning, 'warning');
            } else if (result.unavailable) {
                share = undefined;
                projectControl.hidden = create.hidden = prompt.hidden = true;
                showChatFeedback(feedback, 'Este compartilhamento já foi usado ou expirou.', 'warning');
            } else {
                clear();
                openDraft(thread);
            }
        } finally {
            setBusy(false);
        }
    }

    create.addEventListener('click', () => { void choose(draftFor(project.value)); });
    project.addEventListener('change', () => { void loadSelectedDraft(); });
    dismiss.addEventListener('click', async () => {
        setBusy(true);
        try {
            if (share) await discardShare(token);
            clear();
            chat.querySelector('[data-chat-new]:not([hidden])')?.focus({ preventScroll: true });
        } catch {
            showChatFeedback(feedback, 'Não foi possível descartar o compartilhamento. Tente novamente.', 'error');
        } finally {
            setBusy(false);
        }
    });

    async function show() {
        if (!token) return;
        let failure = messages.get(token);
        if (!failure && !/^[a-f0-9-]{36}$/.test(token)) return;
        if (!failure) {
            try {
                share = await loadShare(token);
                if (!share) failure = 'Este compartilhamento já foi usado ou expirou.';
            } catch {
                failure = messages.get('unavailable');
            }
        }
        if (!chat.isConnected) return;
        panel.hidden = false;
        if (share) {
            setBusy(true);
            text.textContent = share.text;
            text.hidden = !share.text;
            for (const file of share.files) {
                const item = document.createElement('li');
                item.textContent = file.name;
                files.append(item);
            }
            files.hidden = !share.files.length;
            prompt.hidden = create.hidden = false;
            dismiss.textContent = 'Descartar';
            const { options, selected } = await projectChoices();
            project.replaceChildren(...options.map(({ text, value }) => new Option(text, value)));
            project.value = selected;
            projectControl.hidden = options.length < 2;
            await loadSelectedDraft();
            setBusy(false);
        }
        showChatFeedback(feedback, failure, 'warning');
        showList();
        (share ? create : dismiss).focus({ preventScroll: true });
    }

    return { show, sync, choose, isSelecting: () => Boolean(share) };
}
