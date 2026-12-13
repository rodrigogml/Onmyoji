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
            fields.disabled = busy || !saved;
            save.disabled = busy || stale || !saved || !limit.validity.valid
                || (enabled.checked === saved.enabled && limit.valueAsNumber === saved.max_results);
            reload.disabled = busy;
            form.setAttribute('aria-busy', String(busy));
        }

        function displaySaved(value, applyFields) {
            saved = value;
            message(element('enabled-state'), saved.enabled ? 'Ativo' : 'Inativo');
            element('config-state').hidden = false;
            if (applyFields) {
                enabled.checked = saved.enabled;
                limit.value = saved.max_results;
            }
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
                    element('settings-current').textContent = `Configuração atual: ${value.enabled ? 'ativa' : 'inativa'}, limite ${value.max_results}.`;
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
            const input = { enabled: enabled.checked, max_results: limit.valueAsNumber, revision: saved.revision };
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

        return () => {
            if (started) return;
            started = true;
            void load();
        };
    }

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
        let retryPage;
        let started = false;
        let loading = false;

        function updateClear() {
            clear.disabled = loading || (!input.value && !location.query && !retryPage?.target.query);
        }

        function render(entries) {
            const fragment = document.createDocumentFragment();
            for (const item of entries) {
                const row = template.content.cloneNode(true);
                row.querySelector('[data-memory-condition]').textContent = item.applies_when;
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
                render(page.instructions);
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

        const openDetail = detail(element, request, (kind, id) => load(location, { kind, id }));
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

        return () => {
            if (started) return;
            started = true;
            void load(location);
        };
    }

    function detail(element, request, changed) {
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
        const fields = {
            applies_when: element('applies-when'), instruction: element('instruction'), keywords: element('keywords'),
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
            element('dialog-title').textContent = editing ? 'Editar memória' : (removing ? 'Excluir memória' : 'Instrução de memória');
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
            return { applies_when: fields.applies_when.value, instruction: fields.instruction.value, keywords: fields.keywords.value };
        }

        function hasDraft() {
            return draft && Object.entries(values()).some(([key, value]) => value !== draft[key]);
        }

        function updateControls() {
            for (const field of Object.values(fields)) field.readOnly = busy;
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
                    duplicate_condition: 'applies_when', invalid_applies_when: 'applies_when',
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
            message(status, action === 'revise' ? 'Salvando memória…' : 'Excluindo memória…');
            const id = entry.instruction.id;
            try {
                await request(action, { id, revision: entry.revision, ...fields });
                dialog.close();
                void changed(action === 'revise' ? 'saved' : 'deleted', id);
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
            void write('revise', { ...input, keywords });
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

        dialog.addEventListener('close', () => {
            if (panel.hidden) element('tab-configuracoes').focus({ preventScroll: true });
            else if (opener?.isConnected) opener.focus({ preventScroll: true });
            if (refreshOnClose) void changed(null, opener.dataset.memoryOpen);
            requestNumber = undefined;
            form.reset();
        });
        // A aba pode mudar pelo histórico enquanto o diálogo ainda está aberto.
        new MutationObserver(() => {
            if (!dialog.open || !panel.hidden || busy) return;
            if (mode !== 'edit' || !hasDraft()) dialog.close();
            else if (status.hidden && errorBox.hidden) message(status, 'Salve ou descarte o rascunho para fechar a instrução.');
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
        return (button) => {
            if (dialog.open) return;
            opener = button;
            entry = latest = draft = undefined;
            stale = missing = refreshOnClose = false;
            current.hidden = true;
            resetAlerts();
            form.dispatchEvent(new Event('portal:form-ready', { bubbles: true }));
            setMode('load');
            dialog.showModal();
            void loadDetail();
        };
    }

    function synchronize() {
        const root = document.querySelector('[data-mcp-memory]');
        if (mounted?.root === root) return;
        mounted?.observer.disconnect();
        mounted = undefined;
        if (!root) return;
        const element = (name) => root.querySelector(`#memory-${name}`);
        const request = (action, params = {}) => call(root.dataset.memoryCsrf, action, params);
        const loadSettings = settings(element, request);
        const loadCatalog = catalog(element, request);
        const settingsPanel = element('panel-configuracoes');
        const catalogPanel = element('panel-memorias');
        const loadActive = () => {
            if (settingsPanel.hidden) loadCatalog();
            else loadSettings();
        };
        const observer = new MutationObserver(loadActive);
        for (const panel of [settingsPanel, catalogPanel]) observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] });
        mounted = { root, observer };
        loadActive();
    }

    document.addEventListener('portal:section', synchronize);
    synchronize();
})();
