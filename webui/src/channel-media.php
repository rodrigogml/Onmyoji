<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function channelMediaCall(string $root, array $instance, string $page, string $action, array $input = []): array
{
    return webPythonOperation($root, $instance, 'onmyoji_daemon.execution_gateway.media_web',
        'de configuração do canal', $action, $page === 'eccovox' ? 30 : 15, ['page' => $page] + $input);
}

function channelMediaTelegramRpc(string $root, string $method, array $params = []): array
{
    $endpoint = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
    if ($endpoint === null) {
        throw new RuntimeException('O daemon está indisponível.');
    }
    $reply = webDaemonRpc($endpoint, $method, $params, 5);
    if (!$reply['ok'] || !is_array($reply['result'] ?? null)) {
        throw new RuntimeException('O daemon não confirmou a operação do Telegram. Verifique o serviço e tente novamente.');
    }
    return $reply['result'];
}
