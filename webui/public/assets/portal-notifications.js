const notificationTypes = {
    error: { title: 'Erro', icon: '!', duration: 0 },
    warning: { title: 'Aviso', icon: '!', duration: 0 },
    info: { title: 'Informação', icon: 'i', duration: 7000 },
    success: { title: 'Sucesso', icon: '✓', duration: 7000 },
};

const stacks = new WeakMap();
const dismissed = new WeakMap();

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
    announcement.setAttribute('aria-atomic', 'true');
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
    retry.hidden = true;
    const link = document.createElement('a');
    link.className = 'portal-notification-link';
    link.textContent = 'Abrir conversa';
    link.hidden = true;
    announcement.append(title, text);
    copy.append(announcement, retry);
    element.append(symbol, copy, close);
    let timer, duration, currentKind, currentText;

    function dismiss(restoreFocus = false, remember = false) {
        clearTimeout(timer);
        if (!element.isConnected) return;
        if (remember && typeof key === 'string') {
            const history = dismissed.get(stack);
            history.set(key, [currentKind, currentText]);
            if (history.size > 100) history.delete(history.keys().next().value);
        }
        const focused = restoreFocus && element.contains(document.activeElement);
        items.delete(key);
        element.remove();
        if (items.size === 0 && stack.hasAttribute('popover') && stack.matches(':popover-open')) stack.hidePopover();
        if (focused) {
            const next = stack.querySelector('[data-portal-notification-close]');
            const fallback = toFocus?.isConnected ? toFocus : stack.closest('dialog')?.querySelector('[data-portal-close-dialog]');
            (next ?? fallback ?? document.getElementById('main-content') ?? document.querySelector('form input:not([type=hidden])'))?.focus({ preventScroll: true });
        }
    }

    function startTimer() {
        clearTimeout(timer);
        if (duration && element.isConnected && !element.matches(':hover, :focus-within')) timer = setTimeout(() => dismiss(false, true), duration);
    }

    function update(kind, message, retryOperation, conversationLink, retryLabel) {
        link.hidden = !conversationLink;
        if (conversationLink) {
            link.href = conversationLink;
            copy.append(link);
        } else link.remove();
        if (!retryOperation && retry === document.activeElement) close.focus({ preventScroll: true });
        retry.onclick = retryOperation;
        retry.textContent = retryLabel;
        retry.hidden = !retryOperation;
        if (kind === currentKind && message === currentText) return;
        currentKind = kind;
        currentText = message;
        const type = notificationTypes[kind] ?? notificationTypes.info;
        duration = type.duration;
        element.dataset.portalNotification = kind;
        announcement.setAttribute('role', kind === 'error' ? 'alert' : 'status');
        symbol.textContent = type.icon;
        title.textContent = type.title;
        text.textContent = message;
        startTimer();
    }

    element.addEventListener('click', (event) => {
        if (!link.hidden && !close.contains(event.target)) {
            if (!link.contains(event.target)) link.click();
            else setTimeout(() => dismiss(false, true), 0);
            return;
        }
        if (!retry.contains(event.target)) dismiss(true, true);
    });
    for (const event of ['mouseenter', 'focusin']) element.addEventListener(event, () => clearTimeout(timer));
    for (const event of ['mouseleave', 'focusout']) element.addEventListener(event, () => requestAnimationFrame(startTimer));
    stack.prepend(element);
    return { update, dismiss };
}

/** Exibe ou atualiza uma notificação sem reservar espaço no documento. */
export function showPortalNotification(message, { dialog = null, key = Symbol(), toFocus = null, retry = null,
    passive = false, conversationLink = null, retryLabel = 'Consultar novamente' } = {}) {
    if (message?.kind === 'pending') return;
    const stack = stackFor(dialog);
    if (!stack) return;
    let items = stacks.get(stack);
    if (!items) {
        items = new Map();
        stacks.set(stack, items);
        dismissed.set(stack, new Map());
    }
    const existing = items.get(key);
    if (!message?.text) {
        existing?.dismiss(true);
        dismissed.get(stack).delete(key);
        return;
    }
    const kind = Object.hasOwn(notificationTypes, message.kind) ? message.kind : 'info';
    const history = dismissed.get(stack);
    const previous = history.get(key);
    if (passive && previous?.[0] === kind && previous[1] === message.text) return;
    history.delete(key);
    const item = existing ?? createNotification(stack, items, key, toFocus);
    items.set(key, item);
    if (stack.hasAttribute('popover') && !stack.matches(':popover-open')) stack.showPopover();
    item.update(kind, message.text, retry, conversationLink, retryLabel);
}

export function clearPortalNotifications() {
    const stack = document.getElementById('portal-notifications');
    for (const item of stacks.get(stack)?.values() ?? []) item.dismiss();
    dismissed.get(stack)?.clear();
}

/** Consome os avisos produzidos pelo PHP para a ação que atualizou o fragmento. */
export function showRenderedNotifications(root, action, passive = false) {
    for (const marker of root.querySelectorAll('[data-portal-message]')) {
        if (marker.closest('[data-portal-panel][hidden]')) continue;
        const { portalMessage: kind, portalNotificationKey: key, portalNotificationAction, portalNotificationRetry } = marker.dataset;
        const text = marker.textContent.trim();
        marker.remove();
        if (portalNotificationAction && portalNotificationAction !== action) continue;
        const retry = portalNotificationRetry ? () => document.getElementById(portalNotificationRetry)?.requestSubmit() : null;
        showPortalNotification({ kind, text }, { key: key || text, retry, passive: passive || !action || portalNotificationAction !== action });
    }
}

// O navegador ainda aplica as restrições do formulário. A primeira falha usa a
// mesma apresentação e foco, tanto em uma página inteira quanto em um diálogo.
let firstInvalid = null;
document.addEventListener('invalid', (event) => {
    const field = event.target;
    if (!field.form || !field.validity || !document.getElementById('portal-notifications')) return;
    event.preventDefault();
    if (firstInvalid) return;
    firstInvalid = field;
    queueMicrotask(() => {
        firstInvalid = null;
        if (!field.isConnected || field.validity.valid) return;
        const label = field.labels?.[0]?.textContent.trim() || field.getAttribute('aria-label');
        const { valueMissing, patternMismatch, customError } = field.validity;
        let reason = field.validationMessage;
        if (!customError && valueMissing) {
            reason = 'Preencha este campo.';
        } else if (!customError && patternMismatch) {
            const limit = Number(field.dataset.portalPatternMaxLength);
            const length = [...field.value].length;
            reason = limit > 0 && length > limit
                ? `Use no máximo ${limit} caracteres. Você digitou ${length}.`
                : (field.dataset.portalPatternMessage || reason);
        }
        field.setAttribute('aria-invalid', 'true');
        field.focus();
        showPortalNotification({ kind: 'error', text: label ? `${label} — ${reason}` : reason },
            { dialog: field.closest('dialog'), key: 'validation', toFocus: field });
    });
}, true);
for (const type of ['input', 'change']) document.addEventListener(type, ({ target }) => {
    if (target.getAttribute('aria-invalid') !== 'true' || !target.validity?.valid) return;
    target.removeAttribute('aria-invalid');
    showPortalNotification(null, { dialog: target.closest('dialog'), key: 'validation' });
});

if (document.querySelector('[data-portal-standalone]')) showRenderedNotifications(document);
