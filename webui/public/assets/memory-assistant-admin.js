import { bindMemoryAssistant, clientId, sessionLinks, sessionPath } from './memory-assistant.js';

export function bindAssistantAdmin(root, element, refreshCatalog) {
    const config = element('panel-configuracoes'), admin = element('panel-assistente'), diagnosis = element('panel-diagnostico');
    const form = element('agent-options'), model = element('agent-model'), save = form.querySelector('button[type=submit]');
    const owner = element('telegram-owner'), project = element('telegram-project');
    const edited = () => settings && (model.value.trim() !== settings.model || project.value !== (settings.telegram_project || '')
        || owner.value.trim() !== (settings.telegram_owner || ''));
    const panels = [form, admin, diagnosis];
    let settings, disposed = false, changed = false, serial = 0;
    async function request(path, body, method = body === undefined ? 'GET' : 'POST', {timeoutMs = 15000} = {}) {
        const binary = body instanceof Blob;
        const headers = {Accept:'application/json'};
        if (body !== undefined) {
            headers['Content-Type'] = binary ? 'application/octet-stream' : 'application/json';
            headers['X-CSRF-Token'] = root.dataset.memoryCsrf;
        }
        const result = await fetch(path, {
            method, credentials:'same-origin', cache:'no-store', headers,
            body:binary ? body : JSON.stringify(body), signal:AbortSignal.timeout(timeoutMs),
        });
        const reply = await result.json().catch(() => null);
        if (!result.ok || !reply) throw Object.assign(new Error(), {detail: reply?.error?.message, status:result.status});
        return reply;
    }

    const assistant = bindMemoryAssistant(root, {request, onChange:() => { changed = true; }, onClose() {
        if (disposed) return;
        if (changed) refreshCatalog();
        changed = false;
        void load();
    }});
    function open(event) {
        if (disposed) return;
        void assistant.open(event.detail);
    }
    root.addEventListener('memory:open', open);

    function status(panel, message) {
        panel.querySelector('[data-ma-status]').textContent = message;
    }
    function display(data) {
        for (const panel of panels) {
            if (panel === form) continue;
            const scope = panel.querySelector('[data-ma-scope]');
            const selected = scope.value;
            scope.replaceChildren(new Option('Global', ''));
            for (const project of data.projects) scope.add(new Option(project.name, project.id));
            if (data.projects.some(item => item.id === selected)) scope.value = selected;
            scope.disabled = !data.enabled;
            for (const button of panel.querySelectorAll('[data-ma-open]')) {
                button.disabled = !data.enabled;
                button.onclick = () => {
                    const options = {mode:button.dataset.maOpen};
                    if (scope.value) options.project = scope.value;
                    void assistant.open(options, button);
                };
            }
            status(panel, data.enabled ? '' : 'Ative o MCP de memória para conversar com o agente.');
        }
        const recent = element('sessions');
        recent.replaceChildren();
        if (data.enabled) {
            recent.append(...sessionLinks(data.sessions, id => assistant.open({id})));
            if (!data.sessions.length) recent.textContent = 'Nenhum diálogo recente.';
        }
        const list = element('assistant-metrics');
        list.replaceChildren();
        for (const [key, title] of Object.entries({sessions:'Conversas', runs:'Análises', average_ms:'Tempo médio',
            failures:'Falhas', approved:'Aprovações', rejected:'Descartes'})) {
            const row = document.createElement('div'), label = document.createElement('dt'), value = document.createElement('dd');
            const count = data.metrics[key] ?? 0;
            label.textContent = title;
            value.textContent = key === 'average_ms' ? (count / 1000).toLocaleString('pt-BR') + ' s' : count.toLocaleString('pt-BR');
            row.append(label, value);
            list.append(row);
        }
        if (!edited()) {
            settings = data.settings;
            model.value = settings.model;
            owner.value = settings.telegram_owner || '';
            project.replaceChildren(new Option('Sem vínculo', ''));
            for (const entry of data.projects) project.add(new Option(entry.name, entry.id));
            project.value = settings.telegram_project || '';
            model.disabled = owner.disabled = project.disabled = false;
            save.disabled = true;
            status(form, '');
        }
    }
    async function load() {
        if (disposed || root.hasAttribute('data-maintenance-only') || (config.hidden && admin.hidden && diagnosis.hidden)) return;
        const token = ++serial;
        try {
            const data = await request(sessionPath);
            if (!disposed && token === serial) display(data);
        } catch (failure) {
            if (!disposed && token === serial) {
                for (const panel of panels) status(panel, failure.detail || 'O agente está indisponível. Verifique o Gateway.');
            }
        }
    }
    form.oninput = () => {
        save.disabled = !edited();
        owner.required = Boolean(project.value);
        project.required = Boolean(owner.value.trim());
    };
    form.onsubmit = async event => {
        event.preventDefault();
        if (!settings || save.disabled) return;
        save.disabled = model.disabled = owner.disabled = project.disabled = true;
        try {
            settings = await request(sessionPath, {action:'configure', client_id:clientId(), revision:settings.revision,
                model:model.value.trim(), telegram_owner:owner.value.trim(), telegram_project:project.value});
            model.value = settings.model;
            status(form, 'Preferências do agente salvas.');
        } catch (failure) {
            if (failure.status === 409) {
                settings = null;
                await load();
            }
            status(form, failure.detail || 'Não foi possível salvar as preferências.');
        } finally {
            model.disabled = owner.disabled = project.disabled = !settings;
            form.oninput();
        }
    };
    return {load, dispose() {
        disposed = true;
        root.removeEventListener('memory:open', open);
        assistant.dispose();
    }};
}
