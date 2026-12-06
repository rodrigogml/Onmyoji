import { showPortalNotification } from './portal-notifications.js';
import { dialog, element } from './skills-editor-dom.js';
import { showFileDiffDialog } from './file-diff.js';
import { editSkillMetadata, readSkillMetadata, skillMetadataHeader } from './skills-metadata.js';
import { applyDefinitionDraftEdits, applySourceEdits, changed, definitionDraft, definitionPath, skillRequester } from './skills-workspaces.js';

const fields = [['name', 'Nome'], ['description', 'Descrição']];
const post = { method: 'POST' };

function metadataList(current) {
    const list = element('dl', 'skills-metadata-list');
    for (const [key, label] of fields) {
        const group = element('div');
        group.append(element('dt', '', label), element('dd', '', current.fields[key]?.value || 'Não informado'));
        list.append(group);
    }
    return list;
}

function renderSummary(card) {
    const { id, host, edit, busy, summary } = card;
    const draft = definitionDraft(id);
    const hasDraft = changed(draft);
    const source = hasDraft ? draft.draft : summary?.header;
    const current = typeof source === 'string' ? readSkillMetadata(source) : null;
    host.replaceChildren();
    host.setAttribute('aria-busy', String(busy || summary === undefined));
    if (hasDraft) host.append(element('p', 'skills-metadata-draft', 'Rascunho sem salvar'));
    else if (card.pendingValues) host.append(element('p', 'skills-metadata-draft', 'Metadados aguardando confirmação'));

    if (current?.kind === 'yaml' || current?.kind === 'legacy') {
        host.append(metadataList(current));
    } else {
        const status = current?.kind === 'invalid' ? 'O cabeçalho YAML está incompleto ou inválido.'
            : current?.kind === 'raw' ? 'Este formato de cabeçalho requer edição em Raw.'
                : summary === undefined ? 'Carregando metadados…' : summary.error || 'Metadados indisponíveis.';
        host.append(element('p', 'skills-metadata-status', status));
    }

    const needsRaw = current?.kind === 'invalid' || current?.kind === 'raw';
    edit.disabled = busy || draft?.saving === true || !(summary?.editable || needsRaw && typeof summary?.header === 'string');
    edit.textContent = current?.kind === 'legacy' ? 'Adicionar metadados'
        : needsRaw ? 'Abrir em Raw' : 'Editar metadados';
}

function openRaw(card) {
    const anchor = element('a');
    anchor.href = `?${new URLSearchParams({ section: 'skills', skill: card.id, file: definitionPath, mode: 'raw' })}`;
    anchor.hidden = true;
    card.element.append(anchor);
    anchor.click();
    anchor.remove();
}

function updateCleanRetainedFile(skill, version, saved, edits, content) {
    const retained = definitionDraft(skill);
    if (!retained?.loaded || retained.saving || changed(retained)) return;
    if (retained.revision === version.revision && retained.draft === version.content) {
        applyDefinitionDraftEdits(retained, edits);
    } else {
        retained.editorState = undefined;
    }
    Object.assign(retained, saved, { content, draft: content, conflict: undefined, error: undefined });
}

