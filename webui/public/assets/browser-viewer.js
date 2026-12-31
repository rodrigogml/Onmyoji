import { bindBrowserViewGestures } from './browser-view-gestures.js';
import { bindBrowserCompact } from './browser-view-compact.js';
import { bindBrowserNavigation } from './browser-navigation.js';

const messages = {
    approval_denied: 'Login recusado.',
    approval_expired: 'A solicitação de login expirou.',
    approval_unavailable: 'A aprovação de login está indisponível nesta conversa.',
    authenticated: 'Autenticação concluída.',
    authentication_in_progress: 'Autenticação em andamento.',
    browser_busy: 'O perfil do portal está em uso em outra conversa.',
    browser_capture_failed: 'A captura da aba falhou. A visualização tentará novamente.',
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
    find_unavailable: 'A busca nesta página está indisponível.',
    login_destination_denied: 'A origem ou o destino do formulário diverge do cadastro do portal.',
    login_field_missing: 'Um campo cadastrado de autenticação não foi encontrado.',
    login_unconfirmed: 'O portal não confirmou o login. Confira o fluxo cadastrado.',
    navigation_failed: 'O portal não respondeu à navegação.',
    navigation_busy: 'Aguarde ou pare o carregamento da página.',
    navigation_entry_missing: 'Essa página saiu do histórico da aba.',
    navigation_origin_denied: 'Este endereço está fora das origens autorizadas para o portal.',
    navigation_unavailable: 'Os controles de navegação estão indisponíveis.',
    paused: 'A navegação do agente está pausada.',
    preview_changed: 'Feche a prévia anterior e abra uma nova com a configuração atual.',
    ready: 'Aba disponível.',
    revision_conflict: 'A configuração mudou. Atualize a tela antes de salvar.',
    running: 'Testando a autenticação…',
    totp_expiring: 'O código mudou durante a autenticação. Tente novamente.',
    vault_unlock_required: 'Desbloqueie Cofres KeePass para selecionar ou vincular credenciais.',
    viewer_busy: 'Outra visualização controla esta aba.',
    viewer_not_controlling: 'Assuma o controle para interagir com a página.',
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
    const toolbar = dialog.querySelector('[data-browser-view-toolbar]');
    const keyboard = dialog.querySelector('[data-browser-view-keyboard]');
    const typing = dialog.querySelector('[data-browser-view-typing]');
    const expand = dialog.querySelector('[data-browser-view-expand]');
    const compact = dialog.querySelector('[data-browser-view-compact]');
    const surface = dialog.querySelector('[data-browser-view-surface]');
    const viewport = window.visualViewport;
    // Mantém Backspace disponível para teclados que só emitem a ação em campos com conteúdo.
    const marker = '\u200b';
    let state;
    let timer;
    let viewportListeners;
    let shownUrl;
    let sequence;
    let controlling = false;
    let canRelease = false;
    let controlChange = 0;
    let changingControl = false;
    let composing = false;
    let compositionTimer;
    let closing = Promise.resolve();
    let pendingInput = closing;
    let frameRequest;
    let wheel;
    let sendingWheel = false;
    const canScroll = () => controlling && !changingControl && !image.hidden && image.naturalWidth > 0 && !state?.picking?.();
    const gestures = bindBrowserViewGestures(surface, image, { tap: clickPage, canScroll, scroll: touchScroll });
    const navigation = bindBrowserNavigation(dialog, enqueue, browserMessage);

    function canType() {
        return controlling && !image.hidden && !state?.picking?.();
    }

    function fitViewport() {
        if (!dialog.open) return;
        dialog.style.setProperty('--browser-view-width', `${viewport?.width ?? window.innerWidth}px`);
        dialog.style.setProperty('--browser-view-height', `${viewport?.height ?? window.innerHeight}px`);
        dialog.style.setProperty('--browser-view-top', `${viewport?.offsetTop ?? 0}px`);
        dialog.style.setProperty('--browser-view-left', `${viewport?.offsetLeft ?? 0}px`);
    }

    function setMode(mode) {
        const floating = mode === 'compact';
        const expanded = mode === 'expanded';
        const wasFloating = dialog.classList.contains('browser-dialog-compact');
        if (floating !== wasFloating) {
            setKeyboard(false);
            gestures.reset();
            if (dialog.open) dialog.close();
        }
        dialog.classList.toggle('browser-dialog-compact', floating);
        dialog.classList.toggle('browser-dialog-expanded', expanded);
        expand.setAttribute('aria-pressed', String(expanded));
        expand.textContent = expanded ? 'Restaurar' : 'Ampliar';
        if (compact) {
            compact.setAttribute('aria-pressed', String(floating));
            compact.textContent = floating ? 'Restaurar painel' : 'PiP';
        }
        if (state && !dialog.open) {
            if (floating) dialog.show();
            else dialog.showModal();
        }
        state?.modeChanged?.(mode);
        navigation?.mode(floating);
        fitViewport();
    }

    function setKeyboard(open) {
        if (open === !typing.hidden) return;
        clearTimeout(compositionTimer);
        compositionTimer = undefined;
        composing = false;
        typing.value = open ? marker : '';
        typing.hidden = !open;
        dialog.classList.toggle('browser-dialog-keyboard', open && !dialog.classList.contains('browser-dialog-compact'));
        keyboard.setAttribute('aria-pressed', String(open));
        if (open) {
            fitViewport();
            // Safari exige que o foco aconteça no próprio gesto do usuário.
            typing.focus({ preventScroll: true });
            typing.setSelectionRange(1, 1);
        }
    }

    function syncControls() {
        toolbar.hidden = image.hidden && !compact;
        keyboard.hidden = !canType();
        if (keyboard.hidden) setKeyboard(false);
    }

    function clearImage() {
        if (shownUrl) URL.revokeObjectURL(shownUrl);
        shownUrl = undefined;
        image.removeAttribute('src');
        image.hidden = true;
    }

    function display(result, isFrame = false) {
        if (result.activity) state?.activity?.(result.activity);
        if (result.status === 'busy') return;
        if (typeof result.controlling === 'boolean') controlling = result.controlling;
        if (result.status === 'authentication_in_progress' || result.status === 'browser_not_open') {
            clearImage();
            sequence = undefined;
            controlling = false;
            navigation?.reset();
        }
        if (result.frame) {
            clearImage();
            const binary = Uint8Array.from(atob(result.frame), (character) => character.charCodeAt(0));
            shownUrl = URL.createObjectURL(new Blob([binary], { type: 'image/jpeg' }));
            image.src = shownUrl;
            image.hidden = false;
        } else if (isFrame && Number.isInteger(result.sequence) && sequence !== undefined && result.sequence !== sequence) {
            clearImage();
        }
        if (isFrame && Number.isInteger(result.sequence)) sequence = result.sequence;
        const ownedElsewhere = result.status === 'paused' && !controlling && result.control_taken === true;
        canRelease = controlling || (result.status === 'paused' && !ownedElsewhere);
        const message = (result.origin ? `${result.origin} · ` : '') + browserMessage(ownedElsewhere ? 'viewer_busy' : result.status);
        if (status.textContent !== message) status.textContent = message;
        if (toggle) {
            toggle.textContent = canRelease ? 'Devolver ao agente' : 'Assumir controle';
            toggle.disabled = changingControl || ownedElsewhere || !['ready', 'paused'].includes(result.status);
        }
        navigation?.sync(result.navigation, controlling);
        syncControls();
    }

    async function tick(current) {
        if (current !== state) return;
        if (!dialog.open || !dialog.isConnected) {
            stop();
            return;
        }
        const controlAtRequest = controlChange;
        try {
            frameRequest = current.send({
                action: 'frame', ...(navigation ? { navigation: true } : {}),
                ...(sequence === undefined ? {} : { after: sequence }),
            });
            const reply = await frameRequest;
            if (current === state && dialog.open && controlAtRequest === controlChange && !changingControl) display(reply, true);
        } catch (error) {
            if (current === state && dialog.open && controlAtRequest === controlChange && !changingControl) {
                clearImage();
                sequence = undefined;
                controlling = false;
                status.textContent = browserMessage(error.code);
                if (toggle) toggle.disabled = true;
                navigation?.reset();
                syncControls();
            }
        } finally {
            if (current === state && dialog.open) timer = setTimeout(() => void tick(current), 350);
        }
    }

    function enqueue(value) {
        const current = state;
        if (!current || !dialog.open) return;
        const changesControl = value.action === 'take' || value.action === 'release';
        function finishControlChange() {
            if (!changesControl) return;
            changingControl = false;
            ++controlChange;
        }
        pendingInput = pendingInput.then(async () => {
            if (current !== state || !dialog.open) return;
            try {
                const reply = await current.send(value);
                if (current !== state || !dialog.open) return;
                finishControlChange();
                if (reply.status === 'selected') {
                    current.selected?.(reply);
                    syncControls();
                } else if (value.action !== 'input' || reply.controlling === false ||
                    ['authentication_in_progress', 'browser_not_open'].includes(reply.status)) {
                    display(reply);
                }
                return reply;
            } catch (error) {
                if (current !== state) return;
                finishControlChange();
                if (error.code === 'viewer_not_controlling') {
                    controlling = false;
                    navigation?.sync(undefined, false);
                    syncControls();
                }
                status.textContent = browserMessage(error.code);
                if (value.action === 'navigate' || value.action === 'find') navigation?.error(error.code);
            }
        });
        return pendingInput;
    }

    function pagePoint(clientX, clientY) {
        const rect = image.getBoundingClientRect();
        if (rect.width && rect.height) {
            return { x: (clientX - rect.left) / rect.width, y: (clientY - rect.top) / rect.height };
        }
    }

    function pointInImage(point) {
        return point && point.x >= 0 && point.x <= 1 && point.y >= 0 && point.y <= 1;
    }

    function clickPage(event) {
        if (!controlling || changingControl || image.hidden) return;
        const point = pagePoint(event.clientX, event.clientY);
        if (!pointInImage(point)) return;
        if (state?.picking?.()) enqueue({ action: 'pick', ...point });
        else enqueue({ action: 'input', kind: 'click', ...point });
        if (typing.hidden) image.focus({ preventScroll: true });
    }

    function queueWheel(dx, dy, point) {
        if (!pointInImage(point)) return;
        wheel ??= { dx: 0, dy: 0 };
        wheel.dx += dx;
        wheel.dy += dy;
        wheel.point = point;
        if (!sendingWheel) void sendWheel();
    }

    async function sendWheel() {
        if (!wheel || !canScroll()) {
            wheel = undefined;
            return;
        }
        const limit = value => Math.round(Math.max(-1200, Math.min(1200, value)));
        const dx = limit(wheel.dx);
        const dy = limit(wheel.dy);
        if (!dx && !dy) return;
        wheel.dx -= dx;
        wheel.dy -= dy;
        const current = state;
        sendingWheel = true;
        await enqueue({ action: 'input', kind: 'wheel', dx, dy, ...wheel.point });
        if (current === state) {
            sendingWheel = false;
            void sendWheel();
        }
    }

    function touchScroll(dx, dy, x, y) {
        if (!canScroll()) return;
        const rect = image.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        queueWheel(dx * image.naturalWidth / rect.width, dy * image.naturalHeight / rect.height, pagePoint(x, y));
    }

    image.addEventListener('load', () => {
        image.style.setProperty('--browser-view-aspect', image.naturalWidth / image.naturalHeight);
    });
    image.addEventListener('click', (event) => {
        if (event.pointerType !== 'touch' && !event.sourceCapabilities?.firesTouchEvents) clickPage(event);
    });
    image.addEventListener('wheel', (event) => {
        if (!canScroll()) return;
        event.preventDefault();
        const line = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 : 1;
        const pages = event.deltaMode === WheelEvent.DOM_DELTA_PAGE;
        queueWheel(event.deltaX * (pages ? image.naturalWidth : line),
            event.deltaY * (pages ? image.naturalHeight : line), pagePoint(event.clientX, event.clientY));
    }, { passive: false });
    function sendText(text) {
        const characters = Array.from(text);
        for (let offset = 0; offset < characters.length; offset += 1000) {
            enqueue({ action: 'input', kind: 'text', text: characters.slice(offset, offset + 1000).join('') });
        }
    }

    function sendKey(key) {
        enqueue({ action: 'input', kind: 'key', key });
    }

    function forwardKey(event) {
        if (!canType() || event.metaKey || event.ctrlKey || event.altKey || event.isComposing || composing) return;
        if (/^(Enter|Tab|Backspace|Delete|Arrow(Up|Down|Left|Right)|Home|End|PageUp|PageDown)$/.test(event.key)) {
            event.preventDefault();
            if (compositionTimer !== undefined) flushTyping();
            sendKey(event.shiftKey && event.key === 'Tab' ? 'Shift+Tab' : event.key);
        } else if (event.target === image && event.key.length === 1) {
            event.preventDefault();
            sendText(event.key);
        }
    }

    image.addEventListener('keydown', forwardKey);
    image.addEventListener('paste', (event) => {
        if (!canType()) return;
        event.preventDefault();
        const text = event.clipboardData?.getData('text/plain')?.slice(0, 1000);
        if (text) sendText(text);
    });

    function inputKey(type = '') {
        if (type.endsWith('Backward')) return 'Backspace';
        if (type.endsWith('Forward')) return 'Delete';
        if (type === 'insertLineBreak' || type === 'insertParagraph') return 'Enter';
    }

    function flushTyping(key) {
        clearTimeout(compositionTimer);
        compositionTimer = undefined;
        if (!canType() || typing.hidden) return;
        const text = typing.value.startsWith(marker) ? typing.value.slice(1) : typing.value;
        typing.value = marker;
        typing.setSelectionRange(1, 1);
        if (key) sendKey(key);
        else if (text) sendText(text);
    }

    typing.addEventListener('keydown', forwardKey);
    typing.addEventListener('beforeinput', (event) => {
        if (!event.cancelable || composing || event.isComposing) return;
        const key = inputKey(event.inputType);
        if (!key) return;
        event.preventDefault();
        if (compositionTimer !== undefined) flushTyping();
        if (canType() && !typing.hidden) sendKey(key);
    });
    typing.addEventListener('input', (event) => {
        if (!composing && !event.isComposing) flushTyping(inputKey(event.inputType));
    });
    typing.addEventListener('compositionstart', () => {
        if (compositionTimer !== undefined) flushTyping();
        composing = true;
    });
    typing.addEventListener('compositionend', () => {
        composing = false;
        // O input final pode ser entregue após compositionend.
        compositionTimer = setTimeout(flushTyping, 0);
    });
    typing.addEventListener('blur', () => setKeyboard(false));
    for (const element of [keyboard, expand, image]) {
        element.addEventListener('mousedown', (event) => {
            if (!typing.hidden) event.preventDefault();
        });
    }
    keyboard.addEventListener('click', () => {
        if (!canType()) return;
        const opening = typing.hidden;
        setKeyboard(opening);
        if (!opening) keyboard.focus({ preventScroll: true });
    });
    expand.addEventListener('click', () => {
        const wasCompact = dialog.classList.contains('browser-dialog-compact');
        setMode(dialog.classList.contains('browser-dialog-expanded') ? 'normal' : 'expanded');
        if (wasCompact) expand.focus({ preventScroll: true });
    });
    compact?.addEventListener('click', () => {
        setMode(dialog.classList.contains('browser-dialog-compact') ? 'normal' : 'compact');
        compact.focus({ preventScroll: true });
    });
    dialog.addEventListener('cancel', (event) => {
        event.preventDefault();
        if (!typing.hidden) {
            setKeyboard(false);
            keyboard.focus({ preventScroll: true });
        } else if (navigation?.dismiss()) {
            return;
        } else if (dialog.classList.contains('browser-dialog-expanded')) {
            setMode('normal');
        } else stop(true);
    });
    toggle?.addEventListener('click', () => {
        if (toggle.disabled) return;
        ++controlChange;
        changingControl = true;
        toggle.disabled = true;
        enqueue({ action: canRelease ? 'release' : 'take' });
    });
    dialog.querySelector('[data-browser-view-close]').addEventListener('click', () => stop(true));
    dialog.addEventListener('close', () => { if (!dialog.open) stop(true); });

    function stop(explicit = false) {
        const current = state;
        if (!current) return;
        state = undefined;
        if (dialog.open) dialog.close();
        clearTimeout(timer);
        viewportListeners?.abort();
        clearImage();
        navigation?.reset();
        controlling = false;
        canRelease = false;
        changingControl = false;
        sequence = undefined;
        wheel = undefined;
        sendingWheel = false;
        syncControls();
        setMode('normal');
        gestures.reset();
        closing = Promise.allSettled([pendingInput, frameRequest])
            .then(() => current.send({ action: 'close' })).catch(() => {})
            .then(() => current.closed?.());
        pendingInput = closing;
        frameRequest = undefined;
        if (explicit) current.dismissed?.();
    }

    return {
        open(options, mode = 'normal') {
            if (state) return;
            state = options;
            status.textContent = 'Aguardando navegador…';
            if (toggle) {
                toggle.textContent = 'Assumir controle';
                toggle.disabled = true;
            }
            syncControls();
            setMode(mode);
            viewportListeners = new AbortController();
            const listeners = { signal: viewportListeners.signal };
            viewport?.addEventListener('resize', fitViewport, listeners);
            viewport?.addEventListener('scroll', fitViewport, listeners);
            window.addEventListener('resize', fitViewport, listeners);
            fitViewport();
            void closing.then(() => tick(options));
        },
        syncControls,
        close: () => stop(),
        isOpen: () => Boolean(state),
        restore: () => setMode('normal'),
    };
}

