<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function instructionApiError(string $message, string $code, int $status): never
{
    portalJson(['ok' => false, 'error' => compact('message', 'code')], $status);
}

/** Encaminha somente operações administrativas e reconhecidas do catálogo de instruções. */
function handleDeveloperInstructions(string $root, string $method, bool $secure, mixed $action): never
{
    $fields = match ($action) {
        'preview' => ['channel', 'project', 'conversation', 'query', 'scenario', 'participant'],
        'file' => ['file'],
        'save' => ['file', 'revision', 'text'],
        default => null,
    };
    if ($fields === null) {
        instructionApiError('Operação desconhecida.', 'not_found', 404);
    }
    $write = $action === 'save';
    if ($method !== ($write ? 'POST' : 'GET')) {
        header('Allow: ' . ($write ? 'POST' : 'GET'));
        instructionApiError('Método inválido para esta operação.', 'method_not_allowed', 405);
    }
    $maximum = 400 * 1024;
    if ($write) {
        $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        if (($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin
            || !hash_equals($_SESSION['csrf'], $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')) {
            instructionApiError('Sessão inválida. Recarregue a página.', 'invalid_session', 403);
        }
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            instructionApiError('Envie os dados em JSON.', 'invalid_content_type', 415);
        }
        $raw = file_get_contents('php://input', false, null, 0, $maximum + 1);
        if (is_string($raw) && strlen($raw) > $maximum) {
            instructionApiError('O arquivo excede o limite do editor.', 'too_large', 413);
        }
        $body = is_string($raw) ? json_decode($raw, false, 8) : null;
        if (!$body instanceof stdClass) {
            instructionApiError('Dados de instruções inválidos.', 'invalid_content', 400);
        }
        $input = array_intersect_key((array) $body, array_flip($fields));
        ignore_user_abort(true);
    } else {
        $input = array_intersect_key($_GET, array_flip($fields));
        if (array_filter($input, static fn ($value) => !is_string($value) || strlen($value) > 480) !== []) {
            instructionApiError('Contexto de instruções inválido.', 'invalid_context', 400);
        }
    }
    session_write_close();

    if ($action === 'preview' && in_array($input['channel'] ?? 'web', ['web', 'telegram'], true)) {
        $endpoint = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
        try {
            $live = $endpoint !== null ? webDaemonRpc($endpoint, 'telegram.instructions.preview', $input, 5.5) : null;
        } catch (RuntimeException) {
            $live = null;
        }
        if (($live['ok'] ?? null) === true && is_array($live['result'] ?? null)) {
            portalJson(['ok' => true, 'data' => $live['result']]);
        }
        if (($live['ok'] ?? null) === false && !in_array($live['error_code'] ?? '', ['service_unavailable', 'rpc_method_not_found'], true)
            && ($live['error'] ?? '') !== 'unknown Telegram method') {
            $code = $live['error_code'] ?? 'invalid_content';
            instructionApiError($live['error'] ?? 'Prévia indisponível.', $code, $code === 'not_found' ? 404 : 422);
        }
    }

    try {
        $data = webPythonOperation($root, readInstance($root), 'onmyoji_daemon.developer_instructions_web', 'de instruções',
            $action, 15, $input, sensitiveFields: ['text'], maxInputBytes: $maximum, maxOutputBytes: 1024 * 1024);
    } catch (WebPythonOperationException $error) {
        $status = match ($error->reason) {
            'not_found' => 404,
            'unsafe_path' => 403,
            'stale_revision', 'setup_busy' => 409,
            'too_large' => 413,
            'service_unavailable', 'unavailable' => 503,
            default => 422,
        };
        instructionApiError($error->getMessage(), $error->reason, $status);
    } catch (RuntimeException) {
        instructionApiError('O serviço de instruções está indisponível. Verifique o runtime da instância.', 'unavailable', 503);
    }
    portalJson(['ok' => true, 'data' => $data]);
}
