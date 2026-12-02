import './portal-notifications.js';

const main = document.querySelector('.setup-main');
const requestProgress = main?.querySelector('[data-setup-progress]');
const jobPanel = main?.querySelector('[data-setup-job]');
const jobMessage = jobPanel?.querySelector('[data-job-message]');
const pollError = jobPanel?.querySelector('[data-job-poll-error]');
const device = jobPanel?.querySelector('[data-device]');
const deviceCode = device?.querySelector('[data-device-code]');
const deviceLink = device?.querySelector('[data-device-link]');
const operationProgress = {
    create_account: 'Criando a conta administrativa.',
    refresh: 'Verificando o estado da instância.',
    install_start: 'Iniciando a instalação do Codex CLI.',
    login_start: 'Iniciando a autenticação do Codex.',
    job_check: 'Verificando o andamento da operação.',
    job_cancel: 'Solicitando o cancelamento da operação.',
    back: 'Voltando à etapa anterior.',
    cancel: 'Pausando a configuração.',
    console: 'Preparando a retomada pelo console.',
    finish: 'Encerrando o assistente.',
};
const jobStatuses = ['running', 'awaiting_authorization', 'succeeded', 'failed', 'cancelled', 'expired'];
let submittingForm = null;
let disableTimer = null;
let disabledButtons = [];
let pollTimer = null;
let pollController = null;
let pollingPaused = false;

function writeStatus(region, message, working = false) {
    if (region.textContent !== message) region.textContent = message;
    region.toggleAttribute('data-setup-working', working);
}

function stopPolling() {
    clearTimeout(pollTimer);
    pollTimer = null;
    const controller = pollController;
    pollController = null;
    controller?.abort();
}

function schedulePoll(delay) {
    if (jobPanel && !submittingForm && !pollingPaused && pollTimer === null && pollController === null) {
        pollTimer = setTimeout(pollJob, delay);
    }
}

function updateDevice(authorization) {
    device.hidden = !authorization;
    const code = authorization?.code ?? '';
    if (deviceCode.textContent !== code) deviceCode.textContent = code;
    if (authorization) {
        if (deviceLink.getAttribute('href') !== authorization.url) deviceLink.href = authorization.url;
    } else {
        deviceLink.removeAttribute('href');
    }
}

async function pollJob() {
    pollTimer = null;
    const controller = new AbortController();
    pollController = controller;
    const deadline = setTimeout(() => controller.abort(), 12000);
    try {
        const response = await fetch('/setup.php?job=1', {
            cache: 'no-store',
            credentials: 'same-origin',
            signal: controller.signal,
        });
        const result = await response.json();
        if (pollController !== controller) return;
        if (!response.ok || result?.ok !== true || (result.job !== null && !jobStatuses.includes(result.job?.status))) {
            throw new Error();
        }
        writeStatus(pollError, '');
        const job = result.job;
        if (job?.status === 'running' || job?.status === 'awaiting_authorization') {
            writeStatus(jobMessage, job.message, job.status === 'running');
            updateDevice(job.status === 'awaiting_authorization' ? job : null);
        } else {
            updateDevice(null);
            writeStatus(jobMessage, 'Atualizando o resultado da operação.', true);
            pollingPaused = true;
            window.location.reload();
        }
    } catch {
        if (pollController === controller) {
            writeStatus(pollError, 'A atualização automática está indisponível. Use Verificar status.');
        }
    } finally {
        clearTimeout(deadline);
        if (pollController === controller) {
            pollController = null;
            schedulePoll(2500);
        }
    }
}

main?.addEventListener('submit', (event) => {
    if (event.defaultPrevented) return;
    if (submittingForm) {
        event.preventDefault();
        return;
    }

    const action = event.submitter?.value;
    submittingForm = event.target;
    stopPolling();
    if (pollError) writeStatus(pollError, '');
    const message = operationProgress[action] ?? submittingForm.dataset.progress ?? 'Carregando a próxima etapa.';
    writeStatus(requestProgress, message, true);
    submittingForm.setAttribute('aria-busy', 'true');
    // O navegador ainda precisa incluir o botão acionado nos dados do POST.
    disableTimer = setTimeout(() => {
        disabledButtons = Array.from(main.querySelectorAll('button[type="submit"]:enabled'));
        disabledButtons.forEach((button) => { button.disabled = true; });
    }, 0);
});

window.addEventListener('pagehide', () => {
    pollingPaused = true;
    stopPolling();
});

window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return;
    clearTimeout(disableTimer);
    disabledButtons.forEach((button) => { button.disabled = false; });
    disabledButtons = [];
    if (submittingForm) {
        submittingForm.removeAttribute('aria-busy');
        submittingForm = null;
        writeStatus(requestProgress, '');
    }
    pollingPaused = false;
    schedulePoll(1200);
});

schedulePoll(1200);
