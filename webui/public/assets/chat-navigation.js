export function portalSection(url) {
    return url.searchParams.get('section') ?? 'conversas';
}

export function openChatList(chat, { mobileOnly = true } = {}) {
    if (!chat || (mobileOnly && !window.matchMedia('(max-width: 820px)').matches)) return;
    const event = new Event('portal:chat-list', { cancelable: true });
    // A seção pode chegar enquanto o módulo de conversas ainda está carregando.
    if (chat.dispatchEvent(event)) chat.dataset.chatPanel = 'threads';
}

// Só percorre o histórico quando esta montagem criou a entrada anterior da lista.
export function bindChatNavigation(chat, media, showPanel) {
    const key = 'onmyojiChatPanel';
    const returnKey = 'onmyojiChatListReturn';
    const listReturn = crypto.getRandomValues(new Uint32Array(4)).join('-');
    const onChatRoute = () => portalSection(new URL(location.href)) === 'conversas';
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

    function replaceWithList() {
        const state = { ...history.state, [key]: 'threads' };
        delete state[returnKey];
        history.replaceState(state, '');
    }

    chat.addEventListener('portal:chat-list', (event) => {
        event.preventDefault();
        restorePanel('threads', false);
        if (media.matches && onChatRoute() && history.state?.[key] !== 'threads') {
            replaceWithList();
        }
    });

    window.addEventListener('popstate', (event) => {
        if (!chat.isConnected || !onChatRoute() || !event.state?.[key] || event.state[key] === panel) return;
        restorePanel(event.state[key]);
    });

    return (next) => {
        const previous = panel;
        panel = next;
        if (restoring || !media.matches || !chat.isConnected || !onChatRoute()) return false;
        const current = history.state?.[key];
        if (next === 'threads') {
            if (previous !== 'threads' && current !== 'threads' && history.state?.[returnKey] === listReturn) {
                history.back();
            } else if (current !== 'threads') {
                replaceWithList();
            }
        } else if (!current || current === 'threads') {
            replaceWithList();
            history.pushState({ ...history.state, [key]: next, [returnKey]: listReturn }, '');
        } else if (current !== next) {
            history.replaceState({ ...history.state, [key]: next }, '');
        }
        return false;
    };
}
