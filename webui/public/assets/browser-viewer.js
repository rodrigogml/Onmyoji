const messages = {
    approval_denied: 'Login recusado.',
    approval_expired: 'A solicitação de login expirou.',
    approval_unavailable: 'A aprovação de login está indisponível nesta conversa.',
    authenticated: 'Autenticação concluída.',
    authentication_in_progress: 'Autenticação em andamento.',
    browser_busy: 'O perfil do portal está em uso em outra conversa.',
    browser_disabled: 'O navegador está desabilitado.',
    browser_app_server_required: 'O App Server do Codex precisa estar disponível para ativar o navegador.',
    browser_download_failed: 'O download do Chromium falhou. Confira a conexão do daemon e tente novamente.',
    browser_launch_failed: 'O navegador foi encontrado, mas a abertura ou a captura falhou. Atualize o estado e teste novamente.',
    browser_not_open: 'O agente ainda não abriu uma aba.',
    browser_packages_failed: 'O daemon não conseguiu instalar o Playwright ou o SDK MCP. Confira a conexão e as permissões da instância.',
    browser_paused: 'A navegação do agente está pausada.',
    browser_preparation_required: 'Prepare o navegador antes de ativá-lo.',
    browser_preparation_running: 'Aguarde a preparação do navegador.',
    browser_requires_windows: 'O navegador requer uma instância Windows.',
    browser_revoked: 'As permissões do navegador mudaram.',
    browser_timeout: 'O navegador demorou para responder.',
    browser_unavailable: 'Navegador indisponível. Confira o Gateway, o Chrome e o Playwright nas configurações.',
    busy: 'O navegador está concluindo uma ação.',
    credential_unavailable: 'Não foi possível ler a entrada autorizada no KeePass.',
    invalid_configuration: 'Confira a configuração do navegador.',
    invalid_credential: 'Selecione uma entrada KeePass para as credenciais.',
    invalid_origins: 'Confira a lista de origens HTTPS autorizadas.',
    invalid_portal: 'Confira os campos do portal.',
    invalid_selector: 'Confira os seletores das etapas e da confirmação de login.',
    invalid_step: 'Configure os campos, destinos e botões de todas as etapas.',
    invalid_target: 'Selecione um elemento visível na página.',
    invalid_url: 'Informe um endereço válido.',
    login_destination_denied: 'A origem ou o destino do formulário diverge do cadastro do portal.',
    login_field_missing: 'Um campo cadastrado de autenticação não foi encontrado.',
    login_unconfirmed: 'O portal não confirmou o login. Confira o fluxo cadastrado.',
    navigation_failed: 'O portal não respondeu à navegação.',
    paused: 'A navegação do agente está pausada.',
    preview_changed: 'Feche a prévia anterior e abra uma nova com a configuração atual.',
    ready: 'Aba disponível.',
    revision_conflict: 'A configuração mudou. Atualize a tela antes de salvar.',
    running: 'Testando a autenticação…',
    totp_expiring: 'O código mudou durante a autenticação. Tente novamente.',
    vault_unlock_required: 'Desbloqueie Cofres KeePass para selecionar ou vincular credenciais.',
    viewer_busy: 'Outra visualização controla esta aba.',
};

export function browserMessage(code) {
    return messages[code] || 'Não foi possível concluir a operação do navegador.';
}

export function newBrowserViewerId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(18)), (value) => value.toString(16).padStart(2, '0')).join('');
}

