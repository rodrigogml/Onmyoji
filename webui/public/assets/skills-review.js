import { button, dialog, element, leafName } from './skills-editor-dom.js';
import { editorIcon } from './skills-editor-tools.js';
import { composeDiff, createFileDiff, diffLines } from './file-diff.js';

function action(label, icon, handler, options) {
    const control = button(label, handler, options);
    if (icon) control.prepend(editorIcon(icon));
    return control;
}

export function mountReview({ root, request, onReturn, onChange = () => {}, notify = () => {} }) {
    let target;
    let view;
    let decisions = {};
    let originalLines;
    let proposalLines;
    let composedText;
    let manualResult = null;
    let position = { index: 0, full: false };
    let showResult = false;
    let busy = false;
    let failure = '';
    let closed = false;
    let session = 0;
    let comparison;
    let controls;

    root.classList.add('skills-review');
    root.setAttribute('role', 'region');
    root.setAttribute('aria-label', 'Revisão de proposta');

    function parameters(extra) {
        const ids = view ? { reviewId: view.review_id, revision: view.revision } : {};
        return { ...target, ...ids, ...extra };
    }

    function composed() {
        composedText ??= composeDiff(originalLines, proposalLines, view?.chunks ?? [], decisions);
        return composedText;
    }

    function result() {
        return manualResult ?? composed();
    }

    function isDirty() {
        return Boolean(view?.chunks && (
            view.chunks.some((chunk) => decisions[chunk.id] !== chunk.decision) || result() !== view.result
        ));
    }

    function adopt(next) {
        view = next;
        originalLines = diffLines(view.original ?? '');
        proposalLines = diffLines(view.proposed ?? '');
        decisions = Object.fromEntries((view.chunks ?? []).map((chunk) => [chunk.id, chunk.decision]));
        composedText = undefined;
        manualResult = view.chunks && view.result !== composed() ? view.result : null;
    }

    function render() {
        if (closed || !target) return;
        comparison = undefined;
        controls = undefined;
        const contents = element('div', 'skills-review-content');
        const header = element('header', 'skills-review-header');
        const back = action('Voltar ao arquivo', 'arrow-left', onReturn, { className: 'skills-review-back' });
        const heading = element('h3', '', 'Revisar proposta');
        heading.tabIndex = -1;
        const names = element('div', 'skills-review-names');
        for (const [label, path] of [['Original', target.path], ['Proposta', target.proposal]]) {
            const name = element('span', '');
            const file = element('code', '', leafName(path));
            file.title = path;
            name.append(element('span', '', label), file);
            names.append(name);
        }
        header.append(back, heading, names);
        contents.append(header);
        if (failure) {
            const issue = element('p', 'skills-review-error', failure);
            issue.setAttribute('role', 'alert');
            contents.append(issue);
        }
        if (!view) {
            if (!failure) {
                const loading = element('p', 'skills-review-message', 'Carregando comparação…');
                loading.setAttribute('role', 'status');
                contents.append(loading);
            } else {
                contents.append(action('Tentar abrir revisão', 'refresh', () => open(target)));
            }
        } else if (view.status === 'applied') {
            renderReceipt(contents);
        } else {
            renderWorkspace(contents);
        }
        root.replaceChildren(contents);
        updateControls();
        setBusyState();
    }

    function renderReceipt(container) {
        const { receipt } = view;
        const status = element('p', 'skills-review-message', receipt.disposition === 'discarded'
            ? 'Proposta descartada. O arquivo original foi mantido.'
            : receipt.proposed_removed ? 'O resultado foi gravado no arquivo original e a proposta foi removida.'
                : 'O resultado foi gravado no arquivo original.');
        status.setAttribute('role', 'status');
        container.append(status);
        if (receipt.cleanup_warning) {
            const changed = receipt.cleanup_code === 'proposal_changed';
            container.append(element('p', 'skills-review-warning', changed
                ? 'A proposta mudou no disco e foi preservada.'
                : 'A proposta continua no disco. Sua remoção está pendente.'));
            const actions = element('div', 'skills-review-actions');
            if (!changed) actions.append(action('Tentar remover proposta', 'refresh', () => perform(() => finalize('review-cleanup'))));
            actions.append(action('Revisar arquivo atual', 'file', restartReview));
            container.append(actions);
        }
    }

    function renderWorkspace(container) {
        const editing = view.status === 'editing';
        const toolbar = element('div', 'skills-review-toolbar');
        const modes = element('div', 'skills-review-modes');
        modes.setAttribute('role', 'group');
        modes.setAttribute('aria-label', 'Área de trabalho da revisão');
        function mode(label, icon, displaysResult) {
            const item = action(label, icon, () => {
                showResult = displaysResult;
                render();
                root.querySelector('[data-review-mode][aria-pressed=true]')?.focus();
            });
            item.dataset.reviewMode = '';
            item.setAttribute('aria-pressed', String(showResult === displaysResult));
            return item;
        }
        modes.append(mode('Comparação', null, false), mode('Resultado', 'file', true));
        const progress = element('p', 'skills-review-progress');
        progress.setAttribute('role', 'status');
        toolbar.append(modes, progress);
        container.append(toolbar);

        const main = element('div', 'skills-review-main');
        if (!editing) {
            main.append(element('p', 'skills-review-warning',
                'O original ou a proposta mudou no disco. Baixe seu rascunho antes de abrir uma nova revisão.'));
        }
        if (showResult) {
            const input = element('textarea', 'skills-review-result-input');
            input.setAttribute('aria-label', 'Resultado da revisão');
            input.spellcheck = false;
            input.rows = 12;
            input.readOnly = !editing;
            input.value = result();
            input.addEventListener('input', () => {
                manualResult = input.value === composed() ? null : input.value;
                updateControls();
            });
            main.append(input);
        } else {
            comparison = createFileDiff({
                original: view.original, proposed: view.proposed, chunks: view.chunks,
                ...position,
                onPosition: (next) => { position = next; },
                renderChoices: editing ? renderChoices : undefined,
            });
            main.append(comparison.root);
        }

        const footer = element('footer', 'skills-review-footer');
        const tools = element('div', 'skills-review-actions');
        const status = element('p', 'skills-review-draft-status');
        status.setAttribute('role', 'status');
        tools.append(action('Baixar resultado', 'download', downloadDraft, { className: 'skills-review-download' }), status);
        const writes = element('div', 'skills-review-actions skills-review-write-actions');
        let save, finish, keepPending, revert;
        if (editing) {
            keepPending = action('Manter originais pendentes', null, () => {
                for (const chunk of view.chunks) if (decisions[chunk.id] === 'pending') decisions[chunk.id] = 'rejected';
                comparison?.updateChoices();
                updateControls();
                if (keepPending.closest('details')?.open) keepPending.closest('details').open = false;
                finish.focus();
            });
            revert = action('Retomar escolhas por bloco', null, resetManualResult);
            const extras = element('details', 'skills-review-extras');
            const summary = element('summary', '', 'Mais ações');
            const extraActions = element('div', 'skills-review-extra-actions');
            extraActions.append(keepPending, action('Descartar proposta', 'trash', confirmDiscard, { className: 'skills-danger-button' }));
            if (failure) extraActions.append(action('Atualizar revisão', 'refresh', refreshReview));
            extras.append(summary, extraActions);
            tools.append(revert, extras);
            save = action('Salvar alterações', 'save', () => perform(() => confirmWrite(false)));
            finish = action('Concluir proposta', 'check', () => perform(() => confirmWrite(true)), { primary: true });
            writes.append(save, finish);
        } else {
            writes.append(action('Iniciar nova revisão', 'refresh', restartReview, { primary: true }));
        }
        footer.append(tools, writes);
        container.append(main, footer);
        controls = { progress, status, save, finish, keepPending, revert };
    }

    function renderChoices(chunk) {
        const group = element('div', 'skills-review-actions skills-review-choices');
        group.setAttribute('role', 'group');
        group.setAttribute('aria-label', 'Texto a usar no resultado');
        for (const [choice, label] of [['rejected', 'Usar original'], ['accepted', 'Usar proposta'], ['pending', 'Deixar pendente']]) {
            const control = action(label, decisions[chunk.id] === choice ? 'check' : null, () => {
                decisions[chunk.id] = choice;
                composedText = undefined;
                comparison.updateChoices();
                updateControls();
                root.querySelector('[data-choice=' + choice + ']')?.focus();
            });
            control.dataset.choice = choice;
            control.disabled = manualResult !== null;
            control.setAttribute('aria-pressed', String(decisions[chunk.id] === choice));
            group.append(control);
        }
        return group;
    }

    function updateControls() {
        if (!controls) return;
        const { progress, status, save, finish, keepPending, revert } = controls;
        const pending = Object.values(decisions).filter((value) => value === 'pending').length;
        const reviewed = view.chunks.length - pending;
        const total = view.chunks.length;
        progress.textContent = total ? reviewed + ' de ' + total + (total === 1 ? ' alteração revisada' : ' alterações revisadas') : 'Nenhuma diferença';
        if (!save) return;
        const dirty = isDirty();
        const hasCheckpoint = Boolean(view.saved_result_hash);
        const differs = dirty || (hasCheckpoint ? view.result_hash !== view.saved_result_hash : result() !== view.original);
        save.disabled = !differs;
        finish.disabled = pending > 0;
        finish.title = pending ? 'Revise os blocos pendentes para concluir' : '';
        keepPending.disabled = !pending;
        revert.hidden = manualResult === null;
        status.textContent = manualResult !== null ? 'Resultado editado manualmente'
            : dirty ? 'Alterações na revisão'
                : hasCheckpoint && !differs ? 'Original salvo · proposta mantida'
                    : pending ? pending + (pending === 1 ? ' alteração pendente' : ' alterações pendentes') : 'Resultado pronto para conferência';
    }

    async function resetManualResult() {
        if (manualResult !== null && !await dialog(root, {
            title: 'Retomar escolhas por bloco',
            description: 'O resultado será recomposto a partir das escolhas feitas no diff. Os ajustes manuais serão descartados.',
            confirm: 'Recompor resultado', danger: true, keyboardAware: true,
        })) return;
        manualResult = null;
        showResult = false;
        render();
        root.querySelector('[data-review-mode][aria-pressed=true]')?.focus();
    }

    function downloadDraft() {
        const blob = new Blob([result()], { type: 'text/markdown;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const link = element('a');
        link.href = url;
        link.download = leafName(target.path);
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 0);
    }

    function setBusyState() {
        root.setAttribute('aria-busy', String(busy));
        root.querySelectorAll('button, select, textarea').forEach((control) => {
            if (busy && !control.disabled) {
                control.disabled = true;
                control.dataset.reviewBusy = '';
            } else if (!busy && control.hasAttribute('data-review-busy')) {
                control.disabled = false;
                delete control.dataset.reviewBusy;
            }
        });
    }

    async function perform(operation) {
        if (busy || closed || !target) return;
        const operationSession = session;
        const focused = document.activeElement;
        const focusedLabel = focused?.textContent.trim();
        busy = true;
        failure = '';
        setBusyState();
        try {
            await operation();
        } catch (error) {
            if (session !== operationSession) return;
            failure = error?.message || 'Não foi possível concluir a operação. Seu rascunho foi preservado.';
            if (error?.status === 409 && view?.status === 'editing') {
                try {
                    const latest = await request('review-status', parameters());
                    if (session === operationSession && latest.status === 'conflict') view = { ...view, status: 'conflict' };
                } catch {
                    // Preserve the local result when the saved review cannot be read.
                }
            }
        } finally {
            if (session === operationSession) {
                busy = false;
                render();
                if (focused && !focused.isConnected) {
                    const replacement = [...root.querySelectorAll('button:not(:disabled)')]
                        .find((control) => control.textContent.trim() === focusedLabel);
                    (replacement ?? root.querySelector('.skills-review-header h3'))?.focus();
                }
            }
        }
    }

    async function saveDraft() {
        if (!isDirty()) return;
        const next = await request('review-save', parameters({ decisions, manualResult }));
        if (!closed) adopt(next);
    }

    async function refreshReview() {
        if (isDirty() && !await dialog(root, {
            title: 'Atualizar revisão', description: 'As alterações locais serão substituídas pela revisão salva.',
            confirm: 'Atualizar revisão', danger: true, keyboardAware: true,
        })) return;
        void perform(async () => {
            const latest = await request('review-status', parameters());
            if (!closed) adopt(latest);
        });
    }

    async function restartReview() {
        if (isDirty() && !await dialog(root, {
            title: 'Iniciar nova revisão', description: 'As alterações da revisão atual serão descartadas. Baixe o resultado para guardá-las.',
            confirm: 'Iniciar nova revisão', danger: true, keyboardAware: true,
        })) return;
        void perform(async () => {
            const next = await request('review-open', parameters({ restart: true }));
            if (closed) return;
            position = { index: 0, full: false };
            showResult = false;
            adopt(next);
        });
    }

    async function confirmWrite(conclude) {
        await saveDraft();
        if (closed || view.status !== 'editing' || (conclude && view.pending)) return;
        const preview = await request('review-preview', parameters());
        if (closed) return;
        if (preview.revision !== view.revision || preview.result_hash !== view.result_hash) {
            throw new Error('O resultado mudou. Confira a revisão salva.');
        }
        const comparison = createFileDiff({
            original: preview.original ?? view.original, proposed: view.result, chunks: preview.chunks,
            left: 'Versão gravada', right: 'Resultado',
        });
        comparison.root.classList.add('skills-review-confirmation');
        const title = conclude ? 'Concluir proposta' : 'Salvar alterações';
        const approved = await dialog(root, {
            title,
            description: conclude ? 'O resultado será gravado no arquivo original e o arquivo da proposta será removido.'
                : 'O resultado será gravado no arquivo original. A proposta continua disponível para revisão.',
            body: comparison.root,
            confirm: conclude ? 'Concluir proposta' : 'Confirmar e salvar alterações',
            keyboardAware: true,
        });
        if (approved && !closed) await finalize('review-apply', { finalize: conclude });
    }

    async function confirmDiscard() {
        if (!await dialog(root, {
            title: 'Descartar proposta',
            description: 'O arquivo da proposta será removido. O conteúdo atual do arquivo original será mantido.',
            confirm: 'Descartar proposta', danger: true, keyboardAware: true,
        })) return;
        void perform(() => finalize('review-discard'));
    }

    async function finalize(operation, extra) {
        const next = await request(operation, parameters({ confirmed: true, resultHash: view.result_hash, ...extra }));
        if (closed) return;
        adopt(next);
        if (next.receipt) {
            try {
                await onChange({ path: target.path, finalized: next.status === 'applied', proposalRemoved: next.receipt.proposed_removed });
            } catch {
                notify('Atualize a árvore para recarregar os arquivos.', 'warning');
            }
        }
    }

    async function open(selection) {
        if (closed) return;
        reset();
        target = { path: selection.path, proposal: selection.proposal };
        render();
        const currentSession = session;
        await perform(async () => {
            const data = await request('review-open', parameters());
            if (!closed && currentSession === session) adopt(data);
        });
        if (currentSession === session) root.querySelector('.skills-review-header h3')?.focus();
    }

    function reset() {
        session += 1;
        target = undefined;
        view = undefined;
        failure = '';
        busy = false;
        showResult = false;
        position = { index: 0, full: false };
        root.replaceChildren();
    }

    return {
        open, reset, isDirty,
        isBusy: () => busy,
        destroy() {
            closed = true;
            reset();
        },
    };
}
