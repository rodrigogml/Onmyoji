const preferenceFields = ['model', 'reasoning_effort', 'service_tier'];

function projectUrl(id) {
    return `/api/projects/${encodeURIComponent(id)}`;
}

async function call(csrf, url, { method = 'GET', body } = {}) {
    const response = await fetch(url, {
        method,
        headers: { Accept: 'application/json', ...(body === undefined ? {} : {
            'Content-Type': 'application/json', 'X-CSRF-Token': csrf,
        }) },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) {
        const messages = {
            revision_conflict: 'O projeto mudou em outra aba. Confira os dados antes de salvar novamente.',
            invalid_execution_preferences: 'Confira o modelo, o esforço de raciocínio e a velocidade escolhidos.',
            invalid_request: 'Confira os campos do formulário.',
            service_unavailable: 'O serviço de conversas está indisponível.',
            not_found: 'Projeto não encontrado.',
        };
        throw Object.assign(new Error(payload.error?.message || messages[payload.error?.code] || 'Não foi possível concluir a operação.'), {
            current: payload.project,
        });
    }
    return payload;
}

function textElement(tag, text, className = '') {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    return element;
}

function button(label, action) {
    const element = textElement('button', label, 'chat-icon-button');
    element.type = 'button';
    element.addEventListener('click', action);
    return element;
}

function setOptions(select, options, value, inherited) {
    const items = [new Option(inherited, ''), ...options.map(({ id, label }) => new Option(label || id, id))];
    if (value && !options.some(({ id }) => id === value)) {
        const missing = new Option(`${value} (indisponível)`, value);
        missing.disabled = true;
        items.push(missing);
    }
    select.replaceChildren(...items);
    select.value = value || '';
}

export function initializeProjectsPage(root) {
    const lookup = (name) => root.querySelector(`[data-projects-${name}]`);
    const form = lookup('form');
    const field = (name) => form.elements.namedItem(name);
    const dialog = lookup('dialog');
    const create = lookup('create');
    const list = lookup('list');
    const filter = lookup('filter');
    const status = lookup('status');
    const retry = lookup('retry');
    const feedback = lookup('form-feedback');
    const validate = lookup('validate');
    const submit = form.querySelector('[type="submit"]');
    const request = (url, options) => call(root.dataset.csrf, url, options);
    let projects = [];
    let current;
    let catalogue;
    let formEpoch = 0;
    let workspaceEpoch = 0;
    let saving = false;

    function render() {
        const displayed = projects.filter((project) => project.archived === (filter.value === 'archived'));
        list.replaceChildren(...displayed.map((project) => {
            const row = document.createElement('li');
            row.className = 'projects-row';
            const copy = document.createElement('div');
            copy.className = 'projects-copy';
            const count = project.total_conversation_count;
            copy.append(textElement('h2', project.name));
            if (project.description) copy.append(textElement('p', project.description));
            copy.append(textElement('p', `${count} ${count === 1 ? 'conversa' : 'conversas'} · ${project.model || 'Modelo herdado'}`));
            copy.append(textElement('p', project.workspace || 'Pasta padrão da instância', 'projects-status'));
            const actions = document.createElement('div');
            actions.className = 'projects-actions';
            const browse = textElement('a', 'Abrir conversas', 'chat-icon-button');
            browse.href = `?section=conversas&project=${encodeURIComponent(project.id)}`;
            actions.append(browse);
            if (!project.archived) {
                const start = textElement('a', 'Nova conversa', 'chat-icon-button');
                start.href = `${browse.href}&new=1`;
                actions.append(start);
            }
            actions.append(button('Editar', () => open(project)), button(project.archived ? 'Reativar' : 'Arquivar', () => {
                void change(project, { archived: !project.archived });
            }));
            if (count === 0) actions.append(button('Excluir', () => {
                if (window.confirm(`Excluir o projeto ${project.name}?`)) void change(project);
            }));
            row.append(copy, actions);
            return row;
        }));
        status.textContent = displayed.length ? '' : filter.value === 'archived' ? 'Nenhum projeto arquivado.' : 'Nenhum projeto ativo.';
    }

    async function load() {
        retry.hidden = true;
        try {
            const response = await request('/api/projects');
            projects = response.projects;
            create.disabled = false;
            render();
        } catch (error) {
            status.textContent = error.message;
            retry.hidden = false;
        }
    }

    async function change(project, fields) {
        try {
            await request(projectUrl(project.id), { method: fields ? 'PATCH' : 'DELETE', body: { ...fields, revision: project.revision } });
            await load();
        } catch (error) {
            if (error.current) await load();
            status.textContent = error.message;
        }
    }

    function options(values) {
        const models = catalogue?.models || [];
        const defaults = catalogue?.defaults || {};
        const model = models.find(({ id }) => id === (values.model || defaults.model));
        setOptions(field('model'), models, values.model, defaults.model ? `Herdar (${defaults.model})` : 'Herdar');
        const efforts = model?.reasoning_efforts || [];
        const defaultEffort = efforts.includes(defaults.reasoning_effort) ? defaults.reasoning_effort : model?.default_reasoning_effort;
        setOptions(field('reasoning_effort'), efforts.map((id) => ({ id })), values.reasoning_effort,
            defaultEffort ? `Herdar (${defaultEffort})` : 'Herdar');
        setOptions(field('service_tier'), [{ id: 'default', label: 'Padrão do Codex' }, ...(model?.service_tiers || [])],
            values.service_tier, 'Herdar');
        for (const key of preferenceFields) field(key).disabled = !catalogue?.available;
    }

    function showWorkspace() {
        const custom = field('workspace_mode').value === 'custom';
        lookup('custom').hidden = !custom;
        field('workspace').required = custom;
        lookup('workspace-change').hidden = !current || (custom ? field('workspace').value : null) === current.workspace;
    }

    async function open(project) {
        const epoch = ++formEpoch;
        current = project;
        catalogue = undefined;
        form.reset();
        feedback.textContent = '';
        lookup('workspace-feedback').textContent = '';
        lookup('dialog-title').textContent = project ? 'Editar projeto' : 'Novo projeto';
        for (const key of ['name', 'description', 'workspace', 'instructions']) field(key).value = project?.[key] ?? '';
        field('workspace_mode').value = project?.workspace ? 'custom' : 'inherit';
        showWorkspace();
        options(project || {});
        dialog.showModal();
        lookup('options-feedback').textContent = 'Consultando modelos…';
        try {
            const deadline = Date.now() + 15000;
            let result = await request('/api/conversations/options');
            while (result.loading && epoch === formEpoch && Date.now() < deadline) {
                await new Promise((resolve) => setTimeout(resolve, 600));
                if (epoch !== formEpoch) return;
                result = await request('/api/conversations/options');
            }
            if (epoch !== formEpoch) return;
            catalogue = result;
            options(project || {});
            lookup('options-feedback').textContent = result.available ? '' : 'Catálogo do Codex indisponível.';
        } catch {
            if (epoch === formEpoch) lookup('options-feedback').textContent = 'Catálogo do Codex indisponível.';
        }
    }

    function workspaceChanged() {
        workspaceEpoch += 1;
        validate.disabled = false;
        lookup('workspace-feedback').textContent = '';
        showWorkspace();
    }

    create.addEventListener('click', () => void open());
    filter.addEventListener('change', render);
    retry.addEventListener('click', () => void load());
    lookup('cancel').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => { formEpoch += 1; workspaceChanged(); });
    dialog.addEventListener('cancel', (event) => { if (saving) event.preventDefault(); });
    field('workspace_mode').addEventListener('change', workspaceChanged);
    field('workspace').addEventListener('input', workspaceChanged);
    field('model').addEventListener('change', () => options({ model: field('model').value }));
    validate.addEventListener('click', async () => {
        const epoch = ++workspaceEpoch;
        validate.disabled = true;
        const notice = lookup('workspace-feedback');
        try {
            const workspace = field('workspace_mode').value === 'custom' ? field('workspace').value.trim() : null;
            const response = await request('/api/projects/workspace/validate', { method: 'POST', body: { workspace } });
            if (epoch === workspaceEpoch) notice.textContent = `${response.workspace} · ${response.mode === 'read-only' ? 'Somente leitura' : 'Leitura e escrita'}`;
        } catch (error) {
            if (epoch === workspaceEpoch) notice.textContent = error.message;
        } finally {
            if (epoch === workspaceEpoch) validate.disabled = false;
        }
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (saving) return;
        saving = submit.disabled = lookup('cancel').disabled = true;
        feedback.textContent = '';
        const body = {
            name: field('name').value.trim(), description: field('description').value.trim(), instructions: field('instructions').value.trim() || null,
            workspace: field('workspace_mode').value === 'custom' ? field('workspace').value.trim() : null,
        };
        if (current) body.revision = current.revision;
        for (const key of preferenceFields) {
            const value = field(key).value || null;
            if (!field(key).disabled && value !== (current?.[key] ?? null)) body[key] = value;
        }
        try {
            await request(current ? projectUrl(current.id) : '/api/projects', { method: current ? 'PATCH' : 'POST', body });
            dialog.close();
            await load();
        } catch (error) {
            if (error.current) current = error.current;
            feedback.textContent = error.message;
        } finally {
            saving = submit.disabled = lookup('cancel').disabled = false;
        }
    });
    void load();
}