export function mountSkillsCatalog(root, { create, onCreated = () => {} } = {}) {
    const { csrf } = root.dataset;
    const controller = new AbortController();
    const cards = new Map();
    let disposed = false;

    async function createSkill() {
        const request = skillRequester(null, csrf);
        const skill = await dialog(root, {
            title: 'Nova skill',
            description: 'A skill começa com a publicação desligada.',
            controls: [
                { name: 'id', label: 'ID da skill', pattern: '[a-z0-9]+(?:-[a-z0-9]+)*', maxLength: 64,
                    placeholder: 'minha-skill', hint: 'Use letras minúsculas, números e hífens entre os grupos. O ID é permanente.' },
                { name: 'name', label: 'Nome', maxLength: 128 },
                { name: 'description', label: 'Descrição (opcional)', type: 'textarea', required: false, maxLength: 2048 },
            ],
            confirm: 'Criar skill',
            keyboardAware: true,
            submit: (values) => request('create-skill', values, { ...post, signal: controller.signal }),
        });
        if (!skill || disposed) return;
        showPortalNotification({ text: `Skill ${skill.id} criada com a publicação desligada.`, kind: 'success' }, { key: 'skills-create' });
        await onCreated(skill.id);
    }

    if (create) {
        create.addEventListener('click', () => { void createSkill(); }, { signal: controller.signal });
        create.disabled = false;
    }

    function notify(card, text, kind) {
        if (!disposed) showPortalNotification({ text, kind }, { key: `skills-metadata:${card.id}`, toFocus: card.edit });
    }

    for (const panel of root.querySelectorAll('[data-skill-publication]')) {
        const host = panel.querySelector('[data-skills-metadata]');
        const edit = panel.querySelector('[data-skills-edit-metadata]');
        if (!host || !edit) continue;
        const hasDefinition = panel.querySelector('[data-skill-switch]')?.dataset.canEnable === '1';
        const card = { id: panel.dataset.skillPublication, element: panel, host, edit, hasDefinition, busy: false };
        edit.addEventListener('click', () => { void editMetadata(card); }, { signal: controller.signal });
        cards.set(card.id, card);
        renderSummary(card);
    }

    async function loadSummaries() {
        try {
            const request = skillRequester(null, csrf);
            const { skills } = await request('metadata', {}, { signal: controller.signal });
            if (disposed) return;
            const summaries = new Map(skills.map((summary) => [summary.id, summary]));
            for (const card of cards.values()) {
                card.summary = summaries.get(card.id) ?? { header: null, editable: false };
                renderSummary(card);
            }
        } catch (error) {
            if (disposed) return;
            for (const card of cards.values()) {
                card.summary = { header: null, editable: card.hasDefinition, error: error.message };
                renderSummary(card);
            }
        }
    }

    async function editMetadata(card) {
        if (disposed || card.busy) return;
        if (card.edit.textContent === 'Abrir em Raw') {
            openRaw(card);
            return;
        }
        const request = skillRequester(card.id, csrf);
        card.busy = true;
        renderSummary(card);
        try {
            const file = await request('file', { path: definitionPath }, { signal: controller.signal });
            if (disposed) return;
            if (!file.editable || typeof file.content !== 'string') {
                card.summary = { header: null, editable: false };
                notify(card, 'A definição da skill está indisponível para edição.', 'warning');
                return;
            }
            card.summary = { header: skillMetadataHeader(file.content), editable: true };
            const retained = definitionDraft(card.id);
            if (retained?.saving) {
                notify(card, 'Aguarde o salvamento de SKILL.md e tente novamente.', 'warning');
                return;
            }
            const hasDraft = changed(retained);
            if (hasDraft && retained.revision !== file.revision) {
                notify(card, 'SKILL.md mudou após a abertura do rascunho. Confira as duas versões em Arquivos.', 'warning');
                return;
            }
            const source = hasDraft ? retained.draft : file.content;
            const current = readSkillMetadata(source);
            if (current.kind === 'invalid' || current.kind === 'raw') {
                openRaw(card);
                return;
            }
            const original = Object.fromEntries(fields.map(([name]) => [name, current.fields[name]?.value ?? '']));
            const resume = card.pendingValues;
            const instructions = hasDraft ? 'As alterações serão incluídas no rascunho de SKILL.md. Continue no editor para salvar o arquivo.'
                : 'Altere o nome e a descrição declarados em SKILL.md.';
            const values = await dialog(root, {
                title: `${current.kind === 'legacy' ? 'Adicionar' : 'Editar'} metadados de ${card.id}`,
                description: resume ? `Os valores alterados anteriormente foram recuperados. ${instructions}` : instructions,
                controls: fields.map(([name, label]) => ({ name, label, value: resume?.[name] ?? original[name],
                    type: name === 'description' ? 'textarea' : 'text', required: name === 'name' })),
                confirm: hasDraft ? 'Aplicar ao rascunho' : 'Conferir alterações',
                keyboardAware: true,
            });
            if (disposed) return;
            if (!values) {
                card.pendingValues = undefined;
                return;
            }
            const pending = Object.entries(values).filter(([name, value]) => value !== original[name]);
            card.pendingValues = pending.length ? Object.fromEntries(pending) : undefined;
            const edits = editSkillMetadata(source, current, values);
            if (edits.length === 0) return;
            const draftStillMatches = () => {
                const active = definitionDraft(card.id);
                return !active?.saving && (hasDraft ? active === retained && active.draft === source && active.revision === file.revision : !changed(active));
            };
            if (!draftStillMatches()) {
                notify(card, 'O rascunho mudou. Abra os metadados novamente para continuar.', 'warning');
                return;
            }
            if (hasDraft) {
                applyDefinitionDraftEdits(retained, edits);
                card.pendingValues = undefined;
                notify(card, 'Metadados adicionados ao rascunho de SKILL.md.', 'success');
                return;
            }
            const content = applySourceEdits(source, edits);
            const input = { path: definitionPath, revision: file.revision, content };
            const prepared = await request('prepare-save', input, post);
            if (disposed) return;
            const confirmation = await showFileDiffDialog(root, {
                title: `Confirmar metadados de ${card.id}`,
                description: 'Confira as alterações que serão gravadas no cabeçalho de SKILL.md.',
                original: skillMetadataHeader(source), proposed: skillMetadataHeader(content), left: 'Versão gravada', right: 'Resultado',
                confirm: 'Confirmar e salvar',
            });
            if (!confirmation || disposed) return;
            if (!draftStillMatches()) {
                notify(card, 'O rascunho mudou durante a conferência. Abra os metadados novamente para continuar.', 'warning');
                return;
            }
            const saved = await request('save', { ...input, resultHash: prepared.resultHash }, post);
            const result = saved.content ?? content;
            if (!disposed) updateCleanRetainedFile(card.id, file, saved, edits, result);
            card.pendingValues = undefined;
            card.summary = { header: skillMetadataHeader(result), editable: saved.editable ?? true };
            window.dispatchEvent(new CustomEvent('skills:definition-saved', { detail: { skill: card.id } }));
            notify(card, 'Metadados salvos em SKILL.md.', 'success');
        } catch (error) {
            if (error.status === 409) void loadSummaries();
            notify(card, error.message, 'error');
        } finally {
            card.busy = false;
            if (!disposed) {
                renderSummary(card);
                if (document.activeElement === document.body) card.edit.focus({ preventScroll: true });
            }
        }
    }

    if (cards.size) void loadSummaries();
    return () => {
        disposed = true;
        controller.abort();
        if (create) create.disabled = true;
        for (const modal of root.querySelectorAll('dialog.skills-editor-dialog[open]')) modal.close();
    };
}
