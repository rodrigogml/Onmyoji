const states = {
    ready: 'Compatível', missing: 'Ausente', incompatible: 'Incompatível',
    unknown: 'Não verificada', extra: 'Instalada',
};

function element(tag, text, role) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (role) node.setAttribute('role', role);
    return node;
}

function packageRow(item, headings) {
    const row = element('tr', '', 'row');
    const name = element('th', item.name, 'rowheader');
    name.scope = 'row';
    name.append(element('small', item.group));
    row.append(name);
    function cell(text) {
        const column = element('td', '', 'cell');
        column.dataset.label = headings[row.children.length];
        if (text) column.append(element('span', text));
        row.append(column);
        return column;
    }
    cell(item.version || '—');
    const rules = cell(item.rules.length ? '' : '—');
    for (const rule of item.rules) {
        const detail = element('div', rule.requirement.replace(/^[\w.-]+(?:\[[^\]]+\])?/, '') || 'Qualquer versão');
        if (rule.match === false) detail.dataset.state = 'incompatible';
        detail.append(element('small', rule.groups.join(' · ')));
        rules.append(detail);
    }
    cell(item.consumers);
    const optional = item.optional && item.state === 'missing';
    const state = cell(optional ? 'Opcional' : item.name === 'pip' && item.state === 'ready' ? 'Instalado' : states[item.state]);
    if (!optional) state.dataset.state = item.state;
    return row;
}

