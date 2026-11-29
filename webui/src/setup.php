<?php

declare(strict_types=1);

final class InitialSetupError extends RuntimeException
{
    public function __construct(public readonly string $errorCode, string $message)
    {
        parent::__construct($message);
    }
}

function initialSetupDirectory(string $root): string
{
    $stop = getenv('ONMYOJI_SETUP_STOP_FILE', true);
    $temporary = realpath($root . '/tmp');
    $base = realpath($root . '/tmp/web-ui');
    $directory = $stop === false ? false : realpath(dirname($stop));
    if ($temporary === false || dirname($temporary) !== realpath($root)
        || $base === false || dirname($base) !== $temporary
        || $directory === false || basename($stop) !== 'stop'
        || dirname($directory) !== $base || !str_starts_with(basename($directory), 'setup-')
        || !is_writable($directory)) {
        throw new RuntimeException('A sessão local do assistente está indisponível. Reinicie pelo bootstrap.');
    }
    return $directory;
}

function initialSetupCall(string $root, string $directory, string $action, array $input = []): array
{
    $timeout = match ($action) {
        'inspect' => 25,
        'catalog' => 115,
        'complete' => 285,
        'install_start', 'login_start', 'job_cancel' => 25,
        'job_status' => 10,
    };
    $python = getenv('ONMYOJI_SETUP_PYTHON', true);
    $script = $root . '/setupInitial.py';
    $python = $python === false ? false : realpath($python);
    $unavailable = 'O assistente não conseguiu consultar a configuração da instância. Tente novamente ou continue pelo console.';
    if ($python === false || !is_file($python) || !is_file($script) || !function_exists('proc_open')) {
        throw new InitialSetupError('setup_unavailable', $unavailable);
    }
    $file = $directory . '/result-' . bin2hex(random_bytes(16));
    $output = @fopen($file, 'xb');
    if ($output === false) {
        throw new InitialSetupError('setup_unavailable', $unavailable);
    }
    fclose($output);
    $process = null;
    try {
        $discard = PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null';
        $payload = json_encode((object) $input, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);
        $environment = getenv(null, true);
        unset(
            $environment['ONMYOJI_SETUP_PASSWORD'],
            $environment['ONMYOJI_SETUP_HEALTH_TOKEN']
        );
        set_time_limit($timeout + 5);
        $process = @proc_open([$python, '-B', $script, $action], [
            ['pipe', 'r'],
            ['file', $file, 'wb'],
            ['file', $discard, 'wb'],
        ], $pipes, $root, $environment, ['bypass_shell' => true]);
        if (!is_resource($process)) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        $written = @fwrite($pipes[0], $payload);
        fclose($pipes[0]);
        if ($written !== strlen($payload)) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        $deadline = hrtime(true) + $timeout * 1_000_000_000;
        while (($processStatus = proc_get_status($process))['running']) {
            clearstatcache(true, $file);
            if (hrtime(true) >= $deadline || filesize($file) > 1_048_576) {
                throw new InitialSetupError('setup_timeout', 'A operação não foi confirmada. Atualize o estado da instância antes de tentar novamente.');
            }
            usleep(50_000);
        }
        $raw = @file_get_contents($file, false, null, 0, 1_048_577);
        if ($raw === false || strlen($raw) > 1_048_576) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        $result = json_decode($raw, true, 32, JSON_THROW_ON_ERROR);
        if (!is_array($result) || !is_bool($result['ok'] ?? null)) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        if (!$result['ok']) {
            $code = $result['error']['code'] ?? '';
            $message = $result['error']['message'] ?? '';
            if (!is_string($code) || !preg_match('/\A[a-z][a-z0-9_]{0,59}\z/D', $code)
                || !is_string($message) || strlen($message) > 1_000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
                throw new InitialSetupError('setup_unavailable', $unavailable);
            }
            throw new InitialSetupError($code, $message);
        }
        if ($processStatus['exitcode'] !== 0) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        $status = $result['status'] ?? '';
        $valid = match ($action) {
            'inspect' => in_array($status, ['pending', 'installed', 'terminal_required'], true)
                && ($status !== 'pending' || (is_string($result['revision'] ?? null)
                    && is_array($result['python'] ?? null) && is_array($result['codex'] ?? null)
                    && is_array($result['sandbox']['options'] ?? null) && is_array($result['approval']['options'] ?? null))),
            'catalog' => is_array($result['models'] ?? null) && $result['models'] !== [],
            'complete' => $status === 'installed',
            'install_start', 'login_start', 'job_status', 'job_cancel' => array_key_exists('job', $result)
                && ($result['job'] === null || is_array($result['job'])),
        };
        if (!$valid) {
            throw new InitialSetupError('setup_unavailable', $unavailable);
        }
        return $result;
    } catch (JsonException) {
        throw new InitialSetupError('setup_unavailable', $unavailable);
    } finally {
        if (is_resource($process)) {
            if (proc_get_status($process)['running']) {
                proc_terminate($process, 9);
            }
            proc_close($process);
        }
        @unlink($file);
    }
}

