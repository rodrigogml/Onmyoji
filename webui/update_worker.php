<?php

declare(strict_types=1);

$root = dirname(__DIR__);
require __DIR__ . '/src/update.php';
$id = $argv[1] ?? '';
$job = updateReadJob($root);
if (!is_string($id) || preg_match('/\A[a-f0-9]{32}\z/', $id) !== 1 || $job === null
    || $job['id'] !== $id || $job['status'] !== 'queued'
    || !is_string($job['revision'] ?? null) || !is_bool($job['local'] ?? null)) {
    exit(2);
}
$operation = $job['operation'] ?? 'merge';
$job['status'] = 'running';
$job['step'] = 'validate';
$job['phase'] = updateJobPhase($job);
$job['message'] = WEBUI_UPDATE_JOB_STEPS['validate'];
$integrating = false;
$restartStarted = false;
$restartStartedAt = null;
$progress = static function (string $step) use ($root, &$job, &$integrating, &$restartStarted, &$restartStartedAt): void {
    if (($job['step'] ?? null) === $step) {
        return;
    }
    $job['step'] = $step;
    $job['phase'] = updateJobPhase($job);
    $job['message'] = WEBUI_UPDATE_JOB_STEPS[$step];
    if ($step === 'merge') {
        $integrating = true;
    }
    if ($step === 'stop') {
        $restartStartedAt ??= hrtime(true);
    }
    if (in_array($step, ['start', 'restart'], true)) {
        $restartStarted = true;
        $restartStartedAt ??= hrtime(true);
        $job['deadline'] ??= time() + WEBUI_UPDATE_DAEMON_WAIT_SECONDS;
    }
    try {
        updateWriteJob($root, $job);
    } catch (RuntimeException $error) {
        // A exibição do progresso não interrompe a sequência de parada e partida do daemon.
        error_log($error->getMessage());
    }
};

$headBefore = null;
try {
    $headBefore = $operation === 'daemon' ? (updateWindowsReadRecovery($root)['before'] ?? null) : updateCommit($root, 'HEAD');
} catch (RuntimeException $error) {
    error_log($error->getMessage());
}

try {
    updateWriteJob($root, $job);
    $result = match ($operation) {
        'daemon' => resumeUpdate($root, $job['revision'], $job['local'], progress: $progress),
        'restart' => updateRestartDaemon($root, $job['revision'], $progress),
        'merge' => applyUpdate($root, $job['revision'], $job['local'], $job['preservation'] ?? '', $job['commitMessage'] ?? '',
            progress: $progress),
        default => throw new RuntimeException('A etapa da atualização é inválida.'),
    };
    $job['status'] = 'success';
    $job['message'] = $restartStarted ? $result . ' O reinício levou ' . daemonRestartDuration($restartStartedAt) . '.' : $result;
    $job['restarted'] = $restartStarted;
    if (($integrating || $operation === 'daemon') && $headBefore !== null) {
        try {
            $head = updateCommit($root, 'HEAD');
            $job['reload'] = $head !== null && $head !== $headBefore;
        } catch (RuntimeException $error) {
            error_log($error->getMessage());
        }
    }
} catch (Throwable $error) {
    $job['status'] = 'error';
    $job['kind'] = $error instanceof UpdateCancelled ? 'cancelled' : 'error';
    $job['message'] = $error instanceof RuntimeException ? $error->getMessage()
        : 'A atualização falhou. Confira o estado do serviço e a recuperação.';
}
$job['finished'] = time();
unset($job['revision'], $job['local'], $job['preservation'], $job['commitMessage']);
updateWriteJob($root, $job);
