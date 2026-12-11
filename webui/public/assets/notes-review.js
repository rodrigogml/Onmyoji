import { createFileDiff } from './file-diff.js';
import { button, dialog, element } from './skills-editor-dom.js';
import { ensureSkillsDiffStyle } from './skills-diff-style.js';

function sameBlock(before, after) {
    return before && ['base', 'current', 'proposed', 'state'].every((field) => before[field] === after[field]);
}

export async function reviewNoteProposal(root, request, proposal) {
    await ensureSkillsDiffStyle(root);
    if (!root.isConnected) return null;
    const read = () => request('review', { proposal });
    let view = await read();
    let index = 0;
    const decisions = new Map();
    const panel = element('div', 'notes-review');
    const overview = element('p', 'notes-path');
    overview.setAttribute('role', 'status');
    const navigation = element('div', 'notes-actions');
    const prev = button('Trecho anterior', () => { index -= 1; draw(); });
    const next = button('Próximo trecho', () => { index += 1; draw(); });
    const content = element('div', 'notes-review-content');
    navigation.append(prev, next);
    panel.append(overview, navigation, content);

    function renderProgress() {
        const included = view.blocks.filter(({ state }) => state === 'already_applied').length;
        overview.textContent = `Base na versão ${view.base_version} · Vigente na versão ${view.version} · Trecho ${index + 1} de ${view.blocks.length} · ${decisions.size + included} com decisão`;
    }

    function draw() {
        renderProgress();
        prev.disabled = index === 0;
        next.disabled = index + 1 >= view.blocks.length;
        const block = view.blocks[index];
        content.replaceChildren();
        if (!block) return;
        const diff = createFileDiff({ original: block.current, proposed: block.proposed, left: 'Vigente', right: 'Proposta' });
        diff.root.classList.add('notes-review-diff');
        const conflicting = block.state === 'conflict';
        if (conflicting) {
            const explanation = element('p', 'notes-review-conflict', 'O texto vigente e a proposta mudaram este trecho.');
            explanation.setAttribute('role', 'status');
            const base = element('details', 'notes-review-base');
            base.open = true;
            base.append(element('summary', '', 'Versão-base'), element('pre', '', block.base || 'Trecho vazio'));
            content.append(explanation, base);
        }
        content.append(diff.root);
        if (block.state === 'already_applied') {
            content.append(element('p', 'notes-path', 'O texto proposto já está na nota. Confirme para concluir este trecho.'));
            return;
        }

        const controls = element('div', 'notes-actions');
        const manual = element('div', 'notes-review-manual');
        const textarea = element('textarea');
        textarea.rows = 5;
        const label = element('label', 'form-field', 'Texto do trecho');
        label.append(textarea);
        const draft = decisions.get(block.id);
        textarea.value = draft?.body ?? block.current;
        const useProposal = button('Copiar proposta para a resolução', () => {
            textarea.value = block.proposed;
            setManual();
            textarea.focus();
        });
        textarea.addEventListener('input', setManual);
        function setManual() {
            decisions.set(block.id, { id: block.id, action: 'edit', body: textarea.value });
            renderProgress();
        }
        manual.append(label, useProposal);
        const actions = [
            ['accept', 'Aceitar proposta'],
            ['keep', 'Manter texto vigente'],
            ['edit', 'Editar resultado'],
            ['pending', 'Deixar pendente'],
        ];
        const buttons = new Map();
        for (const [decision, text] of actions) {
            if (conflicting && decision === 'accept') continue;
            const control = button(text, () => {
                if (decision === 'pending') decisions.delete(block.id);
                else if (decision === 'edit') setManual();
                else decisions.set(block.id, { id: block.id, action: decision });
                sync();
                if (decision === 'edit') textarea.focus();
            });
            buttons.set(decision, control);
            controls.append(control);
        }
        function sync() {
            const decision = decisions.get(block.id)?.action ?? 'pending';
            manual.hidden = decision !== 'edit';
            for (const [key, control] of buttons) control.setAttribute('aria-pressed', String(key === decision));
            renderProgress();
        }
        content.append(controls, manual);
        sync();
    }

    draw();
    return dialog(root, { title: 'Revisar proposta', body: panel, confirm: 'Aplicar decisões',
        keyboardAware: true, className: 'skills-diff-dialog notes-review-dialog',
        submit: async () => {
            try {
                return await request('apply-review', { proposal, revision: view.revision, note_revision: view.note_revision,
                    decisions: [...decisions.values()] }, true);
            } catch (error) {
                if (error.code !== 'conflict') throw error;
                const refreshed = await read();
                const previousBlocks = new Map(view.blocks.map((block) => [block.id, block]));
                const active = view.blocks[index]?.id;
                for (const [id] of decisions) {
                    if (!sameBlock(previousBlocks.get(id), refreshed.blocks.find((block) => block.id === id))) decisions.delete(id);
                }
                view = refreshed;
                index = Math.max(0, view.blocks.findIndex((block) => block.id === active));
                draw();
                throw new Error('A nota ou a proposta mudou. As escolhas dos trechos iguais foram mantidas. Confira os trechos atualizados.');
            }
        } });
}
