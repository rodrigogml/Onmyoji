import { bindBrowserViewer, browserMessage, newBrowserViewerId } from './browser-viewer.js';

const endpoint = '/?browser-api=settings';
const fieldNames = { username: 'Usuário', password: 'Senha', totp: 'Código TOTP', submit: 'Botão de avanço ou envio' };
const blankTarget = () => ({ selector: '', frame: [] });
const newStep = () => ({ origin: '', destination: '', fields: {}, submit: blankTarget() });
const emptyGrant = () => ({ public: false, portals: [] });
const preparationPhases = {
    starting: 'Preparando o ambiente…',
    packages: 'Instalando Playwright e o SDK MCP…',
    chromium: 'Baixando o Chromium da instância…',
    rendering: 'Abrindo o navegador e verificando a captura…',
};

function node(tag, text = '') {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
}

function options(select, values, selected, placeholder = 'Selecione') {
    select.replaceChildren(new Option(placeholder, ''));
    for (const [value, label] of values) select.append(new Option(label, value));
    if (selected && !values.some(([value]) => value === selected)) select.append(new Option(selected, selected));
    select.value = selected || '';
}

function initialize(root) {
    const find = (name) => root.querySelector(`[data-browser-${name}]`);
    const form = find('portal-form');
    const field = (name) => form.elements.namedItem(name);
    const projectList = find('project');
    const editor = find('editor');
    const previewDialog = find('preview-dialog');
    const pickTarget = find('pick-target');
    const viewer = bindBrowserViewer(previewDialog);
    const settingsStatus = find('settings-status');
    const portalStatus = find('portal-status');
    const editorStatus = find('editor-status');
    const projectStatus = find('project-status');
    const deleteDialog = find('delete-dialog');
    const grantDrafts = new Map();
    let configuration;
    let diagnostics;
    let job;
    let polling;
    let activateAfterCheck = false;
    let projects = [];
    let profiles = [];
    let portalId;
    let deleting;
    let testing;
    let steps = [];
    let success;
    let pick;
    let targets = [];
    let previewId;
    let previewKey;
    let saving = false;
    const loadedEntries = new Map();

    async function request(body) {
        const headers = { Accept: 'application/json' };
        if (body !== undefined) {
            headers['Content-Type'] = 'application/json';
            headers['X-CSRF-Token'] = root.dataset.browserCsrf;
        }
        const response = await fetch(endpoint, {
            credentials: 'same-origin', cache: 'no-store', headers,
            method: body === undefined ? 'GET' : 'POST',
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw Object.assign(new Error(browserMessage(result.error?.code)), { code: result.error?.code });
        return result;
    }

    function actionMessage(error) {
        return browserMessage(error.code);
    }

    function feedback(element, message = '') {
        element.textContent = message;
        element.hidden = !message;
    }

    function busy(button, active) {
        button.disabled = active;
        button.toggleAttribute('data-portal-busy', active);
        button.setAttribute('aria-busy', String(active));
    }

    function renderAudit(audit) {
        find('audit-empty').hidden = audit.length > 0;
        const table = find('audit-table');
        table.parentElement.hidden = audit.length === 0;
        table.tBodies[0].replaceChildren(...audit.map((item) => {
            const row = node('tr');
            const label = node('th', configuration.portals[item.portal]?.label || item.portal);
            label.scope = 'row';
            row.append(label, node('td', projects.find((project) => project.id === item.project)?.name || 'Teste de configuração'),
                node('td', new Date(item.created * 1000).toLocaleString('pt-BR')), node('td', browserMessage(item.result)));
            return row;
        }));
    }

    function renderRuntime() {
        find('diagnostics').hidden = false;
        find('daemon').hidden = diagnostics.conversations;
        find('codex').hidden = diagnostics.conversations;
        find('windows').textContent = diagnostics.windows ? 'Windows' : 'Requer Windows';
        find('engine').textContent = diagnostics.browser === 'chromium' ? 'Chromium da instância'
            : diagnostics.chrome ? 'Chrome disponível' : 'A preparar';
        find('playwright').textContent = diagnostics.playwright ? 'Disponível' : 'A instalar';
        find('mcp').textContent = diagnostics.mcp ? 'Disponível' : 'A instalar';
        find('conversations').textContent = diagnostics.conversations ? 'Disponíveis' : 'Indisponíveis';
        find('state').textContent = configuration.enabled ? (diagnostics.ready ? 'Ativo' : 'Ativo · requer preparação') : 'Inativo';
        const pending = job?.status === 'running';
        const prepare = find('prepare');
        const check = find('check');
        const toggle = find('toggle');
        prepare.hidden = !diagnostics.windows || (diagnostics.ready && !(pending && job.action === 'prepare'));
        check.hidden = !diagnostics.ready;
        toggle.hidden = !configuration.enabled && !diagnostics.ready;
        const toggleLabel = configuration.enabled ? 'Desativar navegador' : 'Ativar navegador';
        if (toggle.lastChild.textContent.trim() !== toggleLabel) toggle.lastChild.textContent = toggleLabel;
        toggle.classList.toggle('secondary-button', configuration.enabled);
        busy(prepare, pending && job.action === 'prepare');
        busy(check, pending && job.action === 'check_browser' && !activateAfterCheck);
        busy(toggle, (pending && activateAfterCheck) || saving);
        prepare.disabled ||= Boolean(pending);
        check.disabled ||= Boolean(pending);
        toggle.disabled ||= Boolean(pending || (!configuration.enabled && !diagnostics.conversations));
        find('add-portal').disabled = !diagnostics.ready;
        find('preview').disabled = !diagnostics.ready;
        const hint = !diagnostics.windows ? 'Este componente está disponível em instâncias Windows.'
            : !diagnostics.ready ? 'Use Preparar navegador para instalar os componentes que faltam e verificar a abertura.'
            : !diagnostics.conversations ? 'Use o diagnóstico do Codex CLI e o painel Daemon para verificar as Conversas Web.'
            : !configuration.enabled ? 'Ative o navegador e conceda acesso aos projetos que vão usá-lo.'
            : '';
        feedback(find('next'), hint);
        feedback(find('job-status'), pending ? preparationPhases[job.phase]
            : job?.status === 'done' ? 'Navegador testado com sucesso.'
            : job?.status === 'failed' ? browserMessage(job.error) : '');
    }

    function projectOptions() {
        return projects.filter((project) => !project.archived).map((project) => [project.id, project.name]);
    }

    async function load({ refreshCatalog = true } = {}) {
        try {
            const data = await request();
            if (!root.isConnected) return false;
            configuration = data.configuration;
            diagnostics = data.diagnostics;
            job = data.preparation;
            projects = data.projects;
            if (refreshCatalog) {
                const available = projectOptions();
                const requested = new URLSearchParams(location.search).get('project');
                const selected = [projectList.value, requested, available[0]?.[0]].find(
                    (item) => available.some(([id]) => id === item),
                );
                options(projectList, available, selected, 'Selecione um projeto');
                renderGrants();
                renderPortals();
            }
            renderAudit(data.audit);
            if (settingsStatus.textContent === 'Consultando o Gateway…' || settingsStatus.dataset.network) feedback(settingsStatus);
            delete settingsStatus.dataset.network;
            renderRuntime();
            if (job?.status === 'running') schedulePoll();
            return true;
        } catch (error) {
            settingsStatus.dataset.network = 'true';
            feedback(settingsStatus, error.code === 'service_unavailable'
                ? 'O Gateway da WebUI está indisponível. Confira o estado do daemon e tente novamente.' : actionMessage(error));
            find('daemon').hidden = false;
            return false;
        }
    }

    function schedulePoll() {
        clearTimeout(polling);
        polling = setTimeout(async () => {
            if (!root.isConnected) return;
            if (!await load({ refreshCatalog: false })) {
                schedulePoll();
                return;
            }
            if (job?.status === 'done' && activateAfterCheck) {
                activateAfterCheck = false;
                await persist({ ...configuration, enabled: true }, settingsStatus, 'Navegador ativado.');
            } else if (job?.status === 'failed') {
                activateAfterCheck = false;
            }
            if (job?.status !== 'running') {
                renderRuntime();
                renderPortals();
            }
        }, 900);
    }

    async function prepare(action, activate = false) {
        activateAfterCheck = activate;
        try {
            feedback(settingsStatus);
            job = { action, status: 'running', phase: 'starting' };
            renderRuntime();
            job = await request({ action });
            schedulePoll();
        } catch (error) {
            activateAfterCheck = false;
            job = null;
            feedback(settingsStatus, actionMessage(error));
            renderRuntime();
        }
    }

    function portalOptions() {
        return Object.entries(configuration.portals).map(([id, portal]) => [id, portal.label]);
    }

    function renderGrants() {
        const key = projectList.value;
        const hasProjects = projectOptions().length > 0;
        const grant = grantDrafts.get(key) || configuration.projects[key] || emptyGrant();
        find('project-fields').hidden = !hasProjects;
        find('project-empty').hidden = hasProjects;
        find('project-actions').hidden = false;
        find('create-project').hidden = hasProjects;
        find('save-grant').hidden = !hasProjects;
        find('public').checked = grant.public;
        find('public').disabled = !key;
        const items = portalOptions().map(([id, label]) => {
            const wrapper = node('label', ` ${label}`);
            wrapper.className = 'browser-check';
            const input = node('input');
            input.type = 'checkbox';
            input.value = id;
            input.disabled = !key;
            input.checked = grant.portals.includes(id);
            wrapper.prepend(input);
            return wrapper;
        });
        find('grants-fieldset').hidden = !items.length;
        find('grants-empty').hidden = Boolean(items.length);
        find('grants').replaceChildren(...items);
        renderGrantActions();
    }

    function changeGrant() {
        if (projectList.value) {
            const candidate = {
                public: find('public').checked,
                portals: Array.from(find('grants').querySelectorAll('input:checked'), (value) => value.value),
            };
            const current = configuration.projects[projectList.value] || emptyGrant();
            if (candidate.public === current.public && candidate.portals.length === current.portals.length
                && candidate.portals.every((portal) => current.portals.includes(portal))) grantDrafts.delete(projectList.value);
            else grantDrafts.set(projectList.value, candidate);
            feedback(projectStatus);
            renderGrantActions();
        }
    }

    function renderGrantActions() {
        const key = projectList.value;
        const link = find('open-project');
        const saved = configuration.projects[key];
        link.hidden = !key || !saved || !configuration.enabled || !diagnostics.conversations || !diagnostics.ready;
        if (!link.hidden) link.href = `?section=conversas&project=${encodeURIComponent(key)}`;
        busy(find('save-grant'), false);
        find('save-grant').disabled = saving || !grantDrafts.has(key);
    }

    async function persist(candidate, target, message, button, onSaved) {
        if (saving || !configuration) return false;
        saving = true;
        if (button) busy(button, true);
        feedback(target, 'Salvando…');
        try {
            const result = await request({ action: 'save', configuration: candidate });
            configuration = { ...candidate, revision: result.revision };
            onSaved?.();
            await load();
            feedback(target, message);
            return true;
        } catch (error) {
            feedback(target, actionMessage(error));
            return false;
        } finally {
            saving = false;
            if (button) busy(button, false);
            renderRuntime();
            renderGrantActions();
        }
    }

    function renderPortals() {
        const table = find('portal-table');
        const entries = Object.entries(configuration.portals);
        table.parentElement.hidden = !entries.length;
        find('portal-empty').hidden = Boolean(entries.length);
        table.tBodies[0].replaceChildren(...entries.map(([id, portal]) => {
            const row = find('portal-row').content.firstElementChild.cloneNode(true);
            const part = (name) => row.querySelector(`[data-browser-row-${name}]`);
            part('name').textContent = portal.label;
            part('origin').textContent = new URL(portal.url).origin;
            part('policy').textContent = portal.policy === 'automatic' ? 'Automática' : 'Com aprovação';
            const actions = [['edit', 'Editar', () => selectPortal(id)], ['test', 'Testar login', () => void testPortal(id)],
                ['delete', 'Excluir', () => confirmDelete(id)]];
            for (const [name, label, action] of actions) {
                const button = part(name);
                button.title = `${label} · ${portal.label}`;
                button.setAttribute('aria-label', button.title);
                button.addEventListener('click', action);
                if (name === 'test') {
                    busy(button, testing === id);
                    button.disabled ||= Boolean(testing || !diagnostics.ready);
                }
            }
            return row;
        }));
    }

    function selectPortal(id) {
        portalId = id;
        const portal = id ? configuration.portals[id] : undefined;
        previewId = previewKey = undefined;
        find('editor-title').textContent = portal ? `Editar portal · ${portal.label}` : 'Novo portal';
        feedback(editorStatus);
        form.querySelector('details').open = false;
        field('id').value = id || '';
        field('id').readOnly = Boolean(portal);
        field('label').value = portal?.label || '';
        field('url').value = portal?.url || '';
        field('origins').value = portal?.origins.join('\n') || '';
        field('policy').value = portal?.policy || 'approval';
        options(field('project'), projectOptions(), '', 'Escolher depois');
        steps = portal?.steps ? structuredClone(portal.steps) : [newStep()];
        success = portal?.success ? structuredClone(portal.success) : { origin: '', target: blankTarget() };
        credentials('login', portal?.login);
        credentials('totp', portal?.totp);
        renderSteps();
        if (!editor.open) editor.showModal();
        field('label').focus();
    }

    function credentials(kind, saved) {
        const profile = field(`${kind}_profile`);
        const entry = field(`${kind}_entry`);
        options(profile, profiles.map((item) => [item, item]), saved?.profile, kind === 'totp' ? 'Usar a entrada de login' : 'Selecione o cofre');
        const choices = loadedEntries.get(profile.value) || [];
        setEntries(kind, choices, saved?.entry);
    }

    function setEntries(kind, entries, selected) {
        const eligible = entries.filter((entry) => kind === 'totp' ? entry.hasTotp : entry.hasUsername && entry.hasPassword);
        options(field(`${kind}_entry`), eligible.map((entry) => [entry.id, entry.displayPath]), selected, 'Selecione a entrada');
    }

    async function loadEntries(kind, selected) {
        const profile = field(`${kind}_profile`).value;
        if (!profile) {
            setEntries(kind, []);
            return;
        }
        const data = await request({ action: 'vault_catalog', profile });
        loadedEntries.set(profile, data.entries);
        if (field(`${kind}_profile`).value === profile) setEntries(kind, data.entries, selected);
    }

    function inputLabel(label, initial, update, placeholder = '') {
        const element = node('label');
        element.className = 'form-field';
        const input = node('input');
        input.value = initial;
        input.placeholder = placeholder;
        input.addEventListener('input', () => update(input.value));
        element.append(node('span', label), input);
        return element;
    }

    function configureTarget(container, label, target, picked, context = '') {
        const row = node('div');
        row.className = 'browser-target';
        const button = node('button', `Apontar ${label.toLowerCase()}`);
        button.type = 'button';
        button.className = 'primary-button secondary-button';
        button.disabled = !diagnostics.ready;
        const selection = {
            key: String(targets.length + 1), label: context ? `${context} · ${label}` : label,
            update(result) {
                Object.assign(target, result.target);
                picked(result);
                renderSteps();
            },
        };
        targets.push(selection);
        button.addEventListener('click', () => void openPreview(selection));
        const advanced = node('details');
        advanced.className = 'browser-options';
        advanced.append(node('summary', target.selector ? `${label} · Selecionado` : label),
            inputLabel('Seletor CSS', target.selector, (value) => { target.selector = value; }, '#campo'),
            inputLabel('Frames, separados por |', target.frame.join(' | '), (value) => {
                target.frame = value.split('|').map((item) => item.trim()).filter(Boolean);
            }));
        row.append(advanced, button);
        container.append(row);
    }

    function renderSteps() {
        targets = [];
        const parent = find('steps');
        parent.replaceChildren();
        steps.forEach((step, index) => {
            const section = node('section');
            section.className = 'browser-step';
            const header = node('div');
            header.className = 'browser-step-header';
            const remove = node('button', 'Remover etapa');
            remove.className = 'primary-button secondary-button';
            remove.type = 'button';
            remove.disabled = steps.length === 1;
            remove.addEventListener('click', () => { steps.splice(index, 1); renderSteps(); });
            const title = `Etapa ${index + 1}`;
            header.append(node('strong', title), remove);
            const origins = node('details');
            origins.className = 'browser-options';
            origins.append(node('summary', 'Origens da etapa'),
                inputLabel('Origem dos campos', step.origin, (value) => { step.origin = value; }, 'Origem do portal'),
                inputLabel('Origem de envio', step.destination, (value) => { step.destination = value; }, 'Origem dos campos'));
            section.append(header, origins);
            function gotTarget(result) {
                step.origin = result.origin;
                if (result.destination || !step.destination) step.destination = result.destination || result.origin;
            }
            for (const key of ['username', 'password', 'totp']) {
                step.fields[key] ??= blankTarget();
                configureTarget(section, fieldNames[key], step.fields[key], gotTarget, title);
            }
            configureTarget(section, fieldNames.submit, step.submit, gotTarget, title);
            parent.append(section);
        });
        const confirmation = find('success');
        confirmation.replaceChildren();
        confirmation.append(inputLabel('Origem após o login', success.origin, (value) => { success.origin = value; }, 'Origem do portal'));
        configureTarget(confirmation, 'Confirmação de login', success.target, (result) => { success.origin = result.origin; });
        find('add-step').disabled = steps.length >= 5;
        renderPickOptions();
    }

    function basePortal() {
        const url = field('url').value.trim();
        let origin = '';
        try { origin = new URL(url).origin; } catch {}
        const configured = field('origins').value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
        return {
            label: field('label').value.trim(),
            url,
            origins: Array.from(new Set([origin, ...configured].filter(Boolean))),
        };
    }

    async function openPreview(selection) {
        const portal = basePortal();
        if (!portal.label || !portal.url.startsWith('https://') || !portal.origins.length) {
            feedback(editorStatus, 'Preencha o nome e o endereço HTTPS para abrir a prévia.');
            return;
        }
        pick = selection;
        renderPickOptions();
        if (previewDialog.open) return;
        const key = JSON.stringify(portal);
        const id = previewKey === key ? previewId : newBrowserViewerId();
        previewKey = key;
        previewId = id;
        feedback(editorStatus, 'Abrindo o portal…');
        try {
            await request({ action: 'preview', viewer: id, portal });
            if (previewId !== id || !root.isConnected) {
                void request({ action: 'preview_view', viewer: id, operation: { action: 'close' } }).catch(() => {});
                return;
            }
            feedback(editorStatus);
            showPickHelp();
            viewer.open({
                send: (operation) => request({ action: 'preview_view', viewer: id, operation }),
                picking: () => Boolean(pick),
                selected(result) {
                    pick?.update(result);
                    pick = undefined;
                    renderPickOptions();
                    showPickHelp('Campo registrado. Escolha outro campo ou continue navegando.');
                },
            });
        } catch (error) {
            feedback(editorStatus, actionMessage(error));
        }
    }

    function renderPickOptions() {
        options(pickTarget, targets.map((target) => [target.key, target.label]), pick?.key, 'Navegar na página');
    }

    function showPickHelp(message) {
        find('pick-help').textContent = message || (pick
            ? `Clique em ${pick.label.toLowerCase()} na página.`
            : 'Use mouse e teclado na página para avançar no fluxo.');
    }

    function credential(kind) {
        const profile = field(`${kind}_profile`).value;
        const entry = field(`${kind}_entry`).value;
        return profile && entry ? { profile, entry } : null;
    }

    find('reload').addEventListener('click', () => {
        feedback(settingsStatus, 'Consultando o Gateway…');
        void load();
    });
    find('prepare').addEventListener('click', () => void prepare('prepare'));
    find('check').addEventListener('click', () => void prepare('check_browser'));
    find('toggle').addEventListener('click', () => {
        if (!configuration.enabled && job?.status !== 'done') {
            void prepare('check_browser', true);
            return;
        }
        const enabled = !configuration.enabled;
        void persist({ ...configuration, enabled }, settingsStatus, enabled ? 'Navegador ativado.' : 'Navegador desativado.', find('toggle'));
    });
    projectList.addEventListener('change', () => { feedback(projectStatus); renderGrants(); });
    find('public').addEventListener('change', changeGrant);
    find('grants').addEventListener('change', changeGrant);
    find('save-grant').addEventListener('click', () => {
        const key = projectList.value;
        if (!grantDrafts.has(key)) return;
        const projects = { ...configuration.projects, [key]: grantDrafts.get(key) };
        void persist({ ...configuration, projects }, projectStatus, 'Acesso salvo.', find('save-grant'),
            () => grantDrafts.delete(key));
    });
    find('add-portal').addEventListener('click', () => selectPortal(''));
    find('editor-close').addEventListener('click', () => editor.close());
    find('add-step').addEventListener('click', () => { steps.push(newStep()); renderSteps(); });
    find('preview').addEventListener('click', () => void openPreview());
    pickTarget.addEventListener('change', () => {
        pick = targets.find((target) => target.key === pickTarget.value);
        showPickHelp();
    });
    previewDialog.addEventListener('close', () => { pick = undefined; });
    find('load-vaults').addEventListener('click', async () => {
        try {
            const catalog = await request({ action: 'vault_catalog' });
            profiles = catalog.profiles;
            for (const kind of ['login', 'totp']) {
                const current = credential(kind);
                credentials(kind, current);
                if (current) await loadEntries(kind, current.entry);
            }
            feedback(editorStatus, 'Cofres carregados.');
        } catch (error) {
            feedback(editorStatus, actionMessage(error));
        }
    });
    for (const kind of ['login', 'totp']) {
        field(`${kind}_profile`).addEventListener('change', async () => {
            try {
                setEntries(kind, []);
                await loadEntries(kind);
            } catch (error) {
                feedback(editorStatus, actionMessage(error));
            }
        });
    }
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const base = basePortal();
        const suggested = base.label.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()
            .replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+|-$/g, '').slice(0, 64);
        const id = field('id').value.trim() || suggested;
        if (!id) {
            feedback(editorStatus, 'Informe um identificador que comece com uma letra.');
            form.querySelector('details').open = true;
            field('id').focus();
            return;
        }
        if (!portalId && Object.hasOwn(configuration.portals, id)) {
            feedback(editorStatus, 'Já existe um portal com esse identificador.');
            form.querySelector('details').open = true;
            field('id').focus();
            return;
        }
        const defaultOrigin = base.origins[0] || '';
        const definition = {
            ...base, policy: field('policy').value, login: credential('login'), totp: credential('totp'),
            success: { ...success, origin: success.origin || defaultOrigin },
            steps: steps.map((step) => ({
                ...step, origin: step.origin || defaultOrigin, destination: step.destination || step.origin || defaultOrigin,
                fields: Object.fromEntries(Object.entries(step.fields).filter(([, target]) => target.selector.trim())),
            })),
        };
        const project = field('project').value;
        const projects = { ...configuration.projects };
        if (project) {
            const access = projects[project] || emptyGrant();
            projects[project] = { ...access, portals: Array.from(new Set([...access.portals, id])) };
        }
        if (await persist({ ...configuration, projects, portals: { ...configuration.portals, [id]: definition } },
            editorStatus, 'Portal salvo.', find('save-portal'), () => {
                const draft = grantDrafts.get(project);
                if (draft && !draft.portals.includes(id)) draft.portals.push(id);
            })) {
            editor.close();
            feedback(portalStatus, project ? 'Portal salvo e autorizado no projeto.' : 'Portal salvo.');
        }
    });

    function confirmDelete(id) {
        deleting = id;
        feedback(find('delete-status'));
        find('delete-message').textContent = `Excluir o portal “${configuration.portals[id].label}” e revogar seus acessos nos projetos?`;
        deleteDialog.showModal();
    }

    find('delete-portal').addEventListener('click', async () => {
        if (!deleting) return;
        const id = deleting;
        const candidate = structuredClone(configuration);
        delete candidate.portals[id];
        for (const item of Object.values(candidate.projects)) item.portals = item.portals.filter((portal) => portal !== id);
        if (await persist(candidate, find('delete-status'), 'Portal excluído.', find('delete-portal'), () => {
            for (const draft of grantDrafts.values()) draft.portals = draft.portals.filter((portal) => portal !== id);
        })) {
            deleteDialog.close();
            feedback(portalStatus, 'Portal excluído.');
        }
    });

    async function testPortal(id) {
        if (testing) return;
        testing = id;
        renderPortals();
        feedback(portalStatus, browserMessage('running'));
        try {
            let result = await request({ action: 'test', portal: id });
            while (result.status === 'running' && root.isConnected) {
                await new Promise((resolve) => setTimeout(resolve, 800));
                result = await request({ action: 'test_status', id: result.id });
            }
            if (root.isConnected) {
                feedback(portalStatus, browserMessage(result.reason || result.status));
                renderAudit((await request()).audit);
            }
        } catch (error) {
            feedback(portalStatus, actionMessage(error));
        } finally {
            testing = undefined;
            renderPortals();
        }
    }

    find('portal-table').parentElement.hidden = true;
    find('audit-table').parentElement.hidden = true;
    void load();
}

const initialized = new WeakSet();
function mount() {
    const root = document.querySelector('[data-browser-settings]');
    if (root && !initialized.has(root)) {
        initialized.add(root);
        initialize(root);
    }
}

mount();
document.addEventListener('portal:view', mount);
new MutationObserver(mount).observe(document.querySelector('main') || document.body, { childList: true, subtree: true });
