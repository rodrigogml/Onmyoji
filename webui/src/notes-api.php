<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const WEB_NOTES_TRANSFER_BYTES = 8 * 1024 * 1024;

function notesApiError(string $code, string $message, int $status, array $details = []): never
{
    portalJson(['ok' => false, 'error' => compact('code', 'message', 'details')], $status);
}

function handleNotesApi(string $root, string $method, bool $secure, mixed $action): never
{
    $reads = ['tree', 'page', 'search', 'history', 'version', 'trash', 'asset', 'mcp-config', 'proposals', 'review'];
    $writes = ['create', 'organize', 'save', 'resolve-link', 'restore-version', 'send-to-trash', 'restore-page', 'purge',
        'upload', 'configure-mcp', 'note-policy', 'apply-review'];
    if (!in_array($action, [...$reads, ...$writes], true)) {
        notesApiError('unknown_operation', 'Operação de Notas desconhecida.', 404);
    }
    $read = in_array($action, $reads, true);
    $allowed = $read ? ($action === 'asset' ? ['GET', 'HEAD'] : ['GET']) : ['POST'];
    if (!in_array($method, $allowed, true)) {
        header('Allow: ' . implode(', ', $allowed));
        notesApiError('method_not_allowed', 'Método inválido para esta operação.', 405);
    }
    if (!$read) {
        $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $csrf = $_SESSION['csrf'] ?? '';
        if ($csrf === '' || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')
            || ($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin) {
            notesApiError('invalid_session', 'Sessão inválida. Recarregue a página.', 403);
        }
        $_SESSION['notesImageOwner'] ??= bin2hex(random_bytes(16));
    }
    $owner = $_SESSION['notesImageOwner'] ?? null;
    session_write_close();
    if ($read) {
        $input = array_intersect_key($_GET, array_flip(['id', 'query', 'number', 'proposal']));
    } else {
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            notesApiError('invalid_content_type', 'Envie os dados da operação em JSON.', 415);
        }
        $body = file_get_contents('php://input', false, null, 0, WEB_NOTES_TRANSFER_BYTES + 1);
        if (is_string($body) && strlen($body) > WEB_NOTES_TRANSFER_BYTES) {
            notesApiError('too_large', 'Os dados ultrapassam o limite desta operação.', 413);
        }
        $data = is_string($body) ? json_decode($body, false, 16) : null;
        if (!$data instanceof stdClass) {
            notesApiError('invalid_input', 'Os dados da operação são inválidos.', 400);
        }
        $input = (array) $data;
    }
    $input['_owner'] = $owner;

    try {
        $data = webPythonOperation($root, readInstance($root), 'onmyoji_daemon.notes', 'de Notas', $action, 25,
            $input, ['_owner'], WEB_NOTES_TRANSFER_BYTES, WEB_NOTES_TRANSFER_BYTES);
    } catch (WebPythonOperationException $error) {
        $status = match ($error->reason) {
            'invalid_input', 'invalid_parent' => 400,
            'not_found' => 404,
            'in_trash' => 410,
            'conflict', 'title_conflict', 'unsaved_link', 'restore_destination', 'image_unavailable', 'review_finished' => 409,
            'too_large' => 413,
            'invalid_image' => 422,
            default => 503,
        };
        notesApiError($error->reason, $error->getMessage(), $status, $error->details);
    } catch (RuntimeException) {
        notesApiError('notes_unavailable', 'O armazenamento de Notas está indisponível.', 503);
    }
    if ($action === 'asset') {
        $content = base64_decode($data['content'] ?? '', true);
        if (!$content || !in_array($data['mime'] ?? '', ['image/png', 'image/jpeg', 'image/webp', 'image/gif'], true)) {
            notesApiError('not_found', 'Esta imagem não está disponível.', 404);
        }
        header('Content-Type: ' . $data['mime']);
        header('Content-Length: ' . strlen($content));
        header('Cross-Origin-Resource-Policy: same-origin');
        if ($method === 'GET') {
            echo $content;
        }
        exit;
    }
    portalJson(['ok' => true, 'data' => $data], in_array($action, ['create', 'upload'], true) ? 201 : 200);
}
