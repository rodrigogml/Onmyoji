import { bindBrowserViewer, browserMessage, newBrowserViewerId } from './browser-viewer.js';

const endpoint = '/api/browser/settings';
const fieldNames = { username: 'Usuário', password: 'Senha', totp: 'Código TOTP', submit: 'Botão de avanço ou envio' };
const blankTarget = () => ({ selector: '', frame: [] });
const newStep = () => ({ origin: '', destination: '', fields: {}, submit: blankTarget() });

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
    const portalList = find('portal');
    const projectList = find('project');
    const previewDialog = find('preview-dialog');
    const viewer = bindBrowserViewer(previewDialog);
    const status = find('settings-status');
    const portalStatus = find('portal-status');
    let configuration;
    let projects = [];
    let profiles = [];
    let portalId;
    let steps = [];
    let success;
    let pick;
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

    function renderAudit(audit) {
        find('audit-empty').hidden = audit.length > 0;
        find('audit').replaceChildren(...audit.map((item) => node('li', [
            new Date(item.created * 1000).toLocaleString('pt-BR'),
            configuration.portals[item.portal]?.label || item.portal,
            projects.find((project) => project.id === item.project)?.name || 'Teste de configuração',
            browserMessage(item.result),
        ].join(' · '))));
    }

    async function load({ preserve = false } = {}) {
        try {
            const data = await request();
            if (!root.isConnected) return;
            configuration = data.configuration;
            projects = data.projects;
            find('enabled').checked = configuration.enabled;
            find('enabled').disabled = false;
            find('save').disabled = false;
            find('add-portal').disabled = false;
            const requestedProject = new URLSearchParams(location.search).get('project');
            const available = projects.filter((project) => !project.archived).map((project) => [project.id, project.name]);
            const selectedProject = [projectList.value, requestedProject, available[0]?.[0]].find(
                (item) => available.some(([id]) => id === item),
            );
            options(projectList, available, selectedProject, 'Selecione um projeto');
            find('project-fields').hidden = !available.length;
            find('project-empty').hidden = available.length > 0;
            options(portalList, portalOptions(), preserve ? portalId : '', 'Selecione um portal');
            if (!preserve || (portalId && !Object.hasOwn(configuration.portals, portalId))) selectPortal(undefined);
            renderGrants();
            renderAudit(data.audit);
            const diagnostics = data.diagnostics;
            status.textContent = [
                diagnostics.windows ? 'Windows' : 'Requer Windows',
                diagnostics.chrome ? 'Chrome disponível' : 'Chrome indisponível',
                diagnostics.playwright ? 'Playwright disponível' : 'Playwright indisponível',
                diagnostics.mcp ? 'SDK MCP disponível' : 'SDK MCP indisponível',
                diagnostics.keepass ? 'KeePass configurado' : 'KeePass sem perfis cadastrados',
            ].join(' · ');
        } catch (error) {
            status.textContent = actionMessage(error);
        }
    }

    function portalOptions() {
        return Object.entries(configuration.portals).map(([id, portal]) => [id, portal.label]);
    }

    function renderGrants() {
        const key = projectList.value;
        const grant = configuration.projects[key] || { public: false, portals: [] };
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
        find('grants').replaceChildren(...(items.length ? items : [node('p', 'Cadastre um portal para autorizar seu acesso.')]));
    }

    function changeGrant() {
        if (projectList.value) {
            configuration.projects[projectList.value] = {
                public: find('public').checked,
                portals: Array.from(find('grants').querySelectorAll('input:checked'), (value) => value.value),
            };
        }
    }

    async function persist(candidate, feedback) {
        if (saving || !configuration) return false;
        saving = true;
        find('save').disabled = true;
        feedback.textContent = 'Salvando…';
        try {
            await request({ action: 'save', configuration: candidate });
            await load({ preserve: true });
            feedback.textContent = 'Configuração salva.';
            return true;
        } catch (error) {
            feedback.textContent = actionMessage(error);
            return false;
        } finally {
            saving = false;
            find('save').disabled = false;
        }
    }

    function selectPortal(id) {
        portalId = id;
        const portal = id ? configuration.portals[id] : undefined;
        form.hidden = id === undefined;
        find('test').disabled = !portal;
        find('delete-portal').disabled = !portal;
        if (form.hidden) return;
        field('id').value = id || '';
        field('id').readOnly = Boolean(portal);
        field('label').value = portal?.label || '';
        field('url').value = portal?.url || '';
        field('origins').value = portal?.origins.join('\n') || '';
        field('policy').value = portal?.policy || 'approval';
        steps = portal?.steps ? structuredClone(portal.steps) : [newStep()];
        success = portal?.success ? structuredClone(portal.success) : { origin: '', target: blankTarget() };
        credentials('login', portal?.login);
        credentials('totp', portal?.totp);
        renderSteps();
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

    function configureTarget(container, label, target, picked) {
        const row = node('div');
        row.className = 'browser-target';
        const button = node('button', `Apontar ${label.toLowerCase()}`);
        button.type = 'button';
        button.className = 'primary-button secondary-button';
        button.addEventListener('click', () => void openPreview({ label, update: (result) => {
            Object.assign(target, result.target);
            picked(result);
            renderSteps();
        } }));
        row.append(inputLabel(label, target.selector, (value) => { target.selector = value; }, 'Seletor CSS'),
            inputLabel('Frames, separados por |', target.frame.join(' | '), (value) => {
                target.frame = value.split('|').map((item) => item.trim()).filter(Boolean);
            }), button);
        container.append(row);
    }

    function renderSteps() {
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
            header.append(node('strong', `Etapa ${index + 1}`), remove);
            section.append(header, inputLabel('Origem dos campos', step.origin, (value) => { step.origin = value; }, 'https://'),
                inputLabel('Origem de envio', step.destination, (value) => { step.destination = value; }, 'https://'));
            function gotTarget(result) {
                step.origin = result.origin;
                if (result.destination || !step.destination) step.destination = result.destination || result.origin;
            }
            for (const key of ['username', 'password', 'totp']) {
                step.fields[key] ??= blankTarget();
                configureTarget(section, fieldNames[key], step.fields[key], gotTarget);
            }
            configureTarget(section, fieldNames.submit, step.submit, gotTarget);
            parent.append(section);
        });
        const confirmation = find('success');
        confirmation.replaceChildren();
        confirmation.append(inputLabel('Origem após o login', success.origin, (value) => { success.origin = value; }, 'https://'));
        configureTarget(confirmation, 'Confirmação de login', success.target, (result) => { success.origin = result.origin; });
        find('add-step').disabled = steps.length >= 5;
    }

    function basePortal() {
        return {
            label: field('label').value.trim(),
            url: field('url').value.trim(),
            origins: field('origins').value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean),
        };
    }

    async function openPreview(selection) {
        const portal = basePortal();
        if (!portal.label || !portal.url || !portal.origins.length) {
            portalStatus.textContent = 'Preencha nome, endereço inicial e origens para abrir a prévia.';
            return;
        }
        pick = selection;
        if (previewDialog.open) return;
        const key = JSON.stringify(portal);
        const id = previewKey === key ? previewId : newBrowserViewerId();
        previewKey = key;
        previewId = id;
        find('pick-help').textContent = 'Abrindo o portal…';
        try {
            await request({ action: 'preview', viewer: id, portal });
            if (previewId !== id || !root.isConnected) {
                void request({ action: 'preview_view', viewer: id, operation: { action: 'close' } }).catch(() => {});
                return;
            }
            showPickHelp();
            viewer.open({
                send: (operation) => request({ action: 'preview_view', viewer: id, operation }),
                picking: () => Boolean(pick),
                selected(result) {
                    pick?.update(result);
                    pick = undefined;
                    showPickHelp('Campo registrado. Feche a prévia para editar os seletores.');
                },
            });
        } catch (error) {
            portalStatus.textContent = actionMessage(error);
        }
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

    find('reload').addEventListener('click', () => void load());
    find('enabled').addEventListener('change', () => { configuration.enabled = find('enabled').checked; });
    find('save').addEventListener('click', () => void persist(configuration, status));
    projectList.addEventListener('change', renderGrants);
    find('public').addEventListener('change', changeGrant);
    find('grants').addEventListener('change', changeGrant);
    portalList.addEventListener('change', () => selectPortal(portalList.value || undefined));
    find('add-portal').addEventListener('click', () => {
        portalList.value = '';
        selectPortal('');
        field('id').focus();
    });
    find('add-step').addEventListener('click', () => { steps.push(newStep()); renderSteps(); });
    find('preview').addEventListener('click', () => void openPreview());
    find('browse-preview').addEventListener('click', () => { pick = undefined; showPickHelp(); });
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
            portalStatus.textContent = 'Cofres carregados.';
        } catch (error) {
            portalStatus.textContent = actionMessage(error);
        }
    });
    for (const kind of ['login', 'totp']) {
        field(`${kind}_profile`).addEventListener('change', async () => {
            try {
                setEntries(kind, []);
                await loadEntries(kind);
            } catch (error) {
                portalStatus.textContent = actionMessage(error);
            }
        });
    }
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const id = field('id').value.trim();
        if (!portalId && Object.hasOwn(configuration.portals, id)) {
            portalStatus.textContent = 'Já existe um portal com esse identificador.';
            return;
        }
        const definition = {
            ...basePortal(), policy: field('policy').value, login: credential('login'), totp: credential('totp'), success,
            steps: steps.map((step) => ({
                ...step, fields: Object.fromEntries(Object.entries(step.fields).filter(([, target]) => target.selector.trim())),
            })),
        };
        if (await persist({ ...configuration, portals: { ...configuration.portals, [id]: definition } }, portalStatus)) {
            portalList.value = id;
            selectPortal(id);
        }
    });
    find('delete-portal').addEventListener('click', async () => {
        if (!portalId || !window.confirm(`Excluir o portal “${configuration.portals[portalId].label}” e revogar seus acessos?`)) return;
        const candidate = structuredClone(configuration);
        delete candidate.portals[portalId];
        for (const item of Object.values(candidate.projects)) item.portals = item.portals.filter((id) => id !== portalId);
        await persist(candidate, portalStatus);
    });
    find('test').addEventListener('click', async () => {
        if (!portalId) return;
        const button = find('test');
        button.disabled = true;
        portalStatus.textContent = browserMessage('running');
        try {
            let result = await request({ action: 'test', portal: portalId });
            while (result.status === 'running' && root.isConnected) {
                await new Promise((resolve) => setTimeout(resolve, 800));
                result = await request({ action: 'test_status', id: result.id });
            }
            if (root.isConnected) {
                portalStatus.textContent = browserMessage(result.reason || result.status);
                renderAudit((await request()).audit);
            }
        } catch (error) {
            portalStatus.textContent = actionMessage(error);
        } finally {
            button.disabled = !portalId;
        }
    });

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
