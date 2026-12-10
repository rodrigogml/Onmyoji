<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação privada do Gateway com retorno autenticado em memória, inclusive no Windows. */
function keepassGatewayCall(string $root, array $instance, string $action, array $input, int $timeout): array
{
    $unavailable = 'Não foi possível consultar o cofre pelo Gateway.';
    return webPrivateGatewayOperation($root, $instance, 'onmyoji_daemon.gateway.keepass', $action, $input, $timeout,
        8192, $action === 'catalog' ? 8_388_608 : 1_048_576, $unavailable);
}

/** Recebe respostas privadas pelo loopback autenticado e envia dados somente pelo stdin do filho. */
function webPrivateGatewayOperation(
    string $root, array $instance, string $module, string $action, #[SensitiveParameter] array $input,
    int $timeout, int $inputLimit, int $outputLimit, string $unavailable
): array {
    $source = resolveOnmyojiPath($root, 'onmyoji-daemon/src');
    if ($source === null || !function_exists('proc_open')) {
        throw new RuntimeException($unavailable);
    }
    $python = webOperationPython($root, $instance);
    $token = bin2hex(random_bytes(32));
    $payload = json_encode(['token' => $token, 'request' => $input], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
    if (strlen($payload) > $inputLimit) {
        throw new RuntimeException($unavailable);
    }

    $listener = @stream_socket_server('tcp://127.0.0.1:0');
    if ($listener === false) {
        throw new RuntimeException($unavailable);
    }
    $process = null;
    $reply = null;
    try {
        $address = stream_socket_get_name($listener, false);
        if (!is_string($address) || !preg_match('/\A127\.0\.0\.1:([0-9]{1,5})\z/', $address, $parts)) {
            throw new RuntimeException($unavailable);
        }
        $loader = 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module(sys.argv.pop(1), run_name="__main__")';
        // O modo global pode ter dependências instaladas para a conta do painel. Ignore PYTHON* e o diretório corrente.
        $command = [$python, '-B', '-E', '-P', '-X', 'utf8', '-c', $loader, $source, $module, '--home', $root, '--port', $parts[1], $action];
        $discard = PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null';
        $environment = getenv(null, true);
        unset($environment['ONMYOJI_WEBUI_PROXY_TOKEN'], $environment['ONMYOJI_WEBUI_READY_TOKEN'],
            $environment['ONMYOJI_SETUP_PASSWORD'], $environment['ONMYOJI_SETUP_HEALTH_TOKEN']);
        $process = @proc_open($command, [['pipe', 'r'], ['file', $discard, 'wb'], ['file', $discard, 'wb']],
            $pipes, $root, $environment, ['bypass_shell' => true]);
        if (!is_resource($process)) {
            throw new RuntimeException($unavailable);
        }
        try {
            $offset = 0;
            while ($offset < strlen($payload)) {
                $written = @fwrite($pipes[0], substr($payload, $offset, 8192));
                if ($written === false || $written === 0) {
                    throw new RuntimeException($unavailable);
                }
                $offset += $written;
            }
        } finally {
            fclose($pipes[0]);
        }

        $deadline = hrtime(true) + $timeout * 1_000_000_000;
        while (($remaining = $deadline - hrtime(true)) > 0) {
            $candidate = @stream_socket_accept($listener, min(0.2, $remaining / 1_000_000_000));
            if ($candidate === false) {
                if (!proc_get_status($process)['running']) {
                    break;
                }
                continue;
            }
            stream_set_timeout($candidate, 0, 200_000);
            $proof = fgets($candidate, 66);
            if (is_string($proof) && hash_equals($token . "\n", $proof)) {
                $reply = $candidate;
                break;
            }
            fclose($candidate);
        }
        if (!is_resource($reply) || ($remaining = $deadline - hrtime(true)) <= 0) {
            throw new RuntimeException($unavailable);
        }
        stream_set_timeout($reply, intdiv($remaining, 1_000_000_000), intdiv($remaining % 1_000_000_000, 1000));
        $raw = stream_get_contents($reply, $outputLimit + 1);
        $decoded = is_string($raw) && strlen($raw) <= $outputLimit && !stream_get_meta_data($reply)['timed_out']
            ? json_decode($raw, true, 24) : null;
        if (($decoded['ok'] ?? null) === false && is_string($decoded['code'] ?? null)
            && preg_match('/\A[a-z_]{1,48}\z/', $decoded['code'])) {
            throw new KeePassWebException($decoded['code'], $unavailable);
        }
        if (($decoded['ok'] ?? null) !== true || !is_array($decoded['data'] ?? null)) {
            throw new RuntimeException($unavailable);
        }
        return $decoded['data'];
    } finally {
        if (is_resource($reply)) {
            fclose($reply);
        }
        fclose($listener);
        if (is_resource($process)) {
            if (proc_get_status($process)['running']) {
                @proc_terminate($process, 9);
            }
            proc_close($process);
        }
    }
}
