const notificationTypes = {
    error: { title: 'Erro', icon: '!', duration: 0 },
    warning: { title: 'Aviso', icon: '!', duration: 0 },
    info: { title: 'Informação', icon: 'i', duration: 7000 },
    success: { title: 'Sucesso', icon: '✓', duration: 7000 },
};

const stacks = new WeakMap();

function stackFor(dialog = null) {
    if (!dialog?.open) return document.getElementById('portal-notifications');
    let stack = dialog.querySelector('[data-portal-notifications]');
    if (stack) return stack;
    stack = document.createElement('div');
    stack.setAttribute('data-portal-notifications', '');
    if (typeof stack.showPopover === 'function') stack.setAttribute('popover', 'manual');
    dialog.append(stack);
    dialog.addEventListener('close', () => {
        for (const item of stacks.get(stack)?.values() ?? []) item.dismiss();
        stack.remove();
    }, { once: true });
    return stack;
}

function createNotification(stack, items, key, toFocus) {
    const element = document.createElement('div');
    element.className = 'portal-notification';
    const symbol = document.createElement('span');
    symbol.className = 'portal-notification-icon';
    symbol.setAttribute('aria-hidden', 'true');
    const copy = document.createElement('div');
    const announcement = document.createElement('div');
    const title = document.createElement('strong');
    const text = document.createElement('p');
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'portal-notification-close';
    close.setAttribute('data-portal-notification-close', '');
    close.setAttribute('aria-label', 'Fechar notificação');
    close.textContent = '×';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'portal-notification-retry';
    retry.textContent = 'Consultar novamente';
    retry.hidden = true;
    announcement.append(title, text);
    copy.append(announcement, retry);
    element.append(symbol, copy, close);
    let timer, duration, currentKind, currentText;

    function dismiss(restoreFocus = false) {
        clearTimeout(timer);
        if (!element.isConnected) return;
        const focused = restoreFocus && element.contains(document.activeElement);
        items.delete(key);
        element.remove();
        if (items.size === 0 && stack.hasAttribute('popover') && stack.matches(':popover-open')) stack.hidePopover();
        if (focused) {
            const next = stack.querySelector('[data-portal-notification-close]');
            const fallback = toFocus?.isConnected ? toFocus : stack.closest('dialog')?.querySelector('[data-portal-close-dialog]');
            (next ?? fallback ?? document.getElementById('main-content'))?.focus({ preventScroll: true });
        }
    }

    function startTimer() {
        clearTimeout(timer);
        if (duration && element.isConnected && !element.matches(':hover, :focus-within')) timer = setTimeout(dismiss, duration);
    }

    function update(kind, message, retryOperation) {
        if (!retryOperation && retry === document.activeElement) close.focus({ preventScroll: true });
        retry.onclick = retryOperation;
        retry.hidden = !retryOperation;
        if (kind === currentKind && message === currentText) return;
        currentKind = kind;
        currentText = message;
        const type = notificationTypes[kind] ?? notificationTypes.info;
        duration = kind === 'pending' ? 0 : type.duration;
        element.dataset.portalNotification = kind === 'pending' ? 'info' : kind;
        element.toggleAttribute('data-portal-notification-pending', kind === 'pending');
        announcement.setAttribute('role', kind === 'error' ? 'alert' : 'status');
        symbol.textContent = type.icon;
        title.textContent = type.title;
        text.textContent = message;
        startTimer();
    }

    close.addEventListener('click', () => dismiss(true));
    for (const event of ['mouseenter', 'focusin']) element.addEventListener(event, () => clearTimeout(timer));
    for (const event of ['mouseleave', 'focusout']) element.addEventListener(event, () => requestAnimationFrame(startTimer));
    stack.prepend(element);
    return { update, dismiss };
}

/** Exibe ou atualiza uma notificação sem reservar espaço no documento. */
export function showPortalNotification(message, { dialog = null, key = Symbol(), toFocus = null, retry = null } = {}) {
    const stack = stackFor(dialog);
    if (!stack) return;
    let items = stacks.get(stack);
    if (!items) {
        items = new Map();
        stacks.set(stack, items);
    }
    const existing = items.get(key);
    if (!message?.text) {
        existing?.dismiss(true);
        return;
    }
    const kind = Object.hasOwn(notificationTypes, message.kind) || message.kind === 'pending' ? message.kind : 'info';
    const item = existing ?? createNotification(stack, items, key, toFocus);
    items.set(key, item);
    if (items.size > 4) items.values().next().value.dismiss();
    if (stack.hasAttribute('popover') && !stack.matches(':popover-open')) stack.showPopover();
    item.update(kind, message.text, retry);
}

export function clearPortalNotifications() {
    const stack = document.getElementById('portal-notifications');
    for (const item of stacks.get(stack)?.values() ?? []) item.dismiss();
}

/** Consome avisos produzidos pelo PHP quando a seção ou um fragmento é montado. */
export function showRenderedNotifications(root, seen, action) {
    for (const marker of root.querySelectorAll('[data-portal-message]')) {
        if (marker.closest('[data-portal-panel][hidden]')) continue;
        const { portalMessage: kind, portalNotificationKey: key, portalNotificationAction } = marker.dataset;
        const text = marker.textContent.trim();
        marker.remove();
        if (key && seen.get(key) === text && kind !== 'pending' && (!action || action !== portalNotificationAction)) continue;
        if (key && kind !== 'pending') seen.set(key, text);
        showPortalNotification({ kind, text }, { key });
    }
}
