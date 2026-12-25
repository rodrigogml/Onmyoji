// O portal e o service worker constroem o destino localmente. Nenhum texto do e-mail entra aqui.
export function noticeContent(item) {
    if (typeof item?.id !== 'string' || !/^[A-Za-z0-9_-]{24}$/.test(item.id)) return null;
    if (item.kind === 'test') {
        return { text: 'As notificações estão funcionando neste dispositivo.', href: '?section=notificacoes' };
    }
    if (item.kind !== 'email.received' || typeof item.conversation !== 'string'
        || !/^[A-Za-z0-9_-]{16,64}$/.test(item.conversation)) return null;
    return { text: 'Nova conversa iniciada a partir de um e-mail.',
        href: '?section=conversas&conversation=' + encodeURIComponent(item.conversation) };
}
