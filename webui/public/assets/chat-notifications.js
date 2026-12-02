import { showPortalNotification } from './portal-notifications.js';

// O portal preserva o chat fora do DOM ao navegar. Uma resposta tardia só diz respeito à conversa aberta.
export function notifyChat(control, message, options) {
    if (!control.isConnected || (options.dialog && !options.dialog.open)) return;
    showPortalNotification(message, { ...options, toFocus: control });
}

export function showChatFeedback(region, text = '', kind = '') {
    if (region.textContent !== text) region.textContent = text;
    if (kind && text) region.dataset.kind = kind;
    else delete region.dataset.kind;
}
