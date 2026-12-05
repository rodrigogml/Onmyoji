<?php

declare(strict_types=1);

/** Mostra a versão confirmada pelo daemon e o vínculo do seu PID ao gestor de serviços. */
function readDaemonRuntime(string $root): string
{
    try {
        $endpoint = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
        if ($endpoint === null || !is_file($endpoint)) {
            $configuration = resolveOnmyojiPath($root, 'configs/daemon/daemon.toml');
            return $configuration !== null && is_file($configuration) ? 'Sem resposta' : 'Não instalado';
        }

        $script = resolveOnmyojiPath($root, 'webui/daemon_status.py');
        $expected = realpath($root) . DIRECTORY_SEPARATOR . 'webui' . DIRECTORY_SEPARATOR . 'daemon_status.py';
        if ($script === null || !is_file($script) || !updateSamePath($script, $expected)) {
            return 'Indisponível';
        }
        $python = updateWindowsPython($root);
        $result = updateProcess($root, [$python, '-B', '-I', '-X', 'utf8', $script], 3);
        $runtime = $result['code'] === 0 ? json_decode($result['stdout'], true, 4) : null;
    } catch (RuntimeException) {
        return 'Indisponível';
    }

    if (($runtime['running'] ?? null) === false) {
        return 'Sem resposta';
    }
    if (($runtime['running'] ?? null) !== true) {
        return 'Indisponível';
    }

    $mode = match ($runtime['mode'] ?? null) {
        'service' => 'Serviço',
        'process' => 'Processo',
        default => 'Modo indisponível',
    };
    $version = $runtime['version'] ?? null;
    $version = is_string($version) && preg_match('/\A\d{4}\.\d{2}\.\d{2}\.\d+\z/', $version) === 1
        ? $version : 'versão indisponível';

    return "$mode · $version";
}

/** Consulta somente o estado dos serviços e descarta logs, credenciais e dados de processo. */
function readDaemon(string $root): array
{
    try {
        $path = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
        $configuration = resolveOnmyojiPath($root, 'configs/daemon/daemon.toml');
    } catch (RuntimeException) {
        return ['status' => 'Indisponível', 'services' => []];
    }

    if ($path === null || !is_file($path)) {
        $status = $configuration !== null && is_file($configuration) ? 'Sem resposta' : 'Não instalado';
        return ['status' => $status, 'services' => []];
    }

    $status = 'Sem resposta';
    $raw = @file_get_contents($path, false, null, 0, 4097);
    $endpoint = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 8) : null;
    $port = $endpoint['port'] ?? null;
    $token = $endpoint['token'] ?? null;
    if (($endpoint['host'] ?? null) !== '127.0.0.1' || !is_int($port) || $port < 1 || $port > 65535
        || !is_string($token) || !preg_match('/\A[A-Za-z0-9_-]{43}\z/', $token)) {
        return ['status' => $status, 'services' => []];
    }

    $socket = @stream_socket_client("tcp://127.0.0.1:$port", $errorCode, $errorMessage, 0.25);
    if ($socket === false) {
        return ['status' => $status, 'services' => []];
    }

    try {
        stream_set_timeout($socket, 0, 450000);
        $request = json_encode(['token' => $token, 'method' => 'list-services']) . "\n";
        if (@fwrite($socket, $request) !== strlen($request)) {
            return ['status' => $status, 'services' => []];
        }
        $raw = @fgets($socket, 65537);
    } finally {
        fclose($socket);
    }

    $response = is_string($raw) && str_ends_with($raw, "\n") ? json_decode($raw, true, 16) : null;
    $services = $response['result'] ?? null;
    if (($response['ok'] ?? null) !== true || !is_array($services) || !array_is_list($services)) {
        return ['status' => $status, 'services' => []];
    }

    $labels = [
        'telegram' => 'Gateway Telegram',
        'mini-apps' => 'Mini Apps',
        'callbacks' => 'Callbacks',
        'btg-payments-monitor' => 'Monitor de pagamentos BTG',
        'gateway' => 'Gateway HTTP',
        'cloudflare-tunnel' => 'Cloudflare Tunnel',
        'cloudflare-management' => 'Gestão Cloudflare',
        'task-scheduler' => 'Agendador',
    ];
    $states = [
        'starting' => 'Iniciando',
        'running' => 'Em execução',
        'stopping' => 'Parando',
        'stopped' => 'Parado',
        'failed' => 'Falha',
    ];
    $visible = [];
    foreach ($services as $service) {
        $name = $service['name'] ?? null;
        $state = $service['state'] ?? null;
        if (is_string($name) && isset($labels[$name]) && is_string($state) && isset($states[$state])) {
            $visible[] = ['label' => $labels[$name], 'value' => $states[$state]];
        }
    }
    return ['status' => 'Em execução', 'services' => $visible];
}