function initialSetupJob(string $root, string $directory, string $action, array $input = []): ?array
{
    $job = initialSetupCall($root, $directory, $action, $input)['job'];
    if ($job === null) {
        return null;
    }
    $kind = $job['kind'] ?? '';
    $status = $job['status'] ?? '';
    $message = $job['message'] ?? '';
    $invalid = new InitialSetupError('invalid_job', 'O estado da operação não pôde ser confirmado. Verifique novamente.');
    if (!in_array($kind, ['install', 'login'], true)
        || !in_array($status, ['running', 'awaiting_authorization', 'succeeded', 'failed', 'cancelled', 'expired'], true)
        || !is_string($message) || strlen($message) > 1_000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw $invalid;
    }
    $result = ['kind' => $kind, 'status' => $status, 'message' => $message];
    if ($status === 'awaiting_authorization') {
        $url = $job['url'] ?? '';
        $parts = is_string($url) && strlen($url) <= 2_048 ? parse_url($url) : false;
        $code = $job['code'] ?? '';
        if ($kind !== 'login' || $parts === false || ($parts['scheme'] ?? '') !== 'https'
            || ($parts['host'] ?? '') !== 'auth.openai.com' || ($parts['port'] ?? 443) !== 443
            || isset($parts['user']) || isset($parts['pass']) || preg_match('/[\x00-\x20\x7f\\\\]/', $url)
            || !is_string($code) || !preg_match('/\A[A-Za-z0-9-]{4,32}\z/D', $code)) {
            throw $invalid;
        }
        $result['url'] = $url;
        $result['code'] = $code;
    }
    return $result;
}

function initialSetupJobActive(string $status): bool
{
    return in_array($status, ['running', 'awaiting_authorization'], true);
}

function initialSetupSyncJob(array &$wizard, ?array $job): void
{
    $status = $job['status'] ?? '';
    if ($status === 'succeeded' && ($wizard['job_status'] ?? '') !== 'succeeded') {
        unset($wizard['inspect'], $wizard['catalog']);
        if ($job['kind'] === 'install') {
            unset($wizard['choices']['codex_id'], $wizard['choices']['model'], $wizard['choices']['effort']);
        }
        $wizard['step'] = 'environment';
    }
    $wizard['job_status'] = $status;
}

function initialSetupOption(mixed $value, array $options): string
{
    if (!is_string($value) || !in_array($value, $options, true)) {
        throw new InitialSetupError('invalid_choice', 'Selecione uma das opções apresentadas.');
    }
    return $value;
}

function initialSetupRecord(array $items, string $id): ?array
{
    foreach ($items as $item) {
        if (is_array($item) && ($item['id'] ?? null) === $id) {
            return $item;
        }
    }
    return null;
}

function initialSetupPosted(string $name): string
{
    $value = $_POST[$name] ?? '';
    if (!is_string($value) || strlen($value) > 512) {
        throw new InitialSetupError('invalid_choice', 'Selecione uma das opções apresentadas.');
    }
    return $value;
}

function initialSetupRedirect(): never
{
    session_write_close();
    header('Location: /setup.php', true, 303);
    exit;
}

function initialSetupLabels(): array
{
    return [
        'isolated' => 'Ambiente isolado',
        'global' => 'Python global',
        'read-only' => 'Somente leitura',
        'workspace-write' => 'Escrita no workspace',
        'danger-full-access' => 'Acesso integral',
        'on-request' => 'Sob solicitação',
        'never' => 'Nunca solicitar',
    ];
}
