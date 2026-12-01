import { showPortalNotification } from './portal-notifications.js';

const card = document.querySelector('.setup-card');
const submitButtons = document.querySelectorAll('.setup-main button[type="submit"]');
const operationProgress = {
    install_start: 'Iniciando a instalação do Codex CLI.',
    login_start: 'Iniciando a autenticação do Codex.',
    job_cancel: 'Solicitando o cancelamento da operação.',
};
let busy = false;

document.addEventListener('submit', (event) => {
    if (busy) {
        event.preventDefault();
        return;
    }

    const action = event.submitter?.value;
    const message = operationProgress[action] ?? event.target.dataset.progress;
    if (!message || !['catalog', 'complete', 'install_start', 'login_start', 'job_cancel'].includes(action)) {
        return;
    }

    busy = true;
    showPortalNotification({ kind: 'pending', text: message }, { key: 'setup:submit', toFocus: event.submitter });
    card.setAttribute('aria-busy', 'true');
    setTimeout(() => {
        submitButtons.forEach((button) => { button.disabled = true; });
    }, 0);
});

window.addEventListener('pageshow', () => {
    busy = false;
    showPortalNotification(null, { key: 'setup:submit' });
    card.removeAttribute('aria-busy');
    submitButtons.forEach((button) => { button.disabled = false; });
});

const jobPanel = document.querySelector('[data-setup-job]');
if (jobPanel) {
    let pollFailed = false;
    const device = jobPanel.querySelector('[data-device]');
    const deviceCode = device.querySelector('[data-device-code]');
    const deviceLink = device.querySelector('[data-device-link]');

    async function pollJob() {
        if (busy) {
            setTimeout(pollJob, 2500);
            return;
        }
        const controller = new AbortController();
        const deadline = setTimeout(() => controller.abort(), 12000);
        try {
            const response = await fetch('/setup.php?job=1', {
                cache: 'no-store',
                credentials: 'same-origin',
                signal: controller.signal,
            });
            const result = await response.json();
            if (!response.ok || !result.ok) {
                throw new Error();
            }
            if (!['running', 'awaiting_authorization'].includes(result.job?.status)) {
                if (busy) {
                    setTimeout(pollJob, 2500);
                } else {
                    window.location.reload();
                }
                return;
            }
            if (pollFailed) {
                showPortalNotification(null, { key: 'setup:poll' });
                pollFailed = false;
            }
            showPortalNotification({ kind: 'pending', text: result.job.message }, { key: 'setup:job', passive: true });
            if (result.job.status === 'awaiting_authorization') {
                deviceCode.textContent = result.job.code;
                deviceLink.href = result.job.url;
                device.hidden = false;
            } else {
                device.hidden = true;
                deviceCode.textContent = '';
                deviceLink.removeAttribute('href');
            }
        } catch {
            if (!pollFailed) {
                pollFailed = true;
                showPortalNotification({
                    kind: 'error', text: 'A atualização automática está indisponível. Use Verificar status.',
                }, { key: 'setup:poll' });
            }
        } finally {
            clearTimeout(deadline);
        }
        setTimeout(pollJob, 2500);
    }

    setTimeout(pollJob, 1200);
}
