<?php

declare(strict_types=1);

require_once __DIR__ . '/update.php';

function memoryMaintenanceCall(string $root, ?array $job = null): array
{
    $script = resolveOnmyojiPath($root, 'webui/memory_maintenance.py');
    if ($script === null || !updateSamePath($script, realpath($root) . DIRECTORY_SEPARATOR . 'webui'
            . DIRECTORY_SEPARATOR . 'memory_maintenance.py')) {
        throw new RuntimeException('O assistente de memória está indisponível. Confira a instalação do painel.');
    }
    $arguments = $job === null ? ['preview'] : ['run', $job['id']];
    $result = updateProcess($root, [updateWindowsPython($root), '-B', '-I', '-X', 'utf8', $script, ...$arguments],
        $job === null ? 25 : MEMORY_JOB_TIMEOUTS[$job['action']]);
    $reply = $result['code'] === 0 ? json_decode($result['stdout'], true, 8) : null;
    if (!is_array($reply) || ($reply['ok'] ?? false) !== true) {
        throw new RuntimeException($reply['message'] ?? 'Não foi possível confirmar a operação da memória. Verifique também o estado do daemon.');
    }
    return $reply;
}

function memoryMaintenanceStatus(string $root): array
{
    $job = daemonReadJob($root);
    $memory = isset(MEMORY_JOB_TIMEOUTS[$job['action'] ?? '']);
    $current = $memory ? array_intersect_key($job, array_flip(['action', 'status', 'message'])) : null;
    if ($memory && in_array($job['status'], ['queued', 'running'], true)) {
        return ['job' => $current];
    }
    try {
        $plan = memoryMaintenanceCall($root)['data'];
    } catch (RuntimeException $error) {
        if (($current['status'] ?? null) === 'error') {
            throw new RuntimeException($current['message'] . ' ' . $error->getMessage());
        }
        throw $error;
    }
    return ['job' => $current, 'busy' => updateJobInProgress($root),
        'recovery' => updateWindowsReadRecovery($root) !== null || updateReadLocalJournal($root) !== null, ...$plan];
}

function memoryStartMaintenance(string $root, string $action, string $revision): array
{
    $job = updateWithLock($root, static function () use ($root, $action, $revision): array {
        if (updateJobInProgress($root)) {
            throw new RuntimeException('Já há uma operação em andamento. Aguarde a conclusão.');
        }
        if (updateWindowsReadRecovery($root) !== null || updateReadLocalJournal($root) !== null) {
            throw new RuntimeException('Conclua a recuperação em Atualização do sistema antes de continuar.');
        }
        $plan = memoryMaintenanceCall($root)['data'];
        if (!isset(MEMORY_JOB_TIMEOUTS['memory_' . $action]) || !hash_equals($plan['revision'], $revision)
            || ($action === 'migrate') !== $plan['pending'] || ($action === 'rebuild' && !$plan['installed'])) {
            throw new RuntimeException('O estado da memória ou do daemon mudou. Confira a prévia e confirme novamente.');
        }
        $job = ['id' => bin2hex(random_bytes(16)), 'action' => 'memory_' . $action, 'revision' => $revision,
            'created' => time(), 'status' => 'queued', 'message' => 'Preparando a operação da memória…'];
        daemonWriteJob($root, $job);
        return $job;
    });
    daemonLaunchJob($root, $job);
    return ['job' => array_intersect_key($job, array_flip(['action', 'status', 'message']))];
}
