// A URL de consentimento fica somente no diálogo que a solicitou.
const sessions = new WeakMap();
const pending = new Set(['creating', 'awaiting', 'processing']);
const messages = {
    idle: '',
    creating: 'Preparando a autorização…',
    awaiting: 'Aguardando seu consentimento. Após autorizar, volte a esta aba.',
    processing: 'Confirmando a autorização e salvando a credencial no KeePass…',
    completed: 'Conta autorizada. Teste a conexão do perfil antes de ativá-lo.',
    cancelled: 'Autorização cancelada.',
    denied: 'Autorização recusada pelo usuário.',
    expired: 'O link expirou. Gere um novo link para continuar.',
    interrupted: 'A autorização foi interrompida. Confira a conexão antes de tentar novamente.',
    failed: 'Não foi possível concluir a autorização. Confira as credenciais e a URL cadastrada no provedor.'
};

function clearConsent(dialog) {
    const link = dialog.querySelector('[data-oauth-consent]');
    link.hidden = true;
    link.removeAttribute('href');
}

async function request(dialog, action) {
    const session = sessions.get(dialog);
    if (!dialog.open || !dialog.isConnected || !session || session.busy) return;
    // Uma sessão pode ter terminado enquanto a consulta estava indisponível.
    if (action === 'active' && session.id) action = 'status';
    session.busy = true;
    clearTimeout(session.timer);
    const form = dialog.querySelector('form');
    const label = dialog.querySelector('[data-oauth-status]');
    const start = dialog.querySelector('[data-oauth-action="start"]');
    const cancel = dialog.querySelector('[data-oauth-action="cancel"]');
    const retry = dialog.querySelector('[data-oauth-action="active"]');
    const link = dialog.querySelector('[data-oauth-consent]');
    const body = new FormData(form);
    body.set('action', form.dataset.provider + ':oauth_' + action);
    if (action === 'start') body.set('callback_url', form.dataset.callback);
    if (action === 'start' || action === 'cancel') body.set('confirm', '1');
    if (action === 'status' || action === 'cancel') body.set('session_id', session.id);
    cancel.disabled = true;
    retry.hidden = true;
    if (action !== 'status') {
        label.removeAttribute('data-success');
        label.classList.remove('mcp-oauth-warning');
        label.textContent = action === 'start' ? 'Gerando link…' :
            action === 'cancel' ? 'Cancelando autorização…' : 'Consultando autorização…';
        clearConsent(dialog);
        cancel.hidden = true;
        if (start) start.disabled = true;
    }
    try {
        const response = await fetch(form.getAttribute('action'), {
            method: 'POST', body, headers: { Accept: 'application/json' }, cache: 'no-store'
        });
        const result = await response.json();
        if (sessions.get(dialog) !== session || !dialog.open) return;
        if (!response.ok || !result.ok) {
            throw new Error(result.message?.text || 'A sessão do painel expirou. Atualize a página.');
        }
        const data = result.oauth;
        const waiting = pending.has(data.status);
        session.id = waiting ? data.sessionId : null;
        if (data.authorizationUrl) {
            link.href = data.authorizationUrl;
            link.hidden = false;
        }
        if (data.status !== 'awaiting') clearConsent(dialog);
        const text = data.status === 'awaiting' && link.hidden
            ? 'Já existe uma autorização em curso. Use o link gerado anteriormente ou cancele para gerar outro.'
            : data.detail || messages[data.status];
        if (label.textContent !== text) label.textContent = text;
        label.toggleAttribute('data-success', data.status === 'completed');
        label.classList.toggle('mcp-oauth-warning', ['failed', 'interrupted', 'expired', 'denied'].includes(data.status));
        if (start) {
            start.hidden = waiting;
            start.disabled = false;
        }
        cancel.hidden = data.status !== 'awaiting';
        if (waiting) session.timer = setTimeout(() => request(dialog, 'status'), 3500);
    } catch (error) {
        if (sessions.get(dialog) !== session || !dialog.open) return;
        label.classList.add('mcp-oauth-warning');
        label.textContent = error instanceof SyntaxError ? 'Atualize a página e entre novamente no painel.' : error.message;
        retry.hidden = false;
        cancel.hidden = true;
        if (start) start.hidden = true;
    } finally {
        session.busy = false;
        if (sessions.get(dialog) === session) cancel.disabled = false;
    }
}

document.addEventListener('click', event => {
    const opener = event.target.closest('[data-portal-show-dialog]');
    if (opener) {
        const dialog = document.getElementById(opener.dataset.portalShowDialog);
        if (!dialog?.matches('[data-mcp-oauth]')) return;
        setTimeout(() => {
            if (!dialog.open || sessions.has(dialog)) return;
            const session = {};
            sessions.set(dialog, session);
            dialog.addEventListener('close', () => {
                clearTimeout(session.timer);
                clearConsent(dialog);
                sessions.delete(dialog);
            }, { once: true });
            request(dialog, 'active');
        });
        return;
    }
    const button = event.target.closest('[data-oauth-action]');
    if (button) request(button.closest('dialog'), button.dataset.oauthAction);
});
