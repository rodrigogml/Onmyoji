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
$job['message'] = WEBUI_UPDATE_JOB_STEPS['validate'];
$progress = static function (string $step) use ($root, &$job): void {
    if (($job['step'] ?? null) === $step) {
        return;
    }
    $job['step'] = $step;
    $job['message'] = WEBUI_UPDATE_JOB_STEPS[$step];
    try {
        updateWriteJob($root, $job);
    } catch (RuntimeException $error) {
        // A exibição do progresso não interrompe a sequência de parada e partida do daemon.
        error_log($error->getMessage());
    }
};
try {
    updateWriteJob($root, $job);
    $result = match ($operation) {
        'daemon' => resumeUpdate($root, $job['revision'], $job['local'], progress: $progress),
        'merge' => applyUpdate($root, $job['revision'], $job['local'], $job['preservation'] ?? '', $job['commitMessage'] ?? '',
            progress: $progress),
        default => throw new RuntimeException('A etapa da atualização é inválida.'),
    };
    $job['status'] = 'success';
    $job['message'] = $result;
} catch (Throwable $error) {
    $job['status'] = 'error';
    $job['kind'] = $error instanceof UpdateCancelled ? 'cancelled' : 'error';
    $job['message'] = $error instanceof RuntimeException ? $error->getMessage()
        : 'A atualização falhou. Confira o estado do serviço e a recuperação.';
}
$job['finished'] = time();
unset($job['revision'], $job['local'], $job['preservation'], $job['commitMessage'], $job['step']);
updateWriteJob($root, $job);
