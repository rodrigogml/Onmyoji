<?php

declare(strict_types=1);

if (PHP_SAPI !== 'cli') { exit(2); }
$root = dirname(__DIR__);
require __DIR__ . '/src/update.php';
require_once __DIR__ . '/src/daemon-control.php';
$id = $argv[1] ?? '';
$job = daemonReadJob($root);
if (!is_string($id) || !preg_match('/\A[a-f0-9]{32}\z/', $id) || ($job['id'] ?? null) !== $id || $job['status'] !== 'queued') {
    exit(2);
}
try {
    updateWithLock($root, static function () use ($root, $id, &$job): void {
        $job = daemonReadJob($root);
        if (($job['id'] ?? null) !== $id || $job['status'] !== 'queued') {
            throw new RuntimeException('A operação pendente mudou. Atualize o estado.');
        }
        $job['status'] = 'running';
        $job['message'] = match ($job['action']) {
            'start' => 'Iniciando e verificando o daemon…',
            'stop' => 'Parando e verificando o daemon…',
            'restart' => 'Reiniciando e verificando a nova execução…',
            'memory_migrate', 'memory_prepare', 'memory_rebuild' => 'Conferindo a prévia da memória…',
        };
        daemonWriteJob($root, $job);
        if (isset(MEMORY_JOB_TIMEOUTS[$job['action']])) {
            require_once __DIR__ . '/src/memory-maintenance.php';
            $result = memoryMaintenanceCall($root, $job);
        } else {
            $restarting = $job['action'] === 'restart';
            $startedAt = $restarting ? hrtime(true) : null;
            $result = daemonControlCall($root, ['--action', $job['action']], $restarting ? WEBUI_DAEMON_RESTART_PROCESS_TIMEOUT : 180);
            if ($startedAt !== null && ($result['ok'] ?? false) === true) {
                $result['message'] = 'Daemon reiniciado em ' . daemonRestartDuration($startedAt) . '.';
            }
        }
        $job['status'] = ($result['ok'] ?? false) === true ? 'success' : 'error';
        $job['message'] = $result['message'] ?? 'O controle não confirmou a operação. Consulte o estado atual.';
        $job['finished'] = time();
        daemonWriteJob($root, $job);
    });
} catch (Throwable $error) {
    $current = daemonReadJob($root);
    if (($job['id'] ?? null) === $id && ($current['id'] ?? null) === $id
        && in_array($current['status'], ['queued', 'running'], true)) {
        $job['status'] = 'error';
        $job['message'] = $error instanceof RuntimeException ? $error->getMessage() : 'O controle falhou. Consulte o estado atual e os logs locais.';
        $job['finished'] = time();
        daemonWriteJob($root, $job);
    }
}