export function bindChatBrowser(chat, request) {
    const open = chat.querySelector('[data-chat-browser-open]');
    const dialog = chat.querySelector('[data-chat-browser-dialog]');
    if (!open || !dialog) return { sync() {}, setVisible() {} };
    const view = bindBrowserViewer(dialog);
    const compact = bindBrowserCompact(dialog);
    const approval = chat.querySelector('[data-chat-browser-approval]');
    const prompt = chat.querySelector('[data-chat-browser-prompt]');
    const allow = chat.querySelector('[data-chat-browser-allow]');
    const deny = chat.querySelector('[data-chat-browser-deny]');
    const dialogApproval = dialog.querySelector('[data-browser-view-approve]');
    const layouts = new Map();
    let thread;
    let decided;
    let visible = true;

    function path(current) {
        return `/?browser-api=conversation&conversation=${encodeURIComponent(current.id)}`;
    }

    function renderActivity(activity) {
        if (activity && thread?.browser) thread.browser.activity = activity;
        const suffix = activity === 'paused' ? ' · Pausado'
            : activity === 'active' ? ' · Em uso pelo agente' : '';
        open.dataset.browserActivity = activity || 'idle';
        open.title = `Ver navegador${suffix}`;
        open.setAttribute('aria-label', open.title);
    }

    function show(mode) {
        const { id } = thread;
        const endpoint = path(thread);
        const viewer = newBrowserViewerId();
        const focused = document.activeElement;
        if (!layouts.has(id)) layouts.set(id, {});
        const layout = layouts.get(id);
        view.open({
            send: (operation) => request(endpoint, { ...operation, viewer }, 'POST', {
                timeoutMs: 8500, keepalive: operation.action === 'close',
            }),
            activity: renderActivity,
            modeChanged(mode) {
                layout.compact = mode === 'compact';
                compact.use(layout.compact ? layout : undefined);
            },
            dismissed() {
                layout.compact = false;
                compact.use();
                if (!open.hidden) open.focus({ preventScroll: true });
            },
            closed() {
                if (thread?.id !== id || view.isOpen()) return;
                compact.use();
                void request(endpoint).then((result) => {
                    if (thread?.id === id && !view.isOpen()) renderActivity(result.activity);
                }).catch(() => {});
            },
        }, mode);
        if (mode === 'compact') focused?.focus({ preventScroll: true });
    }

    function syncVisibility() {
        if (!visible || open.hidden) {
            view.close();
            compact.use();
        } else if (!view.isOpen() && layouts.get(thread.id)?.compact) {
            show('compact');
        }
    }

    function sync(current) {
        if (thread?.id !== current?.id) {
            view.close();
            compact.use();
        }
        thread = current;
        open.hidden = !current?.browser?.enabled || Boolean(current?.record?.archived);
        if (!view.isOpen()) renderActivity(current?.browser?.activity);
        syncVisibility();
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
        if (!visible || open.hidden) return;
        if (view.isOpen()) view.restore();
        else show('normal');
    });
    window.addEventListener('pagehide', view.close);
    return {
        sync,
        setVisible(shown) {
            visible = shown;
            syncVisibility();
        },
    };
}
