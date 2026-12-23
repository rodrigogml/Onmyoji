import { DEFAULT_PROJECT_ICON, PROJECT_ICONS, paintProjectIcon } from './project-icons.js';
import { bindProjectWorkspaceBrowser } from './project-workspace-browser.js';

const preferenceFields = ['model', 'reasoning_effort', 'service_tier'];

function projectUrl(id) {
    return `/api/projects/${encodeURIComponent(id)}`;
}

async function call(csrf, url, { method = 'GET', body, signal } = {}) {
    const response = await fetch(url, {
        method,
        headers: { Accept: 'application/json', ...(body === undefined ? {} : {
            'Content-Type': 'application/json', 'X-CSRF-Token': csrf,
        }) },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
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

function setBusy(button, busy) {
    button.disabled = busy;
    button.toggleAttribute('data-portal-busy', busy);
    if (busy) button.setAttribute('aria-busy', 'true');
    else button.removeAttribute('aria-busy');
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
    const deleteDialog = lookup('delete-dialog');
    const create = lookup('create');
    const list = lookup('list').tBodies[0];
    const rowTemplate = lookup('row');
    const filter = lookup('filter');
    const status = lookup('status');
    const retry = lookup('retry');
    const feedback = lookup('form-feedback');
    const validate = lookup('validate');
    const validateSpecialists = lookup('validate-specialists');
    const specialistsFolder = field('specialists_folder');
    const specialistsFeedback = lookup('specialists-feedback');
    const workspaceValue = () => field('workspace_mode').value === 'custom' ? field('workspace').value.trim() : null;
    const submit = form.querySelector('[type="submit"]');
    const request = (url, options) => call(root.dataset.csrf, url, options);
    const iconChoices = lookup('icon-options');
    for (const [index, { label }] of PROJECT_ICONS.entries()) {
        const icon = index + 1;
        const option = document.createElement('label');
        option.className = 'projects-icon-option';
        option.title = label;
        const input = document.createElement('input');
        input.type = 'radio';
        input.name = 'icon';
        input.value = icon;
        input.defaultChecked = icon === DEFAULT_PROJECT_ICON;
        input.setAttribute('aria-label', option.title);
        const glyph = document.createElement('span');
        paintProjectIcon(glyph, icon);
        option.append(input, glyph);
        iconChoices.append(option);
    }
    const openBrowser = bindProjectWorkspaceBrowser(lookup('workspace-dialog'), lookup('browse-workspace'), {
        request, currentWorkspace: () => field('workspace').value.trim() || null,
        selectWorkspace(value) {
            field('workspace').value = value;
            workspaceChanged();
        },
    });
    const browseSpecialists = lookup('browse-specialists');
    browseSpecialists.addEventListener('click', () => {
        const workspace = workspaceValue();
        openBrowser({
            heading: 'Escolher pasta de especialistas',
            roots: 'Diretório de trabalho',
            currentWorkspace: () => specialistsFolder.value.trim() || null,
            selectWorkspace(value) {
                specialistsFolder.value = value;
                specialistsChanged();
            },
            request(url, { body, ...options }) {
                return request(url, { ...options, body: { workspace, specialists_folder: body.workspace, after: body.after } });
            },
        });
    });
    let projects = [];
    let current;
    let deleting;
    let catalogue;
    let formEpoch = 0;
    let workspaceEpoch = 0;
    let specialistsEpoch = 0;
    let saving = false;

    function render() {
        const displayed = projects.filter((project) => project.archived === (filter.value === 'archived'));
        list.replaceChildren(...displayed.map((project) => {
            const row = rowTemplate.content.firstElementChild.cloneNode(true);
            const part = (name) => row.querySelector(`[data-projects-${name}]`);
            function action(name, label) {
                const control = part(name);
                control.title = label;
                control.setAttribute('aria-label', `${label}: ${project.name}`);
                return control;
            }
            const count = project.total_conversation_count;
            part('name').textContent = project.name;
            paintProjectIcon(part('icon'), project.icon);
            part('description').textContent = project.description;
            part('description').hidden = !project.description;
            part('workspace-label').textContent = project.workspace || 'Pasta padrão da instância';
            part('model-label').textContent = project.model || 'Modelo herdado';
            part('count').textContent = `${count} ${count === 1 ? 'conversa' : 'conversas'}`;
            const browse = action('browse', 'Abrir conversas');
            browse.href = `?section=conversas&project=${encodeURIComponent(project.id)}`;
            const start = action('start', 'Nova conversa');
            start.hidden = project.archived;
            if (!project.archived) start.href = `${browse.href}&new=1`;
            action('edit', 'Editar projeto').addEventListener('click', () => void open(project));
            part(project.archived ? 'archive' : 'restore').hidden = true;
            const archive = action(project.archived ? 'restore' : 'archive', project.archived ? 'Reativar projeto' : 'Arquivar projeto');
            archive.addEventListener('click', () => void change(project, { archived: !project.archived }, archive));
            const remove = action('delete', 'Excluir projeto');
            remove.hidden = count !== 0;
            remove.addEventListener('click', () => {
                deleting = { project, trigger: remove };
                lookup('delete-description').textContent = `Excluir o projeto “${project.name}”?`;
                deleteDialog.returnValue = '';
                deleteDialog.showModal();
            });
            return row;
        }));
        status.textContent = displayed.length ? '' : filter.value === 'archived' ? 'Nenhum projeto arquivado.' : 'Nenhum projeto ativo.';
    }

    async function load() {
        const loading = lookup('loading');
        loading.hidden = false;
        status.textContent = '';
        retry.hidden = true;
        try {
            const response = await request('/api/projects');
            projects = response.projects;
            create.disabled = false;
            render();
        } catch (error) {
            status.textContent = error.message;
            retry.hidden = false;
        } finally {
            loading.hidden = true;
        }
    }

    async function change(project, fields, trigger) {
        if (trigger) trigger.disabled = true;
        try {
            await request(projectUrl(project.id), { method: fields ? 'PATCH' : 'DELETE', body: { ...fields, revision: project.revision } });
            document.dispatchEvent(new Event('portal:projects-changed'));
            await load();
            if (!root.contains(document.activeElement)) (filter.value === 'archived' ? filter : create).focus();
        } catch (error) {
            if (error.current) await load();
            status.textContent = error.message;
        } finally {
            if (trigger) trigger.disabled = false;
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
        for (const key of ['name', 'description', 'workspace', 'specialists_folder', 'instructions']) field(key).value = project?.[key] ?? '';
        field('icon').value = String(project?.icon ?? DEFAULT_PROJECT_ICON);
        field('workspace_mode').value = project?.workspace ? 'custom' : 'inherit';
        showWorkspace();
        specialistsChanged();
        options(project || {});
        dialog.showModal();
        const selected = iconChoices.querySelector('input:checked')?.getBoundingClientRect();
        if (selected) {
            const grid = iconChoices.getBoundingClientRect();
            iconChoices.scrollTop += selected.top - grid.top - (grid.height - selected.height) / 2;
        }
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
        setBusy(validate, false);
        lookup('workspace-feedback').textContent = '';
        showWorkspace();
        specialistsChanged();
    }

    function specialistsChanged() {
        specialistsEpoch += 1;
        specialistsFeedback.textContent = '';
        setBusy(validateSpecialists, false);
        browseSpecialists.disabled = workspaceValue() === '';
        validateSpecialists.disabled = browseSpecialists.disabled || !specialistsFolder.value.trim();
    }

    create.addEventListener('click', () => void open());
    filter.addEventListener('change', render);
    retry.addEventListener('click', () => void load());
    lookup('cancel').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => { formEpoch += 1; workspaceChanged(); });
    dialog.addEventListener('cancel', (event) => { if (saving) event.preventDefault(); });
    deleteDialog.addEventListener('close', () => {
        if (deleteDialog.returnValue === 'delete' && deleting) void change(deleting.project, undefined, deleting.trigger);
        deleting = undefined;
    });
    field('workspace_mode').addEventListener('change', workspaceChanged);
    field('workspace').addEventListener('input', workspaceChanged);
    specialistsFolder.addEventListener('input', specialistsChanged);
    field('model').addEventListener('change', () => options({ model: field('model').value }));
    validate.addEventListener('click', async () => {
        const epoch = ++workspaceEpoch;
        setBusy(validate, true);
        const notice = lookup('workspace-feedback');
        try {
            const workspace = workspaceValue();
            const response = await request('/api/projects/workspace/validate', { method: 'POST', body: { workspace } });
            if (epoch === workspaceEpoch) notice.textContent = `${response.workspace} · ${response.mode === 'read-only' ? 'Somente leitura' : 'Leitura e escrita'}`;
        } catch (error) {
            if (epoch === workspaceEpoch) notice.textContent = error.message;
        } finally {
            if (epoch === workspaceEpoch) setBusy(validate, false);
        }
    });
    validateSpecialists.addEventListener('click', async () => {
        const epoch = ++specialistsEpoch;
        setBusy(validateSpecialists, true);
        specialistsFeedback.textContent = '';
        try {
            const report = await request('/api/projects/workspace/validate', {
                method: 'POST', body: { workspace: workspaceValue(), specialists_folder: specialistsFolder.value.trim() },
            });
            if (epoch !== specialistsEpoch) return;
            const total = report.specialist_count;
            const works = report.work_count;
            const summary = [`${total} especialista${total === 1 ? '' : 's'} · ${works} trabalho${works === 1 ? '' : 's'}`];
            for (const category of report.categories) {
                const names = report.specialists.filter(person => person.category === category).map(person => person.name);
                summary.push([category, names.join(', ')].join(' · '));
            }
            for (const item of report.diagnostics) summary.push([item.path, item.message].filter(Boolean).join(' — '));
            specialistsFeedback.textContent = summary.join('\n');
        } catch (error) {
            if (epoch === specialistsEpoch) specialistsFeedback.textContent = error.message;
        } finally {
            if (epoch === specialistsEpoch) setBusy(validateSpecialists, false);
        }
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (saving) return;
        saving = lookup('cancel').disabled = true;
        setBusy(submit, true);
        feedback.textContent = '';
        const body = {
            name: field('name').value.trim(), description: field('description').value.trim(), instructions: field('instructions').value.trim() || null,
            workspace: workspaceValue(),
            specialists_folder: specialistsFolder.value.trim() || null,
            icon: Number(field('icon').value),
        };
        if (current) body.revision = current.revision;
        for (const key of preferenceFields) {
            const value = field(key).value || null;
            if (!field(key).disabled && value !== (current?.[key] ?? null)) body[key] = value;
        }
        try {
            await request(current ? projectUrl(current.id) : '/api/projects', { method: current ? 'PATCH' : 'POST', body });
            document.dispatchEvent(new Event('portal:projects-changed'));
            dialog.close();
            await load();
            if (!root.contains(document.activeElement)) create.focus();
        } catch (error) {
            if (error.current) current = error.current;
            feedback.textContent = error.message;
        } finally {
            saving = lookup('cancel').disabled = false;
            setBusy(submit, false);
        }
    });
    void load();
}
