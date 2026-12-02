// Keep mobile panel navigation inside the chat before leaving the page.
export function bindChatNavigation(chat, media, showPanel) {
    const key = 'onmyojiChatPanel';
    const url = location.href;
    let restoring = false;
    let panel = chat.dataset.chatPanel;

    window.addEventListener('popstate', (event) => {
        if (!chat.isConnected || location.href !== url || !event.state?.[key] || event.state[key] === panel) return;
        restoring = true;
        try {
            showPanel(event.state[key]);
        } finally {
            restoring = false;
        }
    });

    return (next) => {
        const previous = panel;
        panel = next;
        if (restoring || !media.matches) return false;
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