function mountPython(root) {
    const field = key => root.querySelector('[data-py-' + key + ']');
    const targets = [...root.querySelectorAll('[data-py-target]')];
    const table = root.querySelector('#python-packages');
    const headings = [...table.querySelectorAll('th')].map(th => th.textContent);
    const dialog = field('confirm');
    const endpoint = '?section=python&api=python';
    let state, choices = [], pending, timer, busy = false, limit = 50, disposed = false;
    let locatePush = new URL(location.href).searchParams.get('component') === 'push';
    const running = job => ['queued', 'running'].includes(job?.status);
    const current = () => !disposed && root.isConnected;

    async function request(action, fields = {}) {
        const post = !['status', 'installation'].includes(action);
        const options = { cache: 'no-store', headers: { Accept: 'application/json' } };
        if (post) {
            options.method = 'POST';
            options.headers['Content-Type'] = 'application/json';
            options.headers['X-CSRF-Token'] = root.dataset.csrf;
            options.body = JSON.stringify({ action, ...fields });
        }
        const response = await fetch(endpoint + (post ? '' : '&view=' + action), options);
        const result = await response.json().catch(() => null);
        if (response.status === 401) throw new Error('A sessão expirou. Entre novamente no painel.');
        if (!response.ok || !result?.ok) {
            throw new Error(result?.message || 'Não foi possível consultar o painel. Atualize a tela antes de tentar novamente.');
        }
        return result.data;
    }

    function notify(message = '', error = false) {
        const status = field('status');
        status.hidden = !message;
        status.dataset.state = error ? 'error' : '';
        status.textContent = message;
        if (error) status.scrollIntoView({ block: 'nearest' });
    }

    function controls() {
        const blocked = busy || !state || running(state.installation);
        field('refresh').disabled = busy;
        field('diagnose').disabled = blocked;
        field('discover').disabled = blocked || !state?.can_select;
        field('save').disabled = blocked || !field('candidate').value || (field('mode').value === 'isolated' && !choices.find(item => item.id === field('candidate').value)?.venv);
        field('mode').disabled = field('candidate').disabled = field('cancel').disabled = blocked;
        for (const button of targets) {
            const target = button.dataset.pyTarget;
            button.disabled = blocked || !state.actions.includes(target);
            if (target === 'venv' || target === 'pip') button.hidden = !state?.actions.includes(target);
        }
    }

    function inventory(reset = true) {
        if (!state) return;
        if (reset) limit = 50;
        const filter = field('filter').value;
        const needle = field('search').value.trim().toLocaleLowerCase();
        let items = state.packages;
        if (filter === 'installed') {
            const extra = state.other.map(([name, version]) => ({
                name, version, group: 'Fora do catálogo', state: 'extra', consumers: '—', rules: [],
            }));
            items = items.filter(item => item.version).concat(extra).sort((a, b) => a.name.localeCompare(b.name));
        }
        const found = items.filter(item => {
            if (filter === 'pending' && (item.optional || item.state === 'ready')) return false;
            if (filter === 'incompatible' && item.state !== filter) return false;
            if (filter === 'optional' && !item.optional) return false;
            return [item.name, item.group, item.consumers, ...item.rules.flatMap(rule => rule.groups)]
                .join(' ').toLocaleLowerCase().includes(needle);
        });
        table.tBodies[0].replaceChildren(...found.slice(0, limit).map(item => packageRow(item, headings)));
        table.parentElement.hidden = !found.length;
        field('more').hidden = limit >= found.length;
        let message = found.length ? 'Exibindo ' + Math.min(found.length, limit) + ' de ' + found.length + '.' : 'Nenhuma biblioteca encontrada.';
        if (filter === 'installed' && state.other_count > state.other.length) {
            message += ' Consulta limitada a ' + state.other.length + ' bibliotecas fora do catálogo.';
        }
        field('results').textContent = message;
    }

    function displayJob(job) {
        clearTimeout(timer);
        field('job').hidden = !job;
        if (!job) return;
        const active = running(job);
        field('job').dataset.state = job.status === 'success' ? 'ready' : job.status;
        field('job').querySelector('progress').hidden = !active;
        field('message').textContent = job.message + (job.status === 'success' && job.namespace === 'python'
            ? ' Reinicie o daemon para carregar as alterações.' : '');
        field('restart').hidden = job.status !== 'success' || job.namespace !== 'python';
        if (active) timer = setTimeout(poll, 2000);
    }

    async function refresh() {
        const snapshot = await request('status');
        if (!current()) return;
        state = snapshot;
        field('choice').hidden = true;
        field('checks').replaceChildren();
        const isolated = state.mode === 'isolated';
        const mode = isolated ? 'Ambiente isolado' : 'Python global';
        field('summary').textContent = mode + ' · ' + (state.version ? (isolated ? 'Python ' : 'Versão ') + state.version
            : state.creating ? 'Aguardando criação' : 'Indisponível');
        const basic = state.coverage.all;
        field('count').textContent = basic ? (state.pip ? 'pip disponível' : 'pip ausente') + ' · '
            + basic.ready + ' de ' + basic.total + ' bibliotecas básicas compatíveis' : '';
        for (const label of root.querySelectorAll('[data-py-coverage]')) {
            const group = label.dataset.pyCoverage;
            const coverage = state.coverage[group];
            label.hidden = !coverage;
            if (!coverage) continue;
            const prefix = ['cpu', 'gpu'].includes(group) ? group.toUpperCase() + ' · ' : '';
            label.textContent = prefix + coverage.ready + '/' + coverage.total + ' compatíveis';
            label.dataset.state = coverage.ready === coverage.total ? 'ready' : 'missing';
        }
        field('executable').textContent = state.executable || 'Nenhum interpretador selecionado';
        field('base-label').hidden = field('base').hidden = !isolated;
        field('base').textContent = state.configured || 'Não selecionado';
        field('original-label').hidden = field('original').hidden = !isolated || !state.base || state.base === state.configured;
        field('original').textContent = state.base || '';
        field('issue').hidden = !state.issue;
        field('issue').textContent = state.issue || '';
        field('environment').textContent = !isolated
            ? 'O Python global é compartilhado. Alterações podem afetar outros programas.'
            : state.creating ? 'Crie apenas o ambiente ou escolha uma preparação para criá-lo junto com as bibliotecas.'
            : 'As bibliotecas ficam no ambiente exclusivo desta instância.';
        if (state.actions.includes('pip')) field('environment').textContent += ' Prepare o pip antes de instalar bibliotecas.';
        inventory();
        displayJob(state.installation);
    }

    async function run(message, operation) {
        if (busy || !current()) return;
        busy = true;
        controls();
        notify(message);
        try {
            const result = await operation();
            if (current()) notify(result);
        } catch (error) {
            if (!current()) return;
            notify(error instanceof TypeError ? 'A conexão falhou. Atualize a tela antes de repetir a operação.' : error.message, true);
            if (!state) field('summary').textContent = 'Consulta indisponível';
        } finally {
            busy = false;
            if (current()) {
                controls();
                if (locatePush && state) {
                    locatePush = false;
                    const button = targets.find(item => item.dataset.pyTarget === 'push');
                    if (!button.disabled) button.focus();
                }
            }
        }
    }

    function poll() {
        if (!current()) return;
        if (busy) {
            timer = setTimeout(poll, 2000);
            return;
        }
        void run('', async () => {
            const { installation } = await request('installation');
            if (!current()) return;
            state.installation = installation;
            displayJob(installation);
            if (!running(installation)) await refresh();
        });
    }

    function choose() {
        const candidate = choices.find(item => item.id === field('candidate').value);
        const isolated = field('mode').value === 'isolated';
        let detail = 'Nenhuma instalação compatível encontrada. O servidor precisa de Python 3.11 ou superior.';
        if (candidate) {
            detail = candidate.path + ' · ';
            if (isolated) detail += candidate.venv
                ? 'O Python-base será usado na próxima criação. Um ambiente existente é preservado.'
                : 'Esta instalação não possui venv e ensurepip para criar o ambiente.';
            else detail += 'Os serviços passarão a usar este Python. Salvar não instala pacotes.';
        }
        field('explanation').textContent = detail;
        controls();
    }

    function checkRevision(result) {
        if (result.revision !== state.revision) throw new Error('O ambiente mudou. Atualize a tela e confira a seleção.');
    }

    field('discover').addEventListener('click', () => run('Procurando instalações de Python…', async () => {
        const result = await request('discover');
        if (!current()) return;
        checkRevision(result);
        choices = result.candidates;
        field('candidate').replaceChildren(...choices.map(item =>
            new Option('Python ' + item.version + ' · ' + item.path, item.id, false, item.path === state.configured)));
        field('mode').value = state.mode;
        field('choice').hidden = false;
        choose();
    }));
    field('cancel').addEventListener('click', () => {
        field('choice').hidden = true;
        field('discover').focus();
    });
    field('mode').addEventListener('change', choose);
    field('candidate').addEventListener('change', choose);

    function confirmChange(action, fields, title, detail, destination, global) {
        if (busy || running(state.installation) || dialog.open) return;
        pending = { action, fields: { ...fields, revision: state.revision, confirm: true } };
        dialog.returnValue = '';
        field('title').textContent = title;
        field('detail').textContent = detail;
        field('destination').textContent = destination;
        field('warning').hidden = !global;
        field('ack').checked = false;
        field('ack').required = global;
        field('accept').textContent = action === 'select' ? 'Salvar seleção' : 'Iniciar preparo';
        field('accept').disabled = global;
        dialog.showModal();
    }
    field('ack').addEventListener('change', () => { field('accept').disabled = !field('ack').checked; });
    field('save').addEventListener('click', () => {
        const candidate = choices.find(item => item.id === field('candidate').value);
        const mode = field('mode').value;
        if (!candidate || (mode === 'isolated' && !candidate.venv)) return;
        confirmChange('select', { candidate: candidate.id, mode }, 'Alterar o ambiente Python?',
            mode === 'global' ? 'A instância passará a usar o Python global. Confira as bibliotecas antes de reiniciar o daemon.'
                : 'A instância usará o ambiente isolado. Se ele já existe, a base escolhida só será usada em uma nova criação.',
            'Python ' + candidate.version + ' · ' + candidate.path, mode === 'global');
    });
    for (const button of targets) button.addEventListener('click', () => {
        const target = button.dataset.pyTarget;
        const recipe = button.closest('.python-recipe');
        let name = recipe?.querySelector('strong').textContent || button.textContent;
        if (target === 'cpu' || target === 'gpu') name += ' · ' + button.textContent;
        let detail = recipe?.querySelector('p').textContent || (target === 'pip'
            ? 'O instalador será preparado com o ensurepip deste interpretador.'
            : 'Cria o ambiente da instância com o pip. As bibliotecas podem ser instaladas depois.');
        if (recipe) detail += (state.creating ? ' O ambiente será criado antes da instalação.' : '')
            + ' O preparo pode baixar e atualizar dependências. Você pode sair desta página e acompanhar o resultado ao voltar.';
        confirmChange('prepare', { target }, name, detail, state.executable, state.mode === 'global');
    });
    dialog.addEventListener('close', () => {
        const change = pending;
        pending = null;
        if (!change || dialog.returnValue !== 'confirm' || !current()) return;
        change.fields.global_ack = field('ack').checked;
        const saving = change.action === 'select';
        void run(saving ? 'Salvando seleção…' : 'Solicitando preparo…', async () => {
            const result = await request(change.action, change.fields);
            if (!current()) return;
            if (saving) {
                await refresh();
                return 'Seleção salva. Confira as bibliotecas antes de reiniciar o daemon.';
            }
            field('choice').hidden = true;
            field('checks').replaceChildren();
            state.installation = result.installation;
            displayJob(result.installation);
            field('job').scrollIntoView({ block: 'nearest' });
        });
    });

    field('diagnose').addEventListener('click', () => run('Verificando o ambiente e as dependências…', async () => {
        field('checks').replaceChildren();
        const result = await request('diagnose');
        if (!current()) return;
        checkRevision(result);
        for (const check of result.checks) {
            const item = element('li');
            const detail = element('div');
            const description = element('p', check.detail);
            description.className = 'form-field-hint';
            detail.append(element('strong', check.label), description);
            const status = element('span', check.ok ? 'OK' : check.optional ? 'Opcional' : 'Verificar');
            status.dataset.state = check.ok ? 'ready' : check.optional ? '' : 'missing';
            item.append(detail, status);
            const target = targets.find(button => button.dataset.pyTarget === check.target);
            if (target) {
                const action = element('button', 'Preparar');
                action.type = 'button';
                action.setAttribute('aria-label', 'Preparar ' + check.label);
                action.className = 'primary-button secondary-button';
                action.addEventListener('click', () => target.click());
                detail.append(action);
            }
            field('checks').append(item);
        }
        const count = result.checks.filter(check => !check.ok && !check.optional).length;
        return count ? 'Diagnóstico concluído. ' + (count === 1 ? 'Um item precisa' : count + ' itens precisam') + ' de atenção.'
            : 'Diagnóstico concluído. Os itens obrigatórios passaram nas verificações.';
    }));
    field('search').addEventListener('input', () => inventory());
    field('filter').addEventListener('change', () => inventory());
    field('more').addEventListener('click', () => { limit += 50; inventory(false); });
    field('refresh').addEventListener('click', () => run('Atualizando o ambiente…', refresh));
    void run('', refresh);
    return () => { disposed = true; clearTimeout(timer); };
}

let mounted, dispose;
function activate() {
    const root = document.querySelector('[data-python-maintenance]');
    if (mounted === root) return;
    dispose?.();
    mounted = root;
    dispose = root ? mountPython(root) : null;
}
document.addEventListener('portal:section', activate);
activate();
