<?php

declare(strict_types=1);

const WEBUI_UPDATE_JOB_FILE = 'job.json';
const WEBUI_UPDATE_DAEMON_WAIT_SECONDS = 300;
const WEBUI_UPDATE_JOB_STEPS = [
    'queued' => 'Preparando atualização…',
    'validate' => 'Validando atualização…',
    'fetch' => 'Consultando upstream…',
    'plan' => 'Simulando merge…',
    'merge' => 'Integrando upstream…',
    'stop' => 'Parando daemon…',
    'migrate' => 'Migrando estado…',
    'restore' => 'Restaurando alterações…',
    'start' => 'Iniciando daemon…',
    'restart' => 'Reiniciando daemon…',
    'verify' => 'Verificando atualização…',
];

function updateJobPath(string $root): string
{
    return updateDirectory($root) . DIRECTORY_SEPARATOR . WEBUI_UPDATE_JOB_FILE;
}

function updateReadJob(string $root): ?array
{
    $path = updateJobPath($root);
    $raw = !is_link($path) && is_file($path) ? @file_get_contents($path, false, null, 0, 8192) : false;
    $job = is_string($raw) ? json_decode($raw, true) : null;
    if (!is_array($job) || !in_array($job['status'] ?? null, ['queued', 'running', 'success', 'error'], true)
        || !is_string($job['id'] ?? null) || preg_match('/\A[a-f0-9]{32}\z/', $job['id']) !== 1
        || !is_int($job['created'] ?? null) || !is_string($job['message'] ?? null)) {
        return null;
    }
    if (in_array($job['status'], ['queued', 'running'], true) && time() - ($job['created'] ?? 0) > 900) {
        $job['status'] = 'error';
        $job['message'] = 'A atualização excedeu o tempo esperado. Confira o estado do serviço e a recuperação.';
        $job['finished'] = time();
    }
    return $job;
}

function updateWriteJob(string $root, array $job): void
{
    $path = updateJobPath($root);
    $temp = updateDirectory($root) . DIRECTORY_SEPARATOR . 'job-' . bin2hex(random_bytes(8));
    $data = json_encode($job, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);
    if (is_link($path) || @file_put_contents($temp, $data, LOCK_EX) === false || !@rename($temp, $path)) {
        @unlink($temp);
        throw new RuntimeException('Não foi possível registrar o andamento da atualização.');
    }
}

/** A reserva cobre também o intervalo entre a resposta do PHP e a partida do instalador. */
function pythonPreparationBusy(string $root): bool
{
    $path = resolveOnmyojiPath($root, 'state/mcp/document-installation.json');
    if ($path === null || !is_file($path)) {
        return false;
    }
    $raw = @file_get_contents($path, false, null, 0, 4097);
    $job = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 4) : null;
    if (($job['status'] ?? null) === 'queued' && is_numeric($job['created'] ?? null)) {
        $age = microtime(true) - (float) $job['created'];
        return $age >= 0 && $age < 60;
    }
    if (($job['status'] ?? null) !== 'running') {
        return false;
    }
    // Um processo encerrado abruptamente deixa o estado gravado, mas libera a trava.
    $file = resolveOnmyojiPath($root, 'state/mcp/document-installation.lock');
    $lock = $file !== null ? @fopen($file, 'rb') : false;
    if (!$lock) {
        return false;
    }
    try {
        return !flock($lock, LOCK_SH | LOCK_NB);
    } finally {
        fclose($lock);
    }
}

function updateJobInProgress(string $root): bool
{
    return in_array(updateReadJob($root)['status'] ?? null, ['queued', 'running'], true)
        || pythonPreparationBusy($root)
        || (function_exists('daemonReadJob') && in_array(daemonReadJob($root)['status'] ?? null, ['queued', 'running'], true));
}

function withPythonMaintenanceLock(string $root, callable $operation): array
{
    return updateWithLock($root, static function () use ($root, $operation): array {
        if (updateJobInProgress($root) || updateWindowsReadRecovery($root) !== null) {
            throw new RuntimeException('Aguarde a manutenção em andamento ou conclua a recuperação do sistema antes de alterar o Python.');
        }
        return $operation();
    });
}

/** Mantém a fase do daemon mesmo quando o worker volta a restaurar alterações ou verificar o resultado. */
function updateJobPhase(array $job): string
{
    return ($job['phase'] ?? null) === 'daemon'
        || in_array($job['operation'] ?? null, ['daemon', 'restart'], true)
        || in_array($job['step'] ?? null, ['stop', 'migrate', 'start'], true)
        ? 'daemon' : 'pull';
}

function updateStartDaemonJob(string $root, string $revision, bool $local): string
{
    return updateEnqueueJob($root, 'daemon', $revision, $local, '');
}

function updateEnqueueJob(string $root, string $operation, string $revision, bool $local, string $message): string
{
    if (preg_match('/\A[a-f0-9]{64}\z/', $revision) !== 1) {
        throw new RuntimeException('A revisão exibida é inválida. Recarregue a página antes de continuar.');
    }
    $python = updateWindowsPython($root);
    $binary = in_array(PHP_SAPI, ['cli', 'cli-server'], true) ? realpath(PHP_BINARY) : false;
    $php = $binary !== false && is_file($binary) && is_executable($binary) ? $binary : updateExecutable('php', $root);
    if ($php === null) {
        throw new RuntimeException('PHP executável não encontrado para iniciar a atualização.');
    }
    $launcher = $root . '/webui/update_launch.py';
    $id = updateWithLock($root, static function () use ($root, $operation, $revision, $local, $message): string {
        if (updateJobInProgress($root)) {
            throw new RuntimeException('Já existe uma atualização em andamento.');
        }
        if ($operation === 'daemon') {
            $state = updateWindowsReadRecovery($root);
            if ($state === null || !hash_equals(updateWindowsRecoveryRevision($state), $revision)
                || updateWindowsRecoveryPhase($root, $state)[0] === 'manual') {
                throw new RuntimeException('A recuperação exibida mudou. Recarregue a página antes de continuar.');
            }
        }
        if ($operation === 'restart') {
            updateRequireDaemonRestart($root, $revision);
        }
        $id = bin2hex(random_bytes(16));
        updateWriteJob($root, ['id' => $id, 'status' => 'queued', 'created' => time(), 'operation' => $operation,
            'step' => 'queued', 'message' => WEBUI_UPDATE_JOB_STEPS['queued'],
            'revision' => $revision, 'local' => $local, 'commitMessage' => $message]);
        return $id;
    });
    try {
        $result = updateProcess($root, [$python, '-B', '-I', '-X', 'utf8', $launcher, $php, $id], 10);
        if ($result['code'] !== 0) {
            throw new RuntimeException('Não foi possível iniciar o processo independente de atualização.');
        }
    } catch (RuntimeException $failure) {
        $job = updateReadJob($root);
        if (($job['id'] ?? null) === $id && $job['status'] === 'queued') {
            $job['status'] = 'error';
            $job['message'] = $failure->getMessage();
            unset($job['revision'], $job['local'], $job['commitMessage']);
            updateWriteJob($root, $job);
        }
        throw $failure;
    }
    return match ($operation) {
        'restart' => 'Reinício do daemon solicitado.',
        'daemon' => 'Etapa do daemon iniciada. O andamento continuará se a interface for reiniciada.',
        default => 'Atualização iniciada. A integração do upstream está em andamento.',
    };
}
