<?php

declare(strict_types=1);

/** Seleciona o Python configurado na instância ou o Python-base disponível para diagnóstico. */
function cloudflarePython(string $root, array $instance): string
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
    throw new RuntimeException('Python da instância indisponível. Verifique Python e bibliotecas no setup.');
}

/** O módulo Python é o único executor das operações da página Cloudflare. */
function cloudflareCall(string $root, array $instance, string $action, array $input = []): array
{
    $source = resolveOnmyojiPath($root, 'onmyoji-daemon/src');
    $directory = resolveOnmyojiPath($root, 'tmp/web-ui');
    $unavailable = 'Não foi possível executar a operação Cloudflare. Verifique o runtime Python da instância.';
    if ($source === null || $directory === null || !function_exists('proc_open')) {
        throw new RuntimeException($unavailable);
    }
    $python = cloudflarePython($root, $instance);
    $payload = json_encode((object) $input, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    if ($payload === false || strlen($payload) > 8192) {
        throw new RuntimeException('Dados Cloudflare inválidos.');
    }

    // O caminho de importação vem do checkout, e os valores do formulário seguem apenas por stdin.
    $loader = 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module("onmyoji_daemon.cloudflare_tunnel.web", run_name="__main__")';
    $arguments = [$python, '-B', '-I', '-X', 'utf8', '-c', $loader, $source, '--home', $root, $action];
    $timeout = match ($action) {
        'status', 'operation_status' => 12,
        'diagnose', 'inspect_binary', 'configure' => 50,
        default => 65,
    };
    $file = $directory . DIRECTORY_SEPARATOR . 'cloudflare-' . bin2hex(random_bytes(16));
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
        unset($environment['ONMYOJI_WEBUI_PASSWORD'], $environment['ONMYOJI_SETUP_PASSWORD'], $environment['ONMYOJI_SETUP_HEALTH_TOKEN']);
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
            if (hrtime(true) >= $deadline || filesize($file) > 262144) {
                throw new RuntimeException('A operação Cloudflare excedeu o limite. Consulte o diagnóstico antes de repetir.');
            }
            usleep(25000);
        }
        rewind($output);
        $raw = stream_get_contents($output, 262145);
        $response = is_string($raw) && strlen($raw) <= 262144 ? json_decode($raw, true, 16) : null;
        if (($response['ok'] ?? null) === false) {
            $error = $response['error']['message'] ?? null;
            if (is_string($error) && $error !== '' && strlen($error) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $error)) {
                throw new RuntimeException($error);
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

function submitCloudflare(string $root, string $action, array $form, ?array &$results): string
{
    $fields = match ($action) {
        'configure' => ['revision', 'account_id', 'zone_id', 'hostname', 'credential_profile', 'credential_entry_path'],
        'inspect_binary', 'use_binary' => ['path'],
        'adopt_publication', 'provision', 'rollback_publication' => ['preview_id'],
        'operation_status' => ['operation_id'],
        'diagnose', 'inspect_publication', 'install_binary', 'rollback_binary' => [],
        default => throw new RuntimeException('Operação Cloudflare inválida.'),
    };
    $input = [];
    foreach ($fields as $name) {
        $value = $form[$name] ?? '';
        if (!is_string($value) || strlen($value) > 4096 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
            throw new RuntimeException('Dados Cloudflare inválidos.');
        }
        $input[$name] = trim($value);
    }
    if (!in_array($action, ['inspect_binary', 'diagnose', 'operation_status'], true)) {
        if (($form['confirm'] ?? null) !== '1') {
            throw new RuntimeException('Confirme a operação Cloudflare antes de continuar.');
        }
        $input['confirm'] = true;
    }

    $results ??= [];
    $resultKey = $action;
    if ($action === 'operation_status') {
        $resultKey = null;
        foreach ($results as $name => $result) {
            if (($result['operation_id'] ?? null) === $input['operation_id']) {
                $resultKey = $name;
                break;
            }
        }
        if ($resultKey === null) {
            throw new RuntimeException('Operação Cloudflare indisponível nesta sessão.');
        }
    }
    $response = cloudflareCall($root, readInstance($root), $action, $input);
    $results[$resultKey] = $response;
    if ($action === 'operation_status') {
        return 'Estado da operação atualizado.';
    }
    if (in_array($action, ['configure', 'provision', 'adopt_publication', 'rollback_publication'], true)) {
        unset($results['inspect_publication'], $results['diagnose']);
    }
    $results[$action] = $response;
    if (isset($response['operation_id'])) {
        return 'Operação Cloudflare registrada. Acompanhe o estado na página.';
    }
    return match ($action) {
        'configure' => 'Configuração Cloudflare salva.',
        'inspect_binary' => 'Verificação do executável concluída.',
        'diagnose' => 'Diagnóstico Cloudflare concluído.',
        'inspect_publication' => 'Consulta da publicação concluída.',
        default => 'Operação Cloudflare concluída.',
    };
}
