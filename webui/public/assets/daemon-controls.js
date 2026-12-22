import { showPortalNotification as notify } from './portal-notifications.js';

const states = { running: 'Em execução', degraded: 'Com falhas', stopped: 'Parado', unresponsive: 'Sem resposta confirmada', not_installed: 'Não instalado' };
const serviceStates = { running: 'Em execução', starting: 'Iniciando', stopping: 'Parando', stopped: 'Parado', failed: 'Falha' };
const services = { telegram: 'Gateway Telegram', 'mini-apps': 'Mini Apps', callbacks: 'Callbacks',
    'btg-payments-monitor': 'Monitor de pagamentos BTG', gateway: 'Gateway HTTP',
    'cloudflare-management': 'Gestão Cloudflare', 'task-scheduler': 'Agendador' };
const actions = { start: 'Iniciar', stop: 'Parar', restart: 'Reiniciar' };
const jobs = { queued: 'Solicitada', running: 'Em execução', success: 'Concluída', error: 'Falhou' };
let dispose;

export function initializeDaemon(view) {
    dispose?.();
    const root = view?.querySelector('[data-daemon-controls]');
    if (!root) return;
    let timer, reading = false, sending = false, selected, opener, lastReply, observedJob;
    let initialJob = true;
    const controller = new AbortController();
    const dialog = root.querySelector('#daemon-confirm');
    const status = root.querySelector('[data-daemon-status]');
    const refresh = root.querySelector('[data-daemon-refresh]');
    const confirm = root.querySelector('[data-daemon-confirm]');
    const buttons = [...root.querySelectorAll('[data-daemon-open]')];
    const text = (selector, value) => { root.querySelector(selector).textContent = value ?? 'Indisponível'; };
    const busy = (button, value) => {
        button.disabled = value;
        button.toggleAttribute('data-portal-busy', value);
        button.setAttribute('aria-busy', String(value));
    };
    const date = value => value ? new Date(value * 1000).toLocaleString('pt-BR') : 'Indisponível';
    const active = job => ['queued', 'running'].includes(job?.status);

    async function api(action) {
        const request = new AbortController();
        const timeout = setTimeout(() => request.abort(), action ? 25000 : 18000);
        const abort = () => request.abort();
        controller.signal.addEventListener('abort', abort, { once: true });
        try {
            const response = await fetch('?section=daemon&api=daemon', {
                method: action ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store', signal: request.signal,
                headers: { Accept: 'application/json', ...(action ? { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.daemonCsrf } : {}) },
                ...(action ? { body: JSON.stringify({ action, confirm: true }) } : {}),
            });
            const reply = await response.json();
            if (!reply.ok) throw new Error(reply.message || 'Não foi possível consultar o controle do daemon.');
            return reply;
        } finally {
            clearTimeout(timeout);
            controller.signal.removeEventListener('abort', abort);
        }
    }

    function render(reply) {
        lastReply = reply;
        const state = reply.state;
        const pending = active(reply.job);
        const blocked = sending || pending || reply.update_busy || reply.recovery_pending || !state.installed;
        text('#daemon-state-kpi dd', pending ? ({ start: 'Iniciando', stop: 'Parando', restart: 'Reiniciando' }[reply.job.action] || 'Manutenção da memória') : states[state.state] || 'Indisponível');
        text('#daemon-mode-kpi dd', state.mode === 'service' ? 'Serviço' : 'Processo');
        const seconds = state.uptime;
        text('#daemon-uptime-kpi dd', seconds == null ? 'Indisponível' : seconds < 60 ? `${seconds} s` : seconds < 3600 ? `${Math.floor(seconds / 60)} min` : `${Math.floor(seconds / 3600)} h ${Math.floor(seconds % 3600 / 60)} min`);
        for (const field of ['version', 'installed_version', 'pid']) text(`[data-daemon-field="${field}"]`, state[field]);
        text('[data-daemon-field="reachable"]', state.reachable ? 'Respondendo' : 'Sem resposta confirmada');
        text('[data-daemon-field="service_active"]', state.mode !== 'service' ? 'Não utilizado' : state.service_active ? 'Ativo' : 'Inativo ou indisponível');
        text('[data-daemon-field="linked"]', state.mode !== 'service' ? 'Não utilizado' : state.linked ? 'Confirmado' : 'Sem confirmação');
        text('[data-daemon-field="restart_pending"]', !state.reachable ? 'Sem confirmação' : state.restart_pending ? 'Reinício pendente' : 'Carregadas');
        text('[data-daemon-field="started_at"]', date(state.started_at));
        text('[data-daemon-block]', !state.installed ? 'Para instalar o daemon, execute python -B setupOnmyoji.py --install-daemon na instância. Depois, atualize esta página.'
            : reply.recovery_pending ? 'Conclua a recuperação em Atualização do sistema antes de controlar o daemon.'
            : reply.update_busy && !pending ? 'Há uma atualização em andamento. Aguarde sua conclusão.'
            : pending ? 'Aguarde a conclusão da operação em andamento.' : '');
        root.querySelector('[data-daemon-block]').hidden = !root.querySelector('[data-daemon-block]').textContent;
        for (const button of buttons) {
            const action = button.dataset.daemonOpen;
            button.hidden = action === 'start' ? state.active : !state.active;
            busy(button, pending && action === reply.job.action);
            button.disabled = blocked;
        }
        const rows = state.services.map(service => {
            const row = document.createElement('tr');
            const name = document.createElement('th');
            name.scope = 'row';
            name.textContent = services[service.name] || service.name;
            const value = document.createElement('td');
            value.textContent = !service.enabled ? 'Desabilitado' : serviceStates[service.state] || 'Indisponível';
            row.append(name, value);
            return row;
        });
        root.querySelector('#daemon-services tbody').replaceChildren(...rows);
        root.querySelector('[data-daemon-services-empty]').hidden = rows.length > 0;
        const job = reply.job;
        text('[data-daemon-job-status]', job?.message || 'Nenhuma operação registrada pelo painel.');
        const maintenance = {memory_migrate: 'Migrar memória', memory_prepare: 'Preparar busca híbrida', memory_rebuild: 'Reconstruir índice'};
        text('[data-daemon-job-action]', actions[job?.action] || maintenance[job?.action] || '—');
        text('[data-daemon-job-result]', jobs[job?.status] || '—');
        text('[data-daemon-job-time]', job ? date(job.created) : '—');
        if (job && !pending && !initialJob && observedJob !== `${job.id}:${job.status}`) {
            notify({ kind: job.status === 'success' ? 'success' : 'error', text: job.message }, { key: 'daemon-control-result' });
        }
        observedJob = job ? `${job.id}:${job.status}` : null;
        initialJob = false;
        status.textContent = `Estado consultado em ${new Date().toLocaleTimeString('pt-BR')}.`;
    }

    function schedule() {
        clearTimeout(timer);
        if (root.isConnected && !controller.signal.aborted && !document.hidden) timer = setTimeout(read, active(lastReply?.job) ? 2500 : 10000);
    }

    async function read() {
        if (reading || sending || !root.isConnected || controller.signal.aborted) return;
        reading = true;
        busy(refresh, true);
        try {
            const reply = await api();
            if (root.isConnected && !controller.signal.aborted) render(reply);
        } catch (error) {
            if (!controller.signal.aborted && root.isConnected) {
                status.textContent = (error.name === 'Error' ? `${error.message} ` : 'Sem conexão com o controle. ')
                    + 'Aguardando reconexão para confirmar o estado. Se o daemon foi parado e o acesso dependia dele, use o endereço local do painel Web.';
                for (const button of buttons) button.disabled = true;
            }
        } finally {
            reading = false;
            busy(refresh, false);
            schedule();
        }
    }

    for (const button of buttons) button.addEventListener('click', () => {
        selected = button.dataset.daemonOpen;
        opener = button;
        text('#daemon-confirm-title', `${actions[selected]} daemon?`);
        text('[data-daemon-confirm-message]', selected === 'start' ? 'O daemon e os módulos habilitados serão iniciados.'
            : selected === 'stop' ? 'O daemon e seus módulos serão parados. Para retomar o acesso remoto, pode ser necessário iniciar pelo painel Web local.'
            : 'O daemon e os módulos habilitados serão reiniciados. A conclusão exige confirmar uma nova execução.');
        text('[data-daemon-confirm-error]', '');
        dialog.showModal();
    });
    dialog.addEventListener('close', () => { if (opener?.isConnected && !opener.disabled) opener.focus(); });
    confirm.addEventListener('click', async () => {
        if (sending || !actions[selected]) return;
        sending = true;
        clearTimeout(timer);
        busy(confirm, true);
        for (const button of buttons) button.disabled = true;
        dialog.close();
        status.textContent = 'Enviando a operação. Aguardando confirmação do controle…';
        try {
            const reply = await api(selected);
            if (!root.isConnected || controller.signal.aborted) return;
            if (lastReply) render({ ...lastReply, job: reply.job });
        } catch (error) {
            if (!controller.signal.aborted) notify({ kind: 'error', text: error.name === 'AbortError'
                ? 'A conexão caiu antes da confirmação. Consulte a última operação antes de repetir o comando.' : error.message }, { key: 'daemon-control-result' });
        } finally {
            sending = false;
            busy(confirm, false);
            void read();
        }
    });
    refresh.addEventListener('click', read);
    const visibility = () => { if (!document.hidden) void read(); else clearTimeout(timer); };
    document.addEventListener('visibilitychange', visibility);
    dispose = () => {
        clearTimeout(timer);
        controller.abort();
        document.removeEventListener('visibilitychange', visibility);
    };
    void read();
}
