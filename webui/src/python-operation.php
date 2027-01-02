<?php

declare(strict_types=1);

final class WebPythonOperationException extends RuntimeException
{
    public function __construct(public readonly string $reason, string $message, public readonly array $details)
    {
        parent::__construct($message);
    }
}

/** Seleciona o Python configurado na instância ou o Python-base disponível para diagnóstico. */
function webOperationPython(string $root, array $instance): string
{
    $windows = PHP_OS_FAMILY === 'Windows';
    $absolutePath = static fn (string $path): bool => $windows
        ? preg_match('~\A[A-Za-z]:[/\\\\]~', $path) === 1
        : str_starts_with($path, '/');
    $global = $instance['pythonMode'] === 'global';
    $runtime = $global ? $instance['pythonExecutable'] : $root . ($windows ? '/venv/Scripts/python.exe' : '/venv/bin/python');
    $candidates = $global ? [$runtime] : [$runtime, $instance['pythonBase']];
    if (!$global) {
        foreach (explode(PATH_SEPARATOR, (string) getenv('PATH', true)) as $directory) {
            if (!$absolutePath($directory)) {
                continue;
            }
            foreach ($windows ? ['python.exe'] : ['python3', 'python'] as $name) {
                $candidates[] = $directory . DIRECTORY_SEPARATOR . $name;
            }
        }
    }
    foreach ($candidates as $candidate) {
        if (str_starts_with($candidate, '~/') || ($windows && str_starts_with($candidate, '~\\'))) {
            $home = getenv($windows ? 'USERPROFILE' : 'HOME', true);
            $candidate = is_string($home) ? $home . substr($candidate, 1) : '';
        }
        if ($absolutePath($candidate) && is_file($candidate) && ($windows || is_executable($candidate))) {
            return $candidate;
        }
    }
    throw new RuntimeException('Python da instância indisponível. Confira Configurações → Geral → Python e bibliotecas no painel Web.');
}

/**
 * Executa um módulo da instância com uma entrada JSON privada e uma resposta limitada.
 */
function webPythonOperation(
    string $root, array $instance, string $module, string $label, string $action,
    int $timeout, #[SensitiveParameter] array $input, array $sensitiveFields = [], int $maxInputBytes = 8192,
    int $maxOutputBytes = 262144, ?string $controller = null, bool $script = false
): array
{
    $source = resolveOnmyojiPath($root, $script ? $module : 'onmyoji-daemon/src');
    $directory = resolveOnmyojiPath($root, 'tmp/web-ui');
    $unavailable = "Não foi possível executar a operação {$label}. Verifique o runtime Python da instância.";
    if ($source === null || $directory === null || !function_exists('proc_open')) {
        throw new RuntimeException($unavailable);
    }
    $python = $controller ?? webOperationPython($root, $instance);
    $payload = json_encode((object) $input, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    if ($payload === false || strlen($payload) > $maxInputBytes) {
        throw new RuntimeException("Dados {$label} inválidos.");
    }

    // O caminho de importação vem do checkout, e os valores do formulário seguem apenas por stdin.
    $loader = 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module(sys.argv.pop(1), run_name="__main__")';
    $arguments = $script
        ? [$python, '-B', '-X', 'utf8', $source, '--php', PHP_BINARY]
        : [$python, '-B', '-I', '-X', 'utf8', '-c', $loader, $source, $module, '--home', $root, $action];
    $file = $directory . DIRECTORY_SEPARATOR . 'python-operation-' . bin2hex(random_bytes(16));
    $output = @fopen($file, 'x+b');
    if ($output === false) {
        throw new RuntimeException($unavailable);
    }
    if (PHP_OS_FAMILY !== 'Windows') {
        @chmod($file, 0600);
    }

    $process = null;
    try {
        $discard = PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null';
        $environment = getenv(null, true);
        unset($environment['ONMYOJI_WEBUI_PROXY_TOKEN'], $environment['ONMYOJI_WEBUI_READY_TOKEN'],
            $environment['ONMYOJI_SETUP_PASSWORD'], $environment['ONMYOJI_SETUP_HEALTH_TOKEN']);
        set_time_limit($timeout + 5);
        $process = @proc_open($arguments, [['pipe', 'r'], $output, ['file', $discard, 'wb']], $pipes,
            $root, $environment, ['bypass_shell' => true]);
        if (!is_resource($process)) {
            throw new RuntimeException($unavailable);
        }
        $written = @fwrite($pipes[0], $payload);
        fclose($pipes[0]);
        if ($written !== strlen($payload)) {
            throw new RuntimeException($unavailable);
        }
        $deadline = hrtime(true) + $timeout * 1_000_000_000;
        while (($processStatus = proc_get_status($process))['running']) {
            clearstatcache(true, $file);
            if (hrtime(true) >= $deadline || filesize($file) > $maxOutputBytes) {
                throw new RuntimeException("A operação {$label} excedeu o limite. Consulte o diagnóstico antes de repetir.");
            }
            usleep(25000);
        }
        rewind($output);
        $raw = stream_get_contents($output, $maxOutputBytes + 1);
        $response = is_string($raw) && strlen($raw) <= $maxOutputBytes ? json_decode($raw, true, 32) : null;
        // Scripts autônomos recebem a ação por stdin e devolvem o resultado sem o envelope dos módulos do daemon.
        if ($script && is_bool($response['ok'] ?? null)) {
            $response = $response['ok'] ? ['ok' => true, 'data' => $response]
                : ['ok' => false, 'error' => ['message' => $response['error'] ?? null]];
        }
        if (($response['ok'] ?? null) === false) {
            $error = $response['error']['message'] ?? null;
            if (is_string($error)) {
                foreach ($sensitiveFields as $field) {
                    $secret = $input[$field] ?? '';
                    if (is_string($secret) && $secret !== '') {
                        $error = str_replace($secret, '[redigido]', $error);
                    }
                }
            }
            if (is_string($error) && $error !== '' && strlen($error) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $error)) {
                $code = $response['error']['code'] ?? '';
                $reason = is_string($code) && preg_match('/\A[a-z0-9_]{1,80}\z/', $code) ? $code : 'operation_failed';
                $details = $response['error']['details'] ?? null;
                throw new WebPythonOperationException($reason, $error, is_array($details) ? $details : []);
            }
        }
        if (($response['ok'] ?? null) !== true || !is_array($response['data'] ?? null) || $processStatus['exitcode'] !== 0) {
            throw new RuntimeException($unavailable);
        }
        return $response['data'];
    } finally {
        if (is_resource($process)) {
            if (proc_get_status($process)['running']) {
                @proc_terminate($process, 9);
            }
            proc_close($process);
        }
        fclose($output);
        @unlink($file);
    }
}
