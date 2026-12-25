<?php

declare(strict_types=1);

const MEMORY_JOB_TIMEOUTS = ['memory_migrate' => 600, 'memory_prepare' => 2700, 'memory_rebuild' => 1200];
const WEBUI_DAEMON_RESTART_PROCESS_TIMEOUT = WEBUI_UPDATE_DAEMON_WAIT_SECONDS + 60;

function daemonRestartDuration(int|float $startedAt): string
{
    $seconds = (int) ((hrtime(true) - $startedAt) / 1_000_000_000);
    if ($seconds === 0) {
        return 'menos de 1 s';
    }
    return $seconds < 60 ? $seconds . ' s' : sprintf('%d min %d s', intdiv($seconds, 60), $seconds % 60);
}

function daemonControlCall(string $root, array $arguments, int $timeout = 12): array
{
    $script = resolveOnmyojiPath($root, 'webui/daemon_status.py');
    if ($script === null || !updateSamePath($script, realpath($root) . DIRECTORY_SEPARATOR . 'webui' . DIRECTORY_SEPARATOR . 'daemon_status.py')) {
        throw new RuntimeException('O controle do daemon está indisponível. Confira a instalação.');
    }
    $result = updateProcess($root, [updateWindowsPython($root), '-B', '-I', '-X', 'utf8', $script, ...$arguments], $timeout);
    $data = $result['code'] === 0 ? json_decode($result['stdout'], true, 12) : null;
    if (!is_array($data)) {
        throw new RuntimeException('Não foi possível consultar o controle do daemon. Confira o runtime Python e a instalação.');
    }
    return $data;
}

function daemonReadJob(string $root): ?array
{
    $path = updateDirectory($root) . DIRECTORY_SEPARATOR . 'daemon-job.json';
    $raw = !is_link($path) && is_file($path) ? @file_get_contents($path, false, null, 0, 4097) : false;
    $job = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 8) : null;
    if (!is_array($job) || !is_string($job['id'] ?? null) || !preg_match('/\A[a-f0-9]{32}\z/', $job['id'])
        || !in_array($job['status'] ?? null, ['queued', 'running', 'success', 'error'], true)
        || !in_array($job['action'] ?? null, ['start', 'stop', 'restart', ...array_keys(MEMORY_JOB_TIMEOUTS)], true)
        || (isset(MEMORY_JOB_TIMEOUTS[$job['action']]) && (!is_string($job['revision'] ?? null)
            || !preg_match('/\A[a-f0-9]{64}\z/', $job['revision'])))
        || !is_int($job['created'] ?? null) || !is_string($job['message'] ?? null)) {
        return null;
    }
    $timeout = $job['status'] === 'running' && isset(MEMORY_JOB_TIMEOUTS[$job['action']])
        ? MEMORY_JOB_TIMEOUTS[$job['action']] + 60
        : ($job['action'] === 'restart' ? WEBUI_DAEMON_RESTART_PROCESS_TIMEOUT + 60 : 240);
    if (in_array($job['status'], ['queued', 'running'], true) && time() - $job['created'] > $timeout) {
        $job['status'] = 'error';
        $job['message'] = 'O controle excedeu o tempo esperado. Consulte o estado atual antes de tentar novamente.';
    }
    return $job;
}

function daemonWriteJob(string $root, array $job): void
{
    $directory = updateDirectory($root);
    $path = $directory . DIRECTORY_SEPARATOR . 'daemon-job.json';
    $temporary = $directory . DIRECTORY_SEPARATOR . 'daemon-' . bin2hex(random_bytes(8));
    if (is_link($path) || @file_put_contents($temporary, json_encode($job, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR), LOCK_EX) === false
        || !@rename($temporary, $path)) {
        @unlink($temporary);
        throw new RuntimeException('Não foi possível registrar a operação do daemon.');
    }
}

