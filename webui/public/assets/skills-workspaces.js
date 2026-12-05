const workspaces = new Map();

export const definitionPath = 'SKILL.md';

export function skillWorkspace(skill) {
    if (!workspaces.has(skill)) workspaces.set(skill, { files: new Map(), activePath: '' });
    return workspaces.get(skill);
}

export function definitionDraft(skill) {
    return workspaces.get(skill)?.files.get(definitionPath);
}

export function changed(file) {
    return Boolean(file?.loaded && typeof file.content === 'string' && file.draft !== file.content);
}

export function hasSkillDrafts() {
    return [...workspaces.values()].some((workspace) => [...workspace.files.values()].some(changed));
}

export function applySourceEdits(source, edits) {
    let result = '';
    let offset = 0;
    for (const { from, to, insert } of edits) {
        result += source.slice(offset, from) + insert;
        offset = to;
    }
    return result + source.slice(offset);
}

export function applyDefinitionDraftEdits(file, edits) {
    if (edits.length === 0) return;
    if (file.editorState) {
        file.editorState = file.editorState.update({ changes: edits, userEvent: 'input.skills-metadata' }).state;
        file.draft = file.editorState.doc.toString();
    } else {
        file.draft = applySourceEdits(file.draft, edits);
    }
}

export function skillsEndpoint(skill, action, query = {}) {
    return `?${new URLSearchParams({ section: 'skills', api: action, ...(skill ? { skill } : {}), ...query })}`;
}

export function skillRequester(skill, csrf) {
    return async (action, payload = {}, { method = action.startsWith('review-') ? 'POST' : 'GET', signal } = {}) => {
        const writing = method === 'POST';
        const headers = { Accept: 'application/json' };
        if (writing) {
            headers['Content-Type'] = 'application/json';
            headers['X-CSRF-Token'] = csrf;
        }
        let response;
        try {
            response = await fetch(skillsEndpoint(skill, action, writing ? {} : payload), {
                method, headers, cache: 'no-store', credentials: 'same-origin', signal,
                body: writing ? JSON.stringify({ ...payload, skill }) : undefined,
            });
        } catch (error) {
            if (error.name === 'AbortError') throw error;
            throw new Error('Não foi possível acessar o servidor. Confira a conexão e tente de novo.');
        }
        const reply = await response.json().catch(() => null);
        if (response.ok && reply?.ok) return reply.data;
        const failure = new Error(reply?.error?.message || 'Não foi possível concluir a operação na sessão atual.');
        failure.status = response.status;
        failure.code = reply?.error?.code;
        failure.details = reply?.error?.details;
        throw failure;
    };
}
