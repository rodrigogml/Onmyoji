import { bindProjectWorkspaceBrowser } from './project-workspace-browser.js';
import { showPortalNotification } from './portal-notifications.js';

let current;
let lifetime;

function mount(form, signal) {
    const find = key => form.querySelector('[data-specialist-' + key + ']');
    const enabled = form.elements.enabled;
    const path = form.elements.path;
    const fields = form.querySelector('fieldset');
    const save = form.querySelector('[type="submit"]');
    const status = find('status');
    const reload = find('reload');
    let snapshot;
    let roots = [];
    let pending = false;

    async function request(operation, body, cancel) {
        const options = { cache: 'no-store', redirect: 'error', mode: 'same-origin', headers: { Accept: 'application/json' },
            signal: AbortSignal.any([signal, AbortSignal.timeout(30000), ...(cancel ? [cancel] : [])]) };
        if (body) {
            options.headers['X-CSRF-Token'] = form.dataset.csrf;
            options.headers['Content-Type'] = 'application/json';
            options.method = 'POST';
            options.body = JSON.stringify(body);
        }
        const response = await fetch('/api/specialists/' + operation, options);
        const data = await response.json();
        if (!response.ok) {
            if (response.status === 409) throw new Error('A configuração mudou em outra sessão. Recarregue antes de salvar.');
            throw new Error(data?.error?.message || 'Verifique o Gateway e tente novamente.');
        }
        return data;
    }

    function sync() {
        const dirty = snapshot && (snapshot.enabled !== enabled.checked || JSON.stringify(snapshot.roots) !== JSON.stringify(roots));
        save.disabled = pending || !snapshot || !dirty || Boolean(path.value.trim());
        fields.disabled = pending || !snapshot;
        find('add').disabled = !path.value.trim();
        find('validate').disabled = Boolean(path.value.trim());
        find('refresh').disabled = Boolean(dirty || path.value.trim());
    }

    function changed() {
        find('roots').replaceChildren(...roots.map((root, index) => {
            const row = document.createElement('li');
            const label = document.createElement('span');
            label.textContent = root;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'primary-button secondary-button';
            remove.textContent = 'Remover';
            remove.setAttribute('aria-label', 'Remover ' + root);
            remove.onclick = () => { roots.splice(index, 1); changed(); path.focus(); };
            row.append(label, remove);
            return row;
        }));
        find('totals').textContent = 'Verifique as pastas para conferir os especialistas disponíveis.';
        find('problems').replaceChildren();
        find('updated').textContent = '';
        status.textContent = 'As alterações entram em vigor ao salvar.';
        sync();
    }

    async function load(operation) {
        if (pending) return;
        pending = true;
        sync();
        reload.hidden = true;
        status.textContent = operation === 'save' ? 'Salvando configurações…' : 'Consultando catálogo…';
        try {
            if (operation === 'refresh') await request('refresh', {});
            const checking = operation === 'validate';
            const data = checking ? await request('validate', {enabled: enabled.checked, roots})
                : await request('settings', operation === 'save' ? {enabled: enabled.checked, roots, revision: snapshot.revision} : null);
            if (signal.aborted) return;
            if (!checking) {
                snapshot = data;
                enabled.checked = data.enabled;
                roots = [...data.roots];
                path.value = '';
                changed();
            }
            find('totals').textContent = data.specialist_count + (data.specialist_count === 1 ? ' especialista · ' : ' especialistas · ')
                + data.work_count + (data.work_count === 1 ? ' trabalho' : ' trabalhos');
            find('updated').textContent = (checking ? 'Verificação sem salvar' : 'Última consulta') + ' · ' + new Date().toLocaleString('pt-BR');
            find('problems').replaceChildren(...data.diagnostics.map(item => {
                const row = document.createElement('li');
                row.textContent = [item.path, item.message].filter(Boolean).join(' · ');
                return row;
            }));
            if (checking && !enabled.checked) {
                status.textContent = 'Verificação concluída. Para usar o botão Especialistas e o @, habilite o recurso e salve.';
            } else if (checking && !snapshot.enabled) {
                status.textContent = 'Verificação concluída. Salve as configurações para ativar o botão Especialistas e o @.';
            } else {
                status.textContent = checking ? 'Verificação concluída. As alterações ainda não foram salvas.'
                    : data.enabled ? 'Catálogo habilitado.' : 'Especialistas desabilitados.';
            }
            if (operation === 'save') showPortalNotification({ kind: 'success', text: 'Configurações dos especialistas salvas.' });
        } catch (error) {
            if (signal.aborted) return;
            reload.hidden = false;
            status.textContent = error instanceof TypeError || error instanceof SyntaxError || error.name === 'TimeoutError'
                ? 'Não foi possível confirmar a operação. Verifique o Gateway e recarregue os valores.' : error.message;
        } finally {
            pending = false;
            sync();
        }
    }

    bindProjectWorkspaceBrowser(document.querySelector('[data-projects-workspace-dialog]'), find('browse'), {
        currentWorkspace: () => path.value.trim() || null,
        selectWorkspace(value) { path.value = value; sync(); find('add').focus(); },
        async request(_, {body, signal: cancel}) {
            const page = await request('browse', {path: body.workspace, ...(body.after ? {after:body.after} : {})}, cancel);
            return {...page, name: page.path, workspace: page.path, after: page.next_cursor ?? null,
                directories: page.directories.map(entry => ({...entry, workspace: entry.path}))};
        },
    });
    function add() {
        const value = path.value.trim();
        if (!value) return;
        if (!roots.includes(value)) roots.push(value);
        path.value = '';
        changed();
        path.focus();
    }
    path.addEventListener('input', sync);
    path.addEventListener('keydown', event => {
        if (event.key === 'Enter') { event.preventDefault(); add(); }
    });
    enabled.addEventListener('change', changed);
    find('add').onclick = add;
    find('validate').onclick = () => void load('validate');
    find('refresh').onclick = () => void load('refresh');
    reload.onclick = () => void load();
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (!save.disabled) void load('save');
    });
    void load();
}

function openSpecialistSettings() {
    const form = document.querySelector('[data-specialists-settings]');
    if (form === current) return;
    lifetime?.abort();
    current = form;
    if (form) {
        lifetime = new AbortController();
        mount(form, lifetime.signal);
    }
}

document.addEventListener('portal:section', openSpecialistSettings);
openSpecialistSettings();
