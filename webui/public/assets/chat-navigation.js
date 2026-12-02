export function openMobileChatList(chat) {
    if (!chat || !window.matchMedia('(max-width: 820px)').matches) return;
    const event = new Event('portal:chat-list', { cancelable: true });
    // A seção pode chegar enquanto o módulo de conversas ainda está carregando.
    if (chat.dispatchEvent(event)) chat.dataset.chatPanel = 'threads';
}

// Keep mobile panel navigation inside the chat before leaving the page.
export function bindChatNavigation(chat, media, showPanel) {
    const key = 'onmyojiChatPanel';
    const url = location.href;
    let restoring = false;
    let panel = chat.dataset.chatPanel;

    function restorePanel(next, focus) {
        restoring = true;
        try {
            showPanel(next, focus);
        } finally {
            restoring = false;
        }
    }

    chat.addEventListener('portal:chat-list', (event) => {
        event.preventDefault();
        restorePanel('threads', false);
        if (location.href === url && history.state?.[key] !== 'threads') {
            history.replaceState({ ...history.state, [key]: 'threads' }, '');
        }
    });

    window.addEventListener('popstate', (event) => {
        if (!chat.isConnected || location.href !== url || !event.state?.[key] || event.state[key] === panel) return;
        restorePanel(event.state[key]);
    });

    return (next) => {
        const previous = panel;
        panel = next;
        if (restoring || !media.matches || !chat.isConnected || location.href !== url) return false;
        const current = history.state?.[key];
        if (next === 'threads') {
            if (previous !== 'threads' && current && current !== 'threads') {
                history.back();
                return false;
            }
        } else if (!current || current === 'threads') {
            history.replaceState({ ...history.state, [key]: 'threads' }, '', url);
            history.pushState({ ...history.state, [key]: next }, '', url);
        } else if (current !== next) {
            history.replaceState({ ...history.state, [key]: next }, '', url);
        }
        return false;
    };
}
