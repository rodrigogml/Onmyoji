<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function handleMcpMemoryApi(string $root, string $method, bool $secure): never
{
    if ($method !== 'POST') {
        header('Allow: POST');
        portalJson(['ok' => false, 'code' => 'invalid_method', 'message' => 'Envie uma operação de memória por POST.'], 405);
    }

    $maxInputBytes = 24 * 1024;
    $contentType = strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0]));
    if ($contentType !== 'application/json') {
        portalJson(['ok' => false, 'code' => 'invalid_form', 'message' => 'Envie os dados da memória em JSON.'], 415);
    }
    $raw = file_get_contents('php://input', false, null, 0, $maxInputBytes + 1);
    if ($raw === false || strlen($raw) > $maxInputBytes) {
        portalJson(['ok' => false, 'code' => 'invalid_form', 'message' => 'Os dados da memória excedem o limite permitido.'], 413);
    }
    $form = json_decode($raw, true, 8);
    if (!is_array($form) || array_is_list($form)) {
        portalJson(['ok' => false, 'code' => 'invalid_form', 'message' => 'Dados da memória inválidos.'], 400);
    }
    $csrf = $form['csrf'] ?? null;
    $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
    if (!is_string($csrf) || $csrf === '' || !hash_equals($_SESSION['csrf'] ?? '', $csrf)
        || ($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin) {
        portalJson(['ok' => false, 'code' => 'invalid_csrf', 'message' => 'Sessão inválida. Recarregue a página.'], 403);
    }
    $action = $form['action'] ?? null;
    $fields = match ($action) {
        'status', 'vectors', 'maintenance' => [],
        'migrate', 'prepare', 'rebuild' => ['revision', 'confirm'],
        'save' => ['enabled', 'max_results', 'revision', 'hybrid'],
        'list' => ['query', 'offset'],
        'get' => ['id'],
        'create' => ['applies_when', 'instruction', 'keywords', 'scope'],
        'revise' => ['id', 'revision', 'applies_when', 'instruction', 'keywords', 'scope'],
        'history' => ['id', 'revision', 'offset'],
        'revoke' => ['id', 'revision'],
        'restore' => ['id', 'revision', 'version'],
        'delete' => ['id', 'revision'],
        default => null,
    };
    if ($fields === null) {
        portalJson(['ok' => false, 'code' => 'invalid_form', 'message' => 'Operação de memória inválida.'], 400);
    }

    session_write_close();
    if (in_array($action, ['maintenance', 'migrate', 'prepare', 'rebuild'], true)) {
        require_once __DIR__ . '/memory-maintenance.php';
        $read = $action === 'maintenance';
        if (array_diff(array_keys($form), ['action', 'csrf', ...$fields])
            || (!$read && (($form['confirm'] ?? null) !== true || !is_string($form['revision'] ?? null)
                || !preg_match('/\A[a-f0-9]{64}\z/', $form['revision'])))) {
            portalJson(['ok' => false, 'code' => 'invalid_form', 'message' => 'Revise a prévia e confirme a operação.'], 400);
        }
        try {
            if (!$read) {
                ignore_user_abort(true);
            }
            $data = $read ? memoryMaintenanceStatus($root) : memoryStartMaintenance($root, $action, $form['revision']);
            portalJson(['ok' => true, 'data' => $data], $read ? 200 : 202);
        } catch (RuntimeException $error) {
            portalJson(['ok' => false, 'code' => $read ? 'unavailable' : 'maintenance_conflict',
                'message' => $error->getMessage()], $read ? 503 : 409);
        }
    }
    if (in_array($action, ['save', 'create', 'revise', 'revoke', 'restore', 'delete'], true)) {
        ignore_user_abort(true);
    }
    try {
        $input = array_intersect_key($form, array_fill_keys($fields, true));
        $data = webPythonOperation($root, readInstance($root), 'onmyoji_daemon.mcp.memory.web', 'da memória',
            $action, 25, $input, sensitiveFields: ['query', 'applies_when', 'instruction'], maxInputBytes: $maxInputBytes,
            maxOutputBytes: 384 * 1024);
    } catch (WebPythonOperationException $error) {
        $status = match ($error->reason) {
            'stale_revision', 'duplicate_condition', 'migration_required' => 409,
            'not_found' => 404,
            'invalid_form' => 400,
            'invalid_config', 'invalid_id', 'invalid_query', 'invalid_applies_when', 'invalid_instruction', 'invalid_keywords', 'invalid_version', 'invalid_scope' => 422,
            default => 503,
        };
        portalJson(['ok' => false, 'code' => $error->reason, 'message' => $error->getMessage()], $status);
    } catch (RuntimeException) {
        portalJson(['ok' => false, 'code' => 'unavailable',
            'message' => 'Não foi possível concluir a operação da memória. Verifique o estado antes de tentar novamente.'], 503);
    }
    portalJson(['ok' => true, 'data' => $data]);
}
