const phases = ['preserve', 'pull', 'daemon', 'reload'];
const actionPhase = new Map([
    ['update:preserve-local', 'preserve'],
    ['update:publish-local', 'preserve'],
    ['update:retry-push', 'preserve'],
    ['update:synchronize-gitignore', 'preserve'],
    ['update:restore-local', 'preserve'],
    ['update:keep-backup', 'preserve'],
    ['update:apply', 'pull'],
    ['update:resume', 'daemon'],
    ['update:restart-daemon', 'daemon'],
]);
const localMethods = { publish: 'Commit e push', commit: 'Commit', stash: 'Stash' };
const stateLabel = {
    waiting: 'Aguardando', running: 'Em andamento', done: 'Concluído', failed: 'Falhou', skipped: 'Dispensado',
};
const runningJobs = ['queued', 'running'];
const updateReconnectTimeout = 120_000;

export function createUpdateProgress(main, reportTimeout) {
    let attempt;
    let clock;
    let reloadTimer;

    const list = () => main.querySelector('[data-update-progress]');
    const trigger = () => main.querySelector('#update-guide-trigger');
    const daemonWaitSeconds = () => Number(list().dataset.daemonWaitSeconds);

    function mark(phase, state, detail = '') {
        attempt.steps[phase] = { state, detail };
    }

    function skipPreservation() {
        if (attempt.steps.preserve.state === 'waiting') {
            mark('preserve', 'skipped', 'Nenhuma alteração local pendente.');
        }
    }

    function advance(phase, message = '') {
        if (phase === 'daemon') mark('pull', 'done');
        if (phase !== 'preserve') skipPreservation();
        mark(phase, 'running', message);
    }

    function setRequestBusy() {
        const button = trigger();
        if (!button) return;
        const waiting = attempt?.request || (attempt?.awaitingJob && attempt.disconnected && !attempt.timedOut);
        if (waiting && !button.hasAttribute('data-portal-busy')) {
            button.dataset.updateRequestDisabled = String(button.disabled);
            button.disabled = true;
            button.setAttribute('data-portal-busy', '');
            button.setAttribute('aria-busy', 'true');
        } else if (!waiting && button.hasAttribute('data-update-request-disabled')) {
            button.disabled = button.dataset.updateRequestDisabled === 'true';
            delete button.dataset.updateRequestDisabled;
            button.removeAttribute('data-portal-busy');
            button.removeAttribute('aria-busy');
        }
    }

    function draw() {
        const progress = list();
        if (!progress) return;
        progress.hidden = !attempt;
        setRequestBusy();
        if (!attempt) return;
        for (const row of progress.querySelectorAll('[data-update-phase]')) {
            const { state, detail } = attempt.steps[row.dataset.updatePhase];
            row.hidden = attempt.preservationOnly && row.dataset.updatePhase !== 'preserve';
            row.dataset.state = state;
            if (state === 'running') row.setAttribute('aria-current', 'step');
            else row.removeAttribute('aria-current');
            row.querySelector('[data-update-state-label]').textContent = stateLabel[state];
            const message = row.querySelector('[data-update-detail]');
            message.textContent = detail;
            message.hidden = detail === '';
        }
        drawCountdown();
    }

    function drawCountdown() {
        const countdown = list()?.querySelector('[data-update-countdown]');
        if (!countdown || !attempt) return;
        const remaining = Math.max(0, Math.ceil((attempt.deadline - Date.now()) / 1000));
        countdown.hidden = !attempt.deadline || attempt.steps.daemon.state !== 'running';
        if (!countdown.hidden) countdown.textContent = `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, '0')}`;
        if (remaining || !attempt.disconnected || attempt.timedOut) return;

        const phase = reconnectPhase();
        const message = phase === 'daemon'
            ? `O portal não voltou a responder no prazo de ${daemonWaitSeconds() / 60} minutos. A retomada do daemon não pôde ser confirmada.`
            : 'O portal deixou de responder durante a atualização. Não foi possível confirmar o andamento desta etapa.';
        attempt.timedOut = true;
        trigger()?.removeAttribute('data-portal-busy');
        trigger()?.removeAttribute('aria-busy');
        mark(phase, 'failed', message);
        draw();
        reportTimeout(message);
    }

    function setDeadline(deadline) {
        attempt.deadline = deadline;
        clearInterval(clock);
        if (deadline) clock = setInterval(drawCountdown, 1000);
    }

    function reset() {
        attempt = null;
        clearInterval(clock);
        clearTimeout(reloadTimer);
        draw();
    }

    function createAttempt(previousJob = '', preservationOnly = false) {
        attempt = {
            previousJob, preservationOnly, jobId: '', phase: 'pull', request: null, awaitingJob: false,
            deadline: 0, disconnected: false, timedOut: false, finished: false,
            steps: Object.fromEntries(phases.map((phase) => [phase, { state: 'waiting', detail: '' }])),
        };
    }

    function openGuide() {
        reset();
        const progress = list();
        if (!progress) return;
        createAttempt(progress.dataset.jobId);
        const stage = progress.closest('[data-update-guide]')?.dataset.updateGuide;
        if (['merge', 'restart'].includes(stage)) skipPreservation();
        if (stage === 'restart') mark('pull', 'done');
        draw();
    }

    function begin(formAction, preservation, mode) {
        const phase = actionPhase.get(formAction);
        if (!mode || !phase) return null;
        if (mode === 'preservation') {
            reset();
            createAttempt(list()?.dataset.jobId, true);
        } else if (!attempt) openGuide();
        if (!attempt) return null;
        const method = formAction === 'update:publish-local' ? 'Commit e push' : localMethods[preservation];
        const request = { phase, method: method ?? (formAction === 'update:retry-push' ? 'Push' : '') };
        attempt.request = request;
        attempt.phase = phase;
        advance(phase, request.method);
        draw();
        return request;
    }

    function finish(request, reply) {
        if (!request || attempt?.request !== request) return;
        attempt.request = null;
        if (reply.message?.kind === 'cancelled') mark(request.phase, 'failed', reply.message.text);
        else if (reply.ok && request.phase === 'preserve') mark('preserve', 'done', request.method);
        else if (reply.ok) attempt.awaitingJob = true;
        else mark(request.phase, 'failed', reply.message?.text || 'Não foi possível confirmar o resultado desta etapa.');
        draw();
    }

    function hasPendingJob() {
        return Boolean(attempt && !attempt.finished && (attempt.jobId || attempt.awaitingJob));
    }

    function reconnectPhase() {
        // O portal pode cair antes de o navegador receber a fase de reinício do job já confirmado.
        return attempt.jobId ? 'daemon' : attempt.phase;
    }

    function transportFailure(request) {
        if (request && attempt?.request === request) {
            if (request.phase === 'preserve') return false;
            attempt.request = null;
            attempt.awaitingJob = true;
        }
        if (!hasPendingJob()) return false;
        const phase = reconnectPhase();
        if (!attempt.deadline) {
            const timeout = phase === 'daemon' ? daemonWaitSeconds() * 1000 : updateReconnectTimeout;
            setDeadline(Date.now() + timeout);
        }
        attempt.disconnected = true;
        if (!attempt.timedOut) {
            advance(phase, phase === 'daemon'
                ? 'Aguardando a retomada do daemon e a resposta do portal…'
                : 'Aguardando o portal voltar a responder…');
        }
        draw();
        return true;
    }

    function completeJob(job) {
        attempt.finished = true;
        setDeadline(0);
        if (job.jobStatus === 'error') {
            advance(attempt.phase);
            mark(attempt.phase, 'failed', job.jobMessage);
            return;
        }

        if (job.jobReload !== 'true') {
            if (attempt.phase === 'daemon' && job.jobRestarted === 'true') {
                mark('pull', 'skipped');
                mark('daemon', 'done', job.jobMessage);
                mark('reload', 'skipped');
            } else {
                mark(attempt.phase, 'skipped', job.jobMessage);
            }
            return;
        }
        skipPreservation();
        mark('pull', 'done');
        if (job.jobRestarted === 'true') mark('daemon', 'done');
        else mark('daemon', 'skipped', 'O reinício não foi necessário.');
        mark('reload', 'running');
        reloadTimer = setTimeout(() => window.location.reload(), 450);
    }

    function sync() {
        const progress = list();
        if (!progress) {
            reset();
            return;
        }
        const job = progress.dataset;
        const busy = runningJobs.includes(job.jobStatus);
        if (busy && !attempt) createAttempt();
        if (attempt && !attempt.preservationOnly && !attempt.finished && job.jobId && job.jobId !== attempt.previousJob) {
            attempt.jobId = job.jobId;
            attempt.awaitingJob = false;
            attempt.phase = job.jobPhase === 'daemon' ? 'daemon' : 'pull';
            if (attempt.disconnected && attempt.phase === 'pull') mark('daemon', 'waiting');
            attempt.disconnected = false;
            if (busy) {
                attempt.timedOut = false;
                setDeadline(Number(job.jobDeadline || 0) * 1000);
                advance(attempt.phase, job.jobMessage);
            } else {
                completeJob(job);
            }
        } else if (attempt?.awaitingJob && attempt.disconnected) {
            attempt.awaitingJob = false;
            attempt.disconnected = false;
            setDeadline(0);
            mark(attempt.phase, 'failed', 'O portal voltou a responder, mas não confirmou o início desta etapa.');
        }
        draw();
    }

    return { openGuide, reset, begin, finish, sync, transportFailure, hasPendingJob };
}