export function bindBrowserViewer(dialog) {
    const image = dialog.querySelector('[data-browser-view-image]');
    const status = dialog.querySelector('[data-browser-view-status]');
    const toggle = dialog.querySelector('[data-browser-view-take]');
    let state;
    let timer;
    let shownUrl;
    let sequence;
    let controlling = false;
    let pendingInput = Promise.resolve();

    function clearImage() {
        if (shownUrl) URL.revokeObjectURL(shownUrl);
        shownUrl = undefined;
        image.removeAttribute('src');
        image.hidden = true;
    }

    function display(result) {
        if (typeof result.controlling === 'boolean') controlling = result.controlling;
        if (result.status === 'authentication_in_progress' || result.status === 'browser_not_open') {
            clearImage();
            sequence = undefined;
            controlling = false;
        }
        if (result.frame) {
            clearImage();
            const binary = Uint8Array.from(atob(result.frame), (character) => character.charCodeAt(0));
            shownUrl = URL.createObjectURL(new Blob([binary], { type: 'image/jpeg' }));
            image.src = shownUrl;
            image.hidden = false;
        } else if (Number.isInteger(result.sequence) && sequence !== undefined && result.sequence !== sequence) {
            clearImage();
        }
        if (Number.isInteger(result.sequence)) sequence = result.sequence;
        const message = (result.origin ? `${result.origin} · ` : '') + browserMessage(result.status);
        if (status.textContent !== message) status.textContent = message;
        if (toggle) {
            toggle.textContent = controlling ? 'Devolver ao agente' : 'Assumir controle';
            toggle.disabled = !['ready', 'paused'].includes(result.status);
        }
    }

    async function tick(current) {
        if (current !== state || !dialog.open || !dialog.isConnected) {
            if (current === state && dialog.open) dialog.close();
            return;
        }
        try {
            const reply = await current.send({ action: 'frame', ...(sequence === undefined ? {} : { after: sequence }) });
            if (current === state && dialog.open) display(reply);
        } catch (error) {
            if (current === state && dialog.open) {
                clearImage();
                sequence = undefined;
                status.textContent = browserMessage(error.code);
                if (toggle) toggle.disabled = true;
            }
        } finally {
            if (current === state && dialog.open) timer = setTimeout(() => void tick(current), 350);
        }
    }

    function enqueue(value) {
        const current = state;
        if (!current || !dialog.open) return;
        pendingInput = pendingInput.then(async () => {
            if (current !== state || !dialog.open) return;
            try {
                const reply = await current.send(value);
                if (current !== state || !dialog.open) return;
                if (reply.status === 'selected') current.selected?.(reply);
                else if (value.action !== 'input') display(reply);
            } catch (error) {
                if (current === state) status.textContent = browserMessage(error.code);
            }
        });
    }

    image.addEventListener('click', (event) => {
        if (!controlling) return;
        const rect = image.getBoundingClientRect();
        const x = (event.clientX - rect.left) / rect.width;
        const y = (event.clientY - rect.top) / rect.height;
        if (state?.picking?.()) enqueue({ action: 'pick', x, y });
        else enqueue({ action: 'input', kind: 'click', x, y });
        image.focus({ preventScroll: true });
    });
    image.addEventListener('wheel', (event) => {
        if (!controlling || state?.picking?.()) return;
        event.preventDefault();
        const delta = (value) => Math.round(Math.max(-1200, Math.min(1200, value)));
        enqueue({ action: 'input', kind: 'wheel', dx: delta(event.deltaX), dy: delta(event.deltaY) });
    }, { passive: false });
    image.addEventListener('keydown', (event) => {
        if (!controlling || state?.picking?.() || event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
        if (event.key.length === 1) {
            event.preventDefault();
            enqueue({ action: 'input', kind: 'text', text: event.key });
        } else if (/^(Enter|Tab|Backspace|Delete|Arrow(Up|Down|Left|Right)|Home|End|PageUp|PageDown)$/.test(event.key)) {
            event.preventDefault();
            enqueue({ action: 'input', kind: 'key', key: event.shiftKey && event.key === 'Tab' ? 'Shift+Tab' : event.key });
        }
    });
    image.addEventListener('paste', (event) => {
        if (!controlling || state?.picking?.()) return;
        event.preventDefault();
        const text = event.clipboardData?.getData('text/plain')?.slice(0, 1000);
        if (text) enqueue({ action: 'input', kind: 'text', text });
    });
    toggle?.addEventListener('click', () => enqueue({ action: controlling ? 'release' : 'take' }));
    dialog.querySelector('[data-browser-view-close]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
        const current = state;
        state = undefined;
        clearTimeout(timer);
        clearImage();
        controlling = false;
        sequence = undefined;
        pendingInput = Promise.resolve();
        if (current) void current.send({ action: 'close' }).catch(() => {});
    });

    return {
        open(options) {
            if (dialog.open) return;
            state = options;
            status.textContent = 'Aguardando navegador…';
            if (toggle) toggle.disabled = true;
            dialog.showModal();
            void tick(options);
        },
        close() { if (dialog.open) dialog.close(); },
    };
}

export function bindChatBrowser(chat, request) {
    const open = chat.querySelector('[data-chat-browser-open]');
    const dialog = chat.querySelector('[data-chat-browser-dialog]');
    if (!open || !dialog) return { sync() {} };
    const view = bindBrowserViewer(dialog);
    const approval = chat.querySelector('[data-chat-browser-approval]');
    const prompt = chat.querySelector('[data-chat-browser-prompt]');
    const allow = chat.querySelector('[data-chat-browser-allow]');
    const deny = chat.querySelector('[data-chat-browser-deny]');
    const dialogApproval = dialog.querySelector('[data-browser-view-approve]');
    let thread;
    let decided;

    function path(current) {
        return `/?browser-api=conversation&conversation=${encodeURIComponent(current.id)}`;
    }

    function sync(current) {
        if (thread?.id !== current?.id || !current?.browser?.enabled || current.record?.archived) view.close();
        thread = current;
        open.hidden = !current?.browser?.enabled || Boolean(current?.record?.archived);
        const pending = current?.browser?.approval;
        approval.hidden = open.hidden || !pending || pending.id === decided;
        dialogApproval.hidden = approval.hidden;
        if (pending && !approval.hidden) prompt.textContent = `Autorizar a autenticação em ${pending.portal}?`;
        else if (!pending) prompt.textContent = '';
    }

    async function answer(accepted) {
        const current = thread;
        const pending = current?.browser?.approval;
        if (!pending || decided === pending.id) return;
        decided = pending.id;
        allow.disabled = deny.disabled = dialogApproval.disabled = true;
        try {
            await request(path(current), { action: 'approve', id: pending.id, allow: accepted });
            if (current === thread) sync(current);
        } catch (error) {
            decided = undefined;
            if (current === thread) prompt.textContent = browserMessage(error.code);
        } finally {
            allow.disabled = deny.disabled = dialogApproval.disabled = false;
        }
    }
    allow.addEventListener('click', () => void answer(true));
    deny.addEventListener('click', () => void answer(false));
    dialogApproval.addEventListener('click', () => void answer(true));
    open.addEventListener('click', () => {
        if (!thread?.browser?.enabled) return;
        const endpoint = path(thread);
        const viewer = newBrowserViewerId();
        view.open({ send: (operation) => request(endpoint, { ...operation, viewer }, 'POST', { timeoutMs: 8500 }) });
    });
    return { sync };
}