function daemonStartControl(string $root, string $action): array
{
    if (!in_array($action, ['start', 'stop', 'restart'], true)) {
        throw new RuntimeException('Ação do daemon inválida.');
    }
    $job = updateWithLock($root, static function () use ($root, $action): array {
        if (updateJobInProgress($root)) {
            throw new RuntimeException('Já existe uma operação do daemon ou atualização em andamento. Aguarde sua conclusão.');
        }
        if (updateWindowsReadRecovery($root) !== null) {
            throw new RuntimeException('Conclua a recuperação em Atualização do sistema antes de controlar o daemon.');
        }
        $state = daemonControlCall($root, ['--control-status']);
        if (!($state['installed'] ?? false) || ($action === 'start' && ($state['active'] ?? true))
            || ($action !== 'start' && !($state['active'] ?? false))) {
            throw new RuntimeException('O estado do daemon mudou ou ele não está instalado. Atualize o estado antes de continuar.');
        }
        $job = ['id' => bin2hex(random_bytes(16)), 'action' => $action, 'created' => time(),
            'status' => 'queued', 'message' => 'Preparando o controle do daemon…'];
        daemonWriteJob($root, $job);
        return $job;
    });
    return daemonLaunchJob($root, $job);
}

function daemonLaunchJob(string $root, array $job): array
{
    try {
        $python = updateWindowsPython($root);
        $php = realpath(PHP_BINARY);
        if (!in_array(PHP_SAPI, ['cli', 'cli-server'], true) || $php === false) {
            throw new RuntimeException('O PHP do painel não permite iniciar o controle independente.');
        }
        $launcher = resolveOnmyojiPath($root, 'webui/daemon_launch.py');
        if ($launcher === null || !updateSamePath($launcher, realpath($root) . DIRECTORY_SEPARATOR . 'webui'
                . DIRECTORY_SEPARATOR . 'daemon_launch.py')) {
            throw new RuntimeException('O lançador independente não está disponível na instalação.');
        }
        $result = updateProcess($root, [$python, '-B', '-I', '-X', 'utf8', $launcher, $php, $job['id']], 10);
        if ($result['code'] !== 0) {
            throw new RuntimeException('Não foi possível iniciar o controle independente. Confira a instalação do painel e tente novamente.');
        }
    } catch (RuntimeException $error) {
        $current = daemonReadJob($root);
        if (($current['id'] ?? null) === $job['id'] && $current['status'] === 'queued') {
            $job['status'] = 'error';
            $job['message'] = $error->getMessage();
            daemonWriteJob($root, $job);
        }
        throw $error;
    }
    return $job;
}

function handleDaemonApi(string $root, string $method, bool $secure): never
{
    if (!in_array($method, ['GET', 'POST'], true)) {
        header('Allow: GET, POST');
        portalJson(['ok' => false, 'message' => 'Método inválido.'], 405);
    }
    if ($method === 'POST') {
        $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $csrf = $_SESSION['csrf'] ?? '';
        if ($csrf === '' || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')
            || ($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin) {
            portalJson(['ok' => false, 'message' => 'Sessão inválida. Recarregue a página.'], 403);
        }
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            portalJson(['ok' => false, 'message' => 'Envie a operação em JSON.'], 415);
        }
        $raw = file_get_contents('php://input', false, null, 0, 1025);
        $input = is_string($raw) && strlen($raw) <= 1024 ? json_decode($raw, true, 4) : null;
        if (!is_array($input) || ($input['confirm'] ?? null) !== true
            || !in_array($input['action'] ?? null, ['start', 'stop', 'restart'], true)) {
            portalJson(['ok' => false, 'message' => 'Confirme uma ação válida para o daemon.'], 400);
        }
    }
    session_write_close();
    try {
        if ($method === 'POST') {
            portalJson(['ok' => true, 'job' => daemonStartControl($root, $input['action'])], 202);
        }
        $job = daemonReadJob($root);
        unset($job['revision']);
        portalJson(['ok' => true, 'state' => daemonControlCall($root, ['--control-status']),
            'job' => $job, 'update_busy' => updateJobInProgress($root),
            'recovery_pending' => updateWindowsReadRecovery($root) !== null]);
    } catch (RuntimeException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], $method === 'POST' ? 409 : 503);
    }
}
