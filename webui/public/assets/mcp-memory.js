(() => {
    const pageSize = 20;
    const endpoint = '/?section=mcp-memory&api=memory';
    let mounted;

    function message(element, text = '') {
        element.textContent = text;
        element.hidden = !text;
    }

    async function call(csrf, action, params) {
        let response;
        try {
            response = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify({ csrf, action, ...params }),
                cache: 'no-store',
                signal: AbortSignal.timeout(30000),
            });
        } catch {
            throw new Error('Sem resposta do portal. Verifique a conexão e consulte o estado atual antes de repetir uma alteração.');
        }
        const reply = await response.json().catch(() => null);
        if (response.ok && reply?.ok === true) return reply.data;
        const fallback = response.status === 401 ? 'Sessão expirada. Entre novamente no portal.' : 'Não foi possível concluir a operação.';
        const error = new Error(typeof reply?.message === 'string' ? reply.message : fallback);
        error.code = reply?.code;
        throw error;
    }

    function settings(element, request) {
        const form = element('settings-form');
        const fields = element('settings-fields');
        const enabled = element('enabled');
        const hybrid = element('hybrid');
        const vectorStatus = element('vector-status');
        const prepare = element('prepare');
        const rebuild = element('rebuild');
        let installed = false;
        let blocked = true;
        const limit = element('max-results');
        const save = element('save-settings');
        const reload = element('reload-settings');
        const status = element('settings-status');
        const errorBox = element('settings-error');
        const conflict = element('settings-conflict');
        let saved, latest;
        let started = false;
        let busy = false;
        let stale = false;

        function updateControls() {
            const changed = Boolean(saved) && (enabled.checked !== saved.enabled
                || limit.valueAsNumber !== saved.max_results || hybrid.checked !== saved.hybrid);
            fields.disabled = busy || !saved;
            prepare.disabled = rebuild.disabled = busy || blocked || !saved || stale || changed;
            element('vector-draft').hidden = !changed;
            hybrid.disabled = !installed && !saved?.hybrid;
            save.disabled = busy || stale || !saved || !limit.validity.valid
                || (enabled.checked === saved.enabled && limit.valueAsNumber === saved.max_results
                    && hybrid.checked === saved.hybrid);
            reload.disabled = busy;
            form.setAttribute('aria-busy', String(busy));
        }

        function displaySaved(value, applyFields) {
            saved = value;
            message(element('enabled-state'), saved.enabled ? 'Ativo' : 'Inativo');
            element('config-state').hidden = false;
            if (applyFields) {
                enabled.checked = saved.enabled;
                hybrid.checked = saved.hybrid;
                limit.value = saved.max_results;
            }
        }

        function index(state) {
            installed = state.installed;
            blocked = state.busy || state.recovery;
            prepare.textContent = installed ? 'Reinstalar e ativar modelo' : 'Preparar e ativar busca híbrida';
            rebuild.hidden = !installed;
            message(vectorStatus, installed
                ? 'Modelo local instalado. ' + state.indexed + ' de ' + state.active + ' instruções ativas com vetor.'
                : 'Modelo local ainda não instalado. A preparação é opcional e exige conexão para o download.');
            updateControls();
        }

        async function load() {
            busy = true;
            reload.hidden = true;
            message(errorBox);
            message(status, 'Carregando configuração…');
            updateControls();
            try {
                const value = await request('status');
                message(status);
                if (stale) {
                    latest = value;
                    message(element('enabled-state'), value.enabled ? 'Ativo' : 'Inativo');
                    element('settings-current').textContent = `Configuração atual: ${value.enabled ? 'ativa' : 'inativa'}, limite ${value.max_results}, busca ${value.hybrid ? 'híbrida' : 'textual'}.`;
                    conflict.hidden = false;
                    element('use-settings').focus();
                } else {
                    displaySaved(value, true);
                }
            } catch (error) {
                message(status);
                message(errorBox, error.message);
                reload.hidden = false;
            } finally {
                busy = false;
                updateControls();
            }
        }

        function resolveConflict(applyFields) {
            displaySaved(latest, applyFields);
            stale = false;
            conflict.hidden = true;
            message(status, applyFields ? 'Valores atuais carregados.' : 'Revise os valores e salve para aplicar suas alterações.');
            updateControls();
            enabled.focus();
        }

        reload.addEventListener('click', load);
        element('use-settings').addEventListener('click', () => resolveConflict(true));
        element('keep-settings').addEventListener('click', () => resolveConflict(false));
        form.addEventListener('input', () => {
            message(status);
            updateControls();
        });
        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (save.disabled) return;
            const activationChanged = enabled.checked !== saved.enabled;
            const input = { enabled: enabled.checked, hybrid: hybrid.checked, max_results: limit.valueAsNumber, revision: saved.revision };
            busy = true;
            updateControls();
            message(errorBox);
            message(status, 'Salvando configuração…');
            try {
                displaySaved(await request('save', input), true);
                message(status, activationChanged
                    ? 'Configuração salva. O Gateway aplica a mudança em um ponto seguro. Reabra uma sessão nativa do Codex que já esteja aberta.'
                    : 'Configuração salva.');
            } catch (error) {
                message(status);
                message(errorBox, error.message);
                if (error.code === 'stale_revision') {
                    stale = true;
                    reload.textContent = 'Carregar configuração atual';
                    reload.hidden = false;
                }
            } finally {
                busy = false;
                updateControls();
            }
        });

        return {
            index,
            open() {
                if (started) return;
                started = true;
                void load();
            },
            reload() {
                if (started) void load();
            },
        };
    }

    const origins = {automatic: 'Automática', review: 'Revisada', operator: 'Manual', legacy: 'Legada',
        consolidation: 'Consolidada', assistant: 'Assistente de memória'};
    const operations = {create: 'Criação', revise: 'Edição', restore: 'Restauração', revoke: 'Desativação',
        migration: 'Migração', import: 'Importação'};
    const when = raw => raw ? new Date(raw.replace(' ', 'T') + 'Z').toLocaleString('pt-BR') : 'Data não registrada';

    function catalog(element, request) {
        const form = element('search-form');
        const input = element('query');
        const table = element('results');
        const status = element('results-status');
        const errorBox = element('results-error');
        const retry = element('retry-results');
        const clear = element('clear-search');
        const previous = element('previous');
        const next = element('next');
        const pager = element('pagination');
        const rows = element('table').tBodies[0];
        const template = element('row-template');
        rows.id = 'memory-rows';
        let location = { query: '', offset: 0 };
        let projects = {};
        const scope = value => value ? projects[value] || 'Projeto indisponível' : 'Toda a instância';
        const describe = details => [scope(details.scope), details.active ? 'Ativa' : 'Desativada',
            'v' + details.version].join(' · ');
        let retryPage;
        let started = false;
        let loading = false;

        function updateClear() {
            clear.disabled = loading || (!input.value && !location.query && !retryPage?.target.query);
        }

        function render(entries, details) {
            const fragment = document.createDocumentFragment();
            for (const item of entries) {
                const row = template.content.cloneNode(true);
                row.querySelector('[data-memory-condition]').textContent = item.applies_when;
                row.querySelector('[data-memory-meta]').textContent = describe(details[item.id]);
                row.querySelector('[data-memory-excerpt]').textContent = item.instruction;
                row.querySelector('[data-memory-terms]').textContent = item.keywords.join(' · ');
                const open = row.querySelector('[data-memory-open]');
                open.dataset.memoryOpen = item.id;
                open.setAttribute('aria-label', `Ver instrução: ${item.applies_when}`);
                fragment.append(row);
            }
            rows.replaceChildren(fragment);
            table.hidden = entries.length === 0;
        }

        async function load(target, operation = {}) {
            if (loading) return;
            const trigger = document.activeElement;
            loading = true;
            element('create').disabled = true;
            retry.hidden = true;
            message(errorBox);
            message(status, 'Carregando memórias…');
            element('catalog').setAttribute('aria-busy', 'true');
            element('search-button').disabled = true;
            previous.disabled = true;
            next.disabled = true;
            for (const button of rows.querySelectorAll('[data-memory-open]')) button.disabled = true;
            updateClear();
            let focusTarget;
            try {
                let page = await request('list', target);
                if (page.offset >= page.total && page.offset > 0) {
                    const offset = Math.floor(Math.max(0, page.total - 1) / pageSize) * pageSize;
                    target = { ...target, offset };
                    page = await request('list', target);
                }
                location = { query: target.query, offset: page.offset };
                retryPage = null;
                const returnFocus = operation.id && (rows.contains(document.activeElement) || document.activeElement === document.body);
                projects = page.projects || {};
                render(page.instructions, page.details);
                const present = page.instructions.some((item) => item.id === operation.id);
                const range = page.count > 0
                    ? `${page.offset + 1}–${page.offset + page.count} de ${page.total} ${page.total === 1 ? 'memória' : 'memórias'}.`
                    : (location.query ? 'Nenhuma memória encontrada.' : 'Nenhuma memória cadastrada.');
                let result = '';
                if (operation.kind === 'saved') {
                    result = !present && location.query ? 'Memória salva. Ela não aparece nesta página dos resultados. ' : 'Memória salva. ';
                } else if (operation.kind === 'deleted') result = 'Memória excluída. ';
                message(status, `${result}${range}`);
                previous.disabled = page.offset === 0;
                next.disabled = page.offset + page.count >= page.total;
                pager.hidden = page.total <= pageSize;
                if (returnFocus && !element('panel-memorias').hidden) {
                    focusTarget = rows.querySelector(`[data-memory-open="${CSS.escape(operation.id)}"]`)
                        ?? rows.querySelector('[data-memory-open]') ?? input;
                    if (operation.kind === 'saved' && !present) focusTarget = input;
                }
            } catch (error) {
                retryPage = { target, operation };
                table.hidden = true;
                pager.hidden = true;
                if (operation.kind === 'saved') message(status, 'Memória salva.');
                else if (operation.kind === 'deleted') message(status, 'Memória excluída.');
                else message(status);
                message(errorBox, error.code === 'invalid_query' ? error.message : 'Não foi possível carregar as memórias. ' + error.message);
                retry.hidden = error.code === 'invalid_query';
                focusTarget = retry.hidden ? input : retry;
            } finally {
                loading = false;
                element('catalog').setAttribute('aria-busy', 'false');
                element('create').disabled = false;
                element('search-button').disabled = false;
                updateClear();
                if (!element('panel-memorias').hidden) {
                    if (focusTarget) focusTarget.focus();
                    else if (document.activeElement === document.body && form.contains(trigger)) input.focus();
                    else if (document.activeElement === document.body && pager.contains(trigger)) {
                        const pageAction = [trigger, previous, next].find((button) => !button.disabled);
                        (pageAction ?? input).focus();
                    }
                }
            }
        }

        const openDetail = detail(element, request, (kind, id) => load(location, { kind, id }), describe, () => projects);
        element('create').onclick = event => {
            if (!loading) openDetail(event.currentTarget, true);
        };
        rows.addEventListener('click', (event) => {
            const button = event.target.closest('[data-memory-open]');
            if (button && !loading) openDetail(button);
        });
        input.addEventListener('input', updateClear);
        form.addEventListener('submit', (event) => {
            event.preventDefault();
            void load({ query: input.value.trim(), offset: 0 });
        });
        clear.addEventListener('click', () => {
            input.value = '';
            input.focus();
            void load({ query: '', offset: 0 });
        });
        retry.addEventListener('click', () => {
            if (retryPage) void load(retryPage.target, retryPage.operation);
        });
        previous.addEventListener('click', () => void load({ ...location, offset: location.offset - pageSize }));
        next.addEventListener('click', () => void load({ ...location, offset: location.offset + pageSize }));

        return (force = false) => {
            if (started && !force) return;
            started = true;
            void load(location);
        };
    }

    function detail(element, request, changed, describe, projects) {
        const dialog = element('dialog');
        const panel = element('panel-memorias');
        const form = element('editor');
        const view = element('detail');
        const current = element('current-version');
        const close = element('close');
        const edit = element('edit');
        const save = element('save');
        const remove = element('delete');
        const confirmRemove = element('confirm-delete');
        const cancelRemove = element('cancel-delete');
        const retry = element('retry-detail');
        const loadCurrent = element('load-current');
        const status = element('dialog-status');
        const errorBox = element('dialog-error');
        const versions = element('versions'), history = element('history'), list = element('history-list');
        const revoke = element('revoke'), confirm = element('version-prompt');
        for (const [name, mode] of [['discuss', 'chat'], ['simulate', 'simulate']]) {
            element(name).onclick = () => {
                if (!entry || busy || stale || missing) return;
                const detail = {rule:entry.instruction.id, mode};
                if (entry.details.scope) detail.project = entry.details.scope;
                dialog.close();
                panel.dispatchEvent(new CustomEvent('memory:open', {bubbles:true, detail}));
            };
        }
        const cancelVersion = element('version-cancel'), applyVersion = element('version-confirm');
        let creating = false, proposal, previousFocus;
        const fields = {
            scope: element('project'), applies_when: element('applies-when'), instruction: element('instruction'), keywords: element('keywords'),
        };
        let opener, entry, latest, draft, requestNumber;
        let mode;
        let busy = false;
        let stale = false;
        let missing = false;
        let refreshOnClose = false;

        function setMode(value) {
            mode = value;
            const reading = mode === 'read';
            const editing = mode === 'edit';
            const removing = mode === 'delete';
            dialog.dataset.memoryMode = mode;
            element('dialog-title').textContent = editing ? (creating ? 'Nova memória' : 'Editar memória')
                : (removing ? 'Excluir memória' : 'Instrução de memória');
            save.textContent = creating ? 'Criar memória' : 'Salvar alterações';
            versions.hidden = !reading;
            confirm.hidden = list.hidden = true;
            history.setAttribute('aria-expanded', 'false');
            list.replaceChildren();
            proposal = null;
            if (reading) {
                const info = entry.details;
                element('metadata').textContent = [describe(info), origins[info.origin] || 'Outra origem',
                    when(info.updated_at || info.created_at)].join(' · ');
                message(element('evidence'), info.evidence ? 'Evidência ou referência — ' + info.evidence : '');
                revoke.hidden = !info.active;
                history.textContent = info.active ? 'Histórico' : 'Histórico e restauração';
            }
            view.hidden = edit.hidden = remove.hidden = !reading;
            form.hidden = save.hidden = !editing;
            element('delete-details').hidden = confirmRemove.hidden = cancelRemove.hidden = !removing;
            close.hidden = removing;
            close.textContent = editing ? 'Cancelar' : 'Fechar';
            updateControls();
        }

        function fillDetails(target, instruction) {
            for (const node of target.querySelectorAll('[data-memory-value]')) {
                const name = node.dataset.memoryValue;
                node.textContent = name === 'keywords' ? instruction.keywords.join(' · ') : instruction[name];
            }
        }

        function values() {
            return { scope: fields.scope.value, applies_when: fields.applies_when.value,
                instruction: fields.instruction.value, keywords: fields.keywords.value };
        }

        function hasDraft() {
            return draft && Object.entries(values()).some(([key, value]) => value !== draft[key]);
        }

        function updateControls() {
            for (const field of Object.values(fields)) field.readOnly = busy;
            fields.scope.disabled = busy;
            element('scope-warning').hidden = creating || !entry?.details?.scope || Boolean(fields.scope.value);
            for (const button of [history, revoke, applyVersion, cancelVersion, edit, remove, element('discuss'), element('simulate')]) button.disabled = busy;
            for (const button of list.querySelectorAll('button')) button.disabled = busy || stale || missing;
            save.disabled = busy || stale || missing || !hasDraft();
            confirmRemove.disabled = busy || stale || missing;
            cancelRemove.disabled = busy;
            loadCurrent.disabled = busy;
            close.disabled = busy;
            form.toggleAttribute('data-portal-form-busy', busy);
        }

        function fieldError(field, text = '') {
            message(element(`${field.replace('_', '-')}-error`), text);
            if (text) fields[field].setAttribute('aria-invalid', 'true');
            else fields[field].removeAttribute('aria-invalid');
        }

        function resetAlerts() {
            message(status);
            message(errorBox);
            for (const key of Object.keys(fields)) fieldError(key);
            retry.hidden = loadCurrent.hidden = true;
        }

        function rememberDraft(instruction) {
            const options = projects();
            const scope = entry?.details?.scope || '';
            fields.scope.replaceChildren(new Option('Toda a instância', ''));
            for (const [id, name] of Object.entries(options)) fields.scope.add(new Option(name, id));
            if (scope && !options[scope]) fields.scope.add(new Option('Projeto indisponível', scope));
            fields.scope.value = scope;
            fields.applies_when.value = instruction.applies_when;
            fields.instruction.value = instruction.instruction;
            fields.keywords.value = instruction.keywords.join('\n');
            draft = values();
            form.dispatchEvent(new Event('portal:form-ready', { bubbles: true }));
        }

        async function loadDetail() {
            const sequence = Symbol();
            requestNumber = sequence;
            retry.hidden = true;
            message(errorBox);
            message(status, 'Carregando instrução…');
            try {
                const data = await request('get', { id: opener.dataset.memoryOpen });
                if (!dialog.open || requestNumber !== sequence) return;
                entry = data;
                fillDetails(view, entry.instruction);
                message(status);
                setMode('read');
            } catch (error) {
                if (!dialog.open || requestNumber !== sequence) return;
                message(status);
                message(errorBox, error.message);
                refreshOnClose = error.code === 'not_found';
                retry.hidden = refreshOnClose;
            }
        }

        retry.addEventListener('click', loadDetail);
        edit.addEventListener('click', () => {
            rememberDraft(entry.instruction);
            setMode('edit');
            fields.applies_when.focus();
        });
        remove.addEventListener('click', () => {
            element('delete-condition').textContent = entry.instruction.applies_when;
            setMode('delete');
            cancelRemove.focus();
        });
        cancelRemove.addEventListener('click', () => {
            resetAlerts();
            if (missing) {
                dialog.close();
                return;
            }
            if (stale) {
                stale = false;
                setMode('load');
                close.focus();
                void loadDetail();
                return;
            }
            setMode('read');
            edit.focus();
        });
        form.addEventListener('input', (event) => {
            if (Object.hasOwn(fields, event.target.name)) fieldError(event.target.name);
            updateControls();
        });

        fields.scope.addEventListener('change', updateControls);
        function showWriteError(error) {
            if (error.code === 'stale_revision') {
                stale = true;
                loadCurrent.hidden = false;
                message(errorBox, error.message);
            } else if (error.code === 'not_found') {
                missing = refreshOnClose = true;
                message(errorBox, error.message);
            } else {
                const invalid = {
                    invalid_scope: 'scope', duplicate_condition: 'applies_when', invalid_applies_when: 'applies_when',
                    invalid_instruction: 'instruction', invalid_keywords: 'keywords',
                }[error.code];
                if (invalid) {
                    fieldError(invalid, error.message);
                    fields[invalid].focus();
                }
                message(errorBox, invalid ? 'Revise o campo indicado antes de salvar.' : error.message);
            }
        }

        async function write(action, fields = {}) {
            resetAlerts();
            busy = true;
            updateControls();
            message(status, action === 'delete' ? 'Excluindo memória…' : 'Salvando memória…');
            const identity = creating ? {} : {id: entry.instruction.id, revision: entry.revision};
            try {
                const result = await request(action, { ...identity, ...fields });
                dialog.close();
                void changed(action === 'delete' ? 'deleted' : 'saved', identity.id || result.instruction?.id);
            } catch (error) {
                message(status);
                showWriteError(error);
            } finally {
                busy = false;
                updateControls();
            }
        }

        form.addEventListener('submit', (event) => {
            event.preventDefault();
            if (save.disabled) return;
            const input = values();
            const keywords = input.keywords.split('\n').map((part) => part.trim()).filter(Boolean);
            if (!creating && input.scope === entry.details.scope) delete input.scope;
            void write(creating ? 'create' : 'revise', { ...input, keywords });
        });
        confirmRemove.addEventListener('click', () => {
            if (!confirmRemove.disabled) void write('delete');
        });

        loadCurrent.addEventListener('click', async () => {
            busy = true;
            updateControls();
            message(status, 'Carregando versão atual…');
            try {
                latest = await request('get', { id: entry.instruction.id });
                loadCurrent.hidden = true;
                message(errorBox);
                if (mode === 'edit') {
                    fillDetails(current, latest.instruction);
                    current.hidden = false;
                    message(status, 'Compare a versão atual com o seu rascunho.');
                    element('current-title').focus();
                } else {
                    entry = latest;
                    stale = false;
                    fillDetails(view, entry.instruction);
                    setMode('read');
                    message(status, 'Versão atual carregada. Confira a instrução antes de solicitar a exclusão novamente.');
                    edit.focus();
                }
            } catch (error) {
                message(status);
                showWriteError(error);
                if (missing) loadCurrent.hidden = true;
            } finally {
                busy = false;
                updateControls();
            }
        });
        element('review-current').addEventListener('click', () => {
            entry = latest;
            stale = false;
            current.hidden = true;
            message(status, 'Revise seu rascunho e salve para substituir a versão atual.');
            updateControls();
            fields.applies_when.focus();
        });

        function askVersion(action, button, version) {
            if (busy || stale || missing) return;
            proposal = { action, version: version?.version };
            previousFocus = button;
            element('version-question').textContent = action === 'revoke'
                ? 'Desativar esta regra? O agente deixará de consultá-la. Você poderá restaurá-la pelo histórico.'
                : 'Restaurar ' + describe(version) + '? O conteúdo e o escopo dessa versão serão salvos como uma nova versão.';
            confirm.hidden = false;
            cancelVersion.focus();
        }
        revoke.onclick = () => askVersion('revoke', revoke);
        cancelVersion.onclick = () => {
            confirm.hidden = true;
            proposal = null;
            previousFocus?.focus();
        };
        applyVersion.onclick = () => {
            if (!proposal || busy) return;
            confirm.hidden = true;
            const { action, version } = proposal;
            proposal = null;
            void write(action, version ? {version} : {});
        };

        async function showHistory(offset) {
            if (busy) return;
            busy = true;
            updateControls();
            resetAlerts();
            message(status, 'Carregando histórico…');
            try {
                const data = await request('history', {id:entry.instruction.id, revision:entry.revision, offset});
                if (!offset) list.replaceChildren();
                list.querySelector('[data-more]')?.remove();
                for (const version of data.versions) {
                    const details = document.createElement('details');
                    const summary = document.createElement('summary');
                    summary.textContent = describe(version) + ' · ' + (operations[version.operation] || 'Registro');
                    details.append(summary);
                    for (const value of [[origins[version.origin] || 'Outra origem',when(version.changed_at)].join(' · '),
                        version.applies_when, version.instruction, version.keywords.join(' · '),
                        version.evidence && ('Evidência ou referência — ' + version.evidence)]) {
                        if (!value) continue;
                        const text = document.createElement('p');
                        text.textContent = value;
                        details.append(text);
                    }
                    if (version.version !== entry.details.version) {
                        const restore = document.createElement('button');
                        restore.type = 'button';
                        restore.className = 'primary-button secondary-button';
                        restore.textContent = 'Restaurar v' + version.version;
                        restore.dataset.restore = version.version;
                        restore.onclick = () => askVersion('restore', restore, version);
                        details.append(restore);
                    }
                    list.append(details);
                }
                if (data.more) {
                    const more = document.createElement('button');
                    more.type = 'button';
                    more.className = 'primary-button secondary-button';
                    more.dataset.more = '';
                    more.textContent = 'Ver versões anteriores';
                    more.onclick = () => void showHistory(offset + data.versions.length);
                    list.append(more);
                }
                list.hidden = false;
                history.setAttribute('aria-expanded', 'true');
                list.querySelectorAll('summary')[offset]?.focus();
                message(status);
            } catch (error) {
                message(status);
                showWriteError(error);
            } finally {
                busy = false;
                updateControls();
            }
        }
        history.onclick = () => {
            confirm.hidden = true;
            proposal = null;
            if (list.hidden) void showHistory(0);
            else {
                list.hidden = true;
                history.setAttribute('aria-expanded', 'false');
            }
        };

        dialog.addEventListener('close', () => {
            if (dialog.open) return;
            requestNumber = undefined;
            const origin = opener;
            const identifier = origin.dataset.memoryOpen;
            form.reset();
            if (refreshOnClose) void changed(null, identifier);
            const restore = () => {
                if (dialog.open || document.querySelector('dialog:modal') || opener !== origin) return;
                const target = panel.hidden ? element('tab-configuracoes') : origin.isConnected ? origin
                    : panel.querySelector(`[data-memory-open="${CSS.escape(identifier)}"]`);
                target?.focus({ preventScroll: true });
            };
            restore();
            // O foco só volta à lista depois que os dois diálogos saem da camada modal.
            requestAnimationFrame(() => {
                if (document.activeElement === document.body) restore();
            });
        });
        // A aba pode mudar pelo histórico enquanto o diálogo ainda está aberto.
        new MutationObserver(() => {
            if (!dialog.open || !panel.hidden || busy) return;
            if (mode !== 'edit' || !hasDraft()) dialog.close();
            else if (status.hidden && errorBox.hidden) message(status, 'Salve ou descarte o rascunho para fechar a instrução.');
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
        return (button, create = false) => {
            if (dialog.open) return;
            creating = create;
            opener = button;
            entry = latest = draft = undefined;
            stale = missing = refreshOnClose = false;
            current.hidden = true;
            resetAlerts();
            form.dispatchEvent(new Event('portal:form-ready', { bubbles: true }));
            setMode('load');
            dialog.showModal();
            if (creating) {
                rememberDraft({applies_when: '', instruction: '', keywords: []});
                setMode('edit');
                fields.applies_when.focus();
            } else void loadDetail();
        };
    }

    function learning(root, element) {
        const scope = element('scope'), mode = element('mode'), save = element('save-policy');
        const status = element('learning-status'), pending = element('pending');
        let data, offset = 0, busy = false;
        async function send(fields) {
            const response = await fetch('/api/conversations/learning', {
                method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(15000),
                headers: {'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.memoryCsrf},
                body: JSON.stringify(fields)
            });
            const result = await response.json().catch(() => null);
            if (!response.ok || !result) throw new Error(result?.error?.message || 'Verifique se o Gateway está disponível e tente novamente.');
            return result;
        }
        function hint() {
            element('mode-hint').textContent = ({
                auto: 'O que ocorrer primeiro dispara a análise quando a conversa estiver livre, a pausa configurada ou 10 novos turnos.',
                manual: 'Aguarda a ação Analisar agora, inclusive após o arquivamento.',
                off: 'Permite consultar regras e descarta aprendizado pendente. Reativar só inclui novos turnos.',
                isolated: 'Descarta pendências, impede consultas à memória e inicia um contexto limpo ao entrar e sair deste modo.'
            })[mode.value || data.settings.mode];
        }
        function chosen() {
            return scope.value ? data.projects.find(p => p.id === scope.value) : data.settings;
        }
        function display() {
            const selected = chosen();
            mode.options[0].disabled = mode.options[0].hidden = !scope.value;
            mode.value = selected.mode;
            element('defaults').hidden = !!scope.value;
            element('delay').value = data.settings.delay;
            for (const name of ['archive', 'review', 'shortcut']) element(name).checked = data.settings[name];
            hint();
        }
        function node(parent, tag, text, className) {
            const child = document.createElement(tag);
            if (text !== undefined) child.textContent = text;
            if (className) child.className = className;
            parent.append(child);
            return child;
        }
        function card(item) {
            const body = item.change, action = {create:'Criar', revise:'Revisar', revoke:'Revogar', merge:'Unificar'}[body.action];
            const box = node(pending, 'article', undefined, 'memory-learning-card');
            node(box, 'h4', action + ' · ' + (body.scope ? item.project_name : 'Toda a instância'));
            node(box, 'p', item.title + ' · ' + new Date(item.created * 1000).toLocaleString('pt-BR'), 'form-field-hint');
            if (body.quote) node(box, 'blockquote', body.quote);
            node(box, 'p', body.reason);
            if (item.current) node(box, 'p', 'Regra vigente — ' + item.current.applies_when + ' ' + item.current.instruction +
                ' · ' + item.current.keywords.join(' · '), 'form-field-hint');
            if (item.keeper) {
                node(box, 'p', 'Regra que será mantida — ' + item.keeper.applies_when + ' ' + item.keeper.instruction);
                node(box, 'p', 'Termos após a união — ' + body.keywords.join(' · '), 'form-field-hint');
            }
            const editable = body.action === 'create' || body.action === 'revise';
            const fields = {};
            if (editable) {
                for (const [key, label] of Object.entries({applies_when:'Quando aplicar', instruction:'Instrução', keywords:'Palavras-chave, uma por linha'})) {
                    const control = node(node(box, 'label', label, 'form-field'), 'textarea');
                    control.rows = key === 'applies_when' ? 2 : 4;
                    control.value = key === 'keywords' ? body[key].join('\n') : body[key];
                    fields[key] = control;
                }
            }
            if (item.stale) node(box, 'p', 'A regra mudou. Descarte esta sugestão e revise a versão atual.', 'memory-error');
            const actions = node(box, 'div', undefined, 'memory-actions');
            const approve = node(actions, 'button', body.action === 'revoke' ? 'Aprovar revogação'
                : body.action === 'merge' ? 'Unificar e desativar duplicata' : 'Aprovar e salvar', 'primary-button');
            const reject = node(actions, 'button', 'Rejeitar', 'primary-button secondary-button');
            const discuss = node(actions, 'button', 'Ajustar em conversa', 'primary-button secondary-button');
            discuss.type = 'button';
            discuss.disabled = !!item.stale;
            discuss.onclick = () => {
                const detail = {proposal:item.id, proposal_revision:item.revision};
                if (editable) detail.edit = {
                    applies_when: fields.applies_when.value, instruction: fields.instruction.value,
                    keywords: fields.keywords.value.split('\n').map(k => k.trim()).filter(Boolean),
                };
                root.dispatchEvent(new CustomEvent('memory:open', {detail}));
            };
            approve.disabled = !!item.stale;
            approve.type = reject.type = 'button';
            const decide = action => run(async () => {
                const edit = action === 'approve' && editable ? {
                    applies_when: fields.applies_when.value, instruction: fields.instruction.value,
                    keywords: fields.keywords.value.split('\n').map(k => k.trim()).filter(Boolean)
                } : undefined;
                await send({action, id: item.id, revision: item.revision, edit});
                await proposals();
                message(status, action === 'approve' ? 'Alteração aplicada.' : 'Sugestão rejeitada.');
            });
            approve.onclick = () => decide('approve');
            reject.onclick = () => decide('reject');
        }
        async function metrics() {
            const result = await send({action:'metrics'});
            const list = element('metrics'), failed = element('failed');
            list.replaceChildren();
            failed.replaceChildren();
            const decisions = result.approved + result.rejected;
            for (const [label, value] of [
                ['Análises', result.runs], ['Sem sugestões', result.no_change],
                ['Falhas de execução', result.failures], ['Aprovadas', result.approved],
                ['Rejeitadas', result.rejected], ['Salvas automaticamente', result.automatic],
                ['Aprovação manual', decisions ? Math.round(result.approved / decisions * 100) + '%' : '—'],
                ['Tokens estimados', result.estimated_tokens], ['Tempo médio', result.average_ms == null ? '—'
                    : (result.average_ms / 1000).toLocaleString('pt-BR', {maximumFractionDigits: 2}) + ' s'],
                ['Na fila', result.pending], ['Em análise', result.running],
                ['Aguardam nova tentativa', result.failed], ['Expiradas', result.expired]
            ]) {
                const row = node(list, 'div');
                node(row, 'dt', label);
                node(row, 'dd', value.toLocaleString('pt-BR'));
            }
            const last = result.last_consolidation;
            element('daily').textContent = 'A consolidação diária verifica regras equivalentes a partir das 3h, no horário do servidor. ' +
                (last ? 'Última verificação em ' + last.split('-').reverse().join('/') + '. ' : '') +
                'A fila conta entradas. O consumo é uma estimativa por caracteres enviados e recebidos, sem valor de cobrança.';
            for (const row of result.retry) {
                const card = node(failed, 'div', undefined, 'memory-learning-card');
                node(card, 'p', row.title + ' · ' + new Date(row.completed * 1000).toLocaleString('pt-BR') +
                    ' · ' + row.entries + ' entrada(s) após três tentativas.');
                const retry = node(card, 'button', 'Tentar análise novamente', 'primary-button secondary-button');
                retry.type = 'button';
                retry.onclick = () => run(async () => {
                    await send({action:'retry', batch:row.batch});
                    await metrics();
                    message(status, 'Análise solicitada. As sugestões exigirão revisão.');
                });
            }
        }
        async function proposals() {
            let page = await send({action: 'pending', offset});
            if (offset && !page.items.length) {
                offset = 0;
                page = await send({action:'pending', offset});
            }
            element('pending-heading').textContent = 'Sugestões para revisar (' + page.total + ')';
            pending.replaceChildren();
            if (!page.total) node(pending, 'p', 'Nenhuma sugestão pendente.', 'form-field-hint');
            page.items.forEach(card);
            element('before').hidden = !offset;
            element('after').hidden = offset + page.items.length >= page.total;
            await metrics();
        }
        async function run(work) {
            if (busy) return;
            busy = true;
            save.disabled = scope.disabled = true;
            message(status, 'Consultando o Gateway…');
            try {
                await work();
                if (status.textContent === 'Consultando o Gateway…') message(status, data.enabled ? '' : 'O MCP de memória está desativado.');
            } catch (error) {
                message(status, error.message);
            } finally {
                busy = false;
                save.disabled = scope.disabled = !data;
            }
        }
        function fill(response) {
            data = response;
            const selected = scope.value;
            scope.replaceChildren(new Option('Instância', ''));
            for (const p of data.projects) scope.add(new Option(p.name, p.id));
            if (data.projects.some(p => p.id === selected)) scope.value = selected;
            display();
        }
        const reload = () => run(async () => {
            fill(await send({action:'settings'}));
            await proposals();
        });
        save.onclick = () => run(async () => {
            const settings = {mode:mode.value};
            if (!scope.value) {
                settings.delay = Number(element('delay').value);
                for (const name of ['archive','review','shortcut']) settings[name] = element(name).checked;
            }
            fill(await send({action:'save', revision:chosen().revision, project:scope.value || null, settings}));
            await proposals();
            message(status, 'Preferências salvas.' + (data.enabled ? '' : ' O MCP de memória está desativado.'));
        });
        mode.onchange = () => { if (data) hint(); };
        scope.onchange = () => { if (data) display(); };
        element('reload-policy').onclick = reload;
        element('before').onclick = () => run(() => { offset -= 20; return proposals(); });
        element('after').onclick = () => run(() => { offset += 20; return proposals(); });
        return reload;
    }

    function maintenance(root, element, request, controls, loadActive) {
        const panel = element('maintenance');
        const title = element('maintenance-panel-title');
        const status = element('maintenance-status');
        const detail = element('maintenance-detail');
        const errorBox = element('maintenance-error');
        const dialog = element('confirm-maintenance');
        const accept = element('accept-maintenance');
        const verify = element('verify');
        const dismiss = element('dismiss');
        const migrate = element('migrate');
        const link = element('daemon-link');
        let timer, preview, selected, trigger, submitted;
        let pending = false;
        let reviewing = false;
        let disposed = false;

        function hideContent(hide) {
            root.toggleAttribute('data-maintenance-only', hide);
        }

        function summary(data) {
            const amount = data.total === 1 ? '1 instrução' : data.total + ' instruções';
            const source = data.relocate ? 'A pasta antiga será transferida para o armazenamento da instância. ' : '';
            const stop = data.daemon === 'running'
                ? 'O daemon está ativo. A parada interrompe as atividades e pode suspender o acesso remoto.'
                : data.daemon === 'stopped' ? 'O daemon está parado e continuará parado.' : 'O daemon ainda não está instalado.';
            return amount + ' no banco. ' + source + stop;
        }

        function consequences(data) {
            const copy = data.schema === 'legacy'
                ? 'O painel criará uma cópia de segurança, importará as instruções e validará o conteúdo, o histórico e a busca. '
                : 'O painel preservará os arquivos da pasta e verificará a contagem de instruções. ';
            return copy + (data.daemon === 'running'
                ? 'A retomada só ocorrerá após a validação. Se houver falha, use o painel Web local em Serviços → Daemon.'
                : 'A migração mantém as configurações do MCP e do aprendizado.');
        }

        function waiting(text) {
            pending = true;
            hideContent(true);
            panel.hidden = false;
            title.textContent = 'Manutenção em andamento';
            message(status, text);
            message(detail, 'A operação continua se você sair desta página. Volte a MCP → Memória para conferir o resultado.');
            message(errorBox);
            dismiss.hidden = verify.hidden = migrate.hidden = link.hidden = true;
        }

        function display(data, notice = '') {
            if (disposed) return;
            const job = data.job;
            if (['queued', 'running'].includes(job?.status)) {
                waiting(job.message);
                timer = setTimeout(refresh, 1500);
                return;
            }
            preview = data;
            const completed = pending;
            pending = false;
            const blocked = data.recovery || data.busy;
            const reason = data.recovery ? 'Conclua a recuperação em Atualização do sistema para liberar a manutenção.'
                : data.busy ? 'Aguarde a conclusão da operação em andamento antes de iniciar outra.' : '';
            const failed = job?.status === 'error';
            const info = notice || (failed ? job.message : '');
            panel.hidden = !data.pending && !job && !blocked && !notice;
            hideContent(data.pending);
            title.textContent = data.pending ? 'Migração da memória necessária'
                : info ? 'Confira a manutenção' : blocked ? 'Manutenção indisponível' : 'Manutenção concluída';
            message(status, data.pending ? summary(data) : (info || blocked ? '' : job?.message));
            message(detail, reason || (data.pending ? consequences(data) : ''));
            message(errorBox, info);
            migrate.hidden = !data.pending || blocked;
            verify.hidden = !blocked && !info && !data.pending;
            dismiss.hidden = data.pending || blocked;
            link.hidden = !info && data.daemon !== 'running';
            if (!data.pending) {
                controls.index(data);
                if (completed && (submitted === 'prepare' || job?.action === 'memory_prepare')) controls.reload();
                loadActive();
            }
            if (completed && !panel.hidden && !status.hidden) status.focus({preventScroll: true});
            submitted = null;
        }

        async function refresh(notice = '') {
            clearTimeout(timer);
            if (disposed) return;
            verify.disabled = true;
            try {
                display(await request('maintenance'), notice);
            } catch (error) {
                if (disposed) return;
                preview = null;
                panel.hidden = false;
                hideContent(true);
                title.textContent = 'Verificação da memória';
                message(status);
                message(detail, pending ? 'Aguardando reconexão. Se o acesso remoto estiver suspenso, abra o painel Web local.' : '');
                message(errorBox, error.message);
                migrate.hidden = dismiss.hidden = true;
                verify.hidden = link.hidden = false;
                if (pending) timer = setTimeout(refresh, 5000);
            } finally {
                verify.disabled = false;
            }
        }

        async function review(action, button) {
            if (pending || reviewing || !preview || button.disabled || dialog.open) return;
            if (action !== 'migrate') {
                reviewing = true;
                button.disabled = true;
                try {
                    await refresh();
                } finally {
                    reviewing = false;
                    if (preview && !preview.pending && !pending) controls.index(preview);
                }
                if (!preview || pending || preview.pending || button.disabled || button.hidden || disposed) return;
            }
            const data = preview;
            const running = data.daemon === 'running';
            if (action === 'migrate') {
                element('maintenance-title').textContent = 'Migrar a memória?';
                element('confirm-summary').textContent = summary(data);
                element('confirm-detail').textContent = consequences(data);
                element('accept-label').textContent = running ? 'Parar, migrar e retomar' : 'Migrar memória';
            } else if (action === 'prepare') {
                element('maintenance-title').textContent = data.installed ? 'Reinstalar o modelo local?' : 'Preparar busca híbrida?';
                element('confirm-summary').textContent = 'O painel baixará cerca de 135 MB de modelo e tokenizador, além das dependências. A preparação pode levar alguns minutos.';
                element('confirm-detail').textContent = 'A indexação usa a CPU local e mantém suas instruções nesta instância. A busca híbrida será ativada após a validação. O estado do MCP será mantido.';
                element('accept-label').textContent = data.installed ? 'Reinstalar e ativar' : 'Preparar e ativar';
            } else {
                element('maintenance-title').textContent = 'Reconstruir o índice?';
                element('confirm-summary').textContent = data.active === 1 ? 'O modelo processará uma instrução ativa neste computador.' : 'O modelo processará ' + data.active + ' instruções ativas neste computador.';
                element('confirm-detail').textContent = 'A operação usa o modelo instalado e pode aumentar o uso de CPU. As configurações serão mantidas.';
                element('accept-label').textContent = 'Reconstruir índice';
            }
            selected = {action, revision: data.revision};
            trigger = button;
            dialog.showModal();
        }

        for (const name of ['migrate', 'prepare', 'rebuild']) {
            const button = element(name);
            button.addEventListener('click', () => review(name, button));
        }
        verify.addEventListener('click', () => refresh());
        dismiss.addEventListener('click', () => { panel.hidden = true; });
        dialog.addEventListener('close', () => {
            selected = null;
            if (!pending && trigger?.isConnected && !trigger.disabled) trigger.focus();
        });
        accept.addEventListener('click', async () => {
            if (!selected || pending || !dialog.open) return;
            const {action, revision} = selected;
            submitted = action;
            accept.disabled = true;
            accept.toggleAttribute('data-portal-busy', true);
            accept.setAttribute('aria-busy', 'true');
            dialog.close();
            waiting('Registrando sua confirmação…');
            status.focus();
            try {
                display(await request(action, {revision, confirm: true}));
            } catch (error) {
                await refresh(error.message);
            } finally {
                accept.disabled = false;
                accept.removeAttribute('data-portal-busy');
                accept.setAttribute('aria-busy', 'false');
            }
        });
        void refresh();
        return () => { disposed = true; clearTimeout(timer); };
    }

    function synchronize() {
        const root = document.querySelector('[data-mcp-memory]');
        if (mounted?.root === root) return;
        mounted?.observer.disconnect();
        mounted?.dispose();
        mounted = undefined;
        if (!root) return;
        const element = (name) => root.querySelector(`#memory-${name}`);
        const request = (action, params = {}) => call(root.dataset.memoryCsrf, action, params);
        const controls = settings(element, request);
        const loadCatalog = catalog(element, request);
        const settingsPanel = element('panel-configuracoes');
        const catalogPanel = element('panel-memorias');
        const learningPanel = element('panel-aprendizado');
        const loadLearning = learning(root, element);
        let assistant, disposed = false;
        void import('./memory-assistant-admin.js').then(({bindAssistantAdmin}) => {
            if (disposed) return;
            assistant = bindAssistantAdmin(root, element, () => {
                if (!learningPanel.hidden) void loadLearning();
                if (!catalogPanel.hidden) loadCatalog(true);
            });
            void assistant.load();
        }).catch(() => {
            if (!disposed) for (const status of root.querySelectorAll('[data-ma-status]')) {
                status.textContent = 'Não foi possível carregar o assistente. Recarregue o painel.';
            }
        });
        const loadActive = () => {
            if (root.hasAttribute('data-maintenance-only')) return;
            if (!learningPanel.hidden) void loadLearning();
            else if (!catalogPanel.hidden) loadCatalog();
            else if (!settingsPanel.hidden) controls.open();
            void assistant?.load();
        };
        const observer = new MutationObserver(loadActive);
        for (const panel of root.querySelectorAll('[data-portal-panel]')) observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] });
        const stopMaintenance = maintenance(root, element, request, controls, loadActive);
        mounted = { root, observer, dispose() {
            disposed = true;
            assistant?.dispose();
            stopMaintenance();
        }};
    }

    document.addEventListener('portal:section', synchronize);
    synchronize();
})();
