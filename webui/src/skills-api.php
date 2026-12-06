<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const ONMYOJI_SKILL_API_BYTES = 8 * 1024 * 1024;

function skillsApiError(string $code, string $message, int $status, array $details = []): never
{
    portalJson(['ok' => false, 'error' => compact('code', 'message', 'details')], $status);
}

/** Entrega downloads como anexos e libera prévia somente para imagens raster reconhecidas. */
function outputSkillAsset(array $asset, string $method, string $path): never
{
    $content = isset($asset['content']) && is_string($asset['content']) ? base64_decode($asset['content'], true) : false;
    if ($content === false) {
        skillsApiError('asset_unavailable', 'Não foi possível ler o arquivo.', 503);
    }
    $inline = ($_GET['inline'] ?? null) === '1';
    $mime = 'application/octet-stream';
    if ($inline) {
        $mime = (@getimagesizefromstring($content) ?: [])['mime'] ?? '';
        if (!in_array($mime, ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif', 'image/bmp'], true)) {
            skillsApiError('preview_unsupported', 'Use Baixar para abrir este formato.', 415);
        }
    }
    $filename = rawurlencode(basename(str_replace('\\', '/', $path)));
    header('Content-Type: ' . $mime);
    header('Content-Disposition: ' . ($inline ? 'inline' : 'attachment') . "; filename=\"arquivo\"; filename*=UTF-8''" . $filename);
    header('Content-Length: ' . strlen($content));
    header('Cross-Origin-Resource-Policy: same-origin');
    if ($method !== 'HEAD') {
        echo $content;
    }
    exit;
}

/** Mantém as operações dos arquivos na sessão administrativa e no serviço de Skills da base. */
function handleSkillsApi(string $root, string $method, bool $secure, mixed $action): never
{
    $reads = ['catalog', 'metadata', 'tree', 'search', 'file', 'asset'];
    $writes = ['publication', 'create-skill', 'prepare-save', 'save', 'create', 'import', 'move', 'delete',
        'review-open', 'review-status', 'review-save', 'review-preview', 'review-apply', 'review-discard', 'review-cleanup'];
    if (!in_array($action, [...$reads, ...$writes], true)) {
        skillsApiError('unknown_operation', 'Operação de Skills desconhecida.', 404);
    }
    $read = in_array($action, $reads, true);
    $methods = $read ? ($action === 'asset' ? ['GET', 'HEAD'] : ['GET']) : ['POST'];
    if (!in_array($method, $methods, true)) {
        header('Allow: ' . implode(', ', $methods));
        skillsApiError('method_not_allowed', 'Método inválido para esta operação.', 405);
    }

    if ($read) {
        $input = array_intersect_key($_GET, array_flip(['skill', 'path', 'query', 'limit', 'offset', 'cursor']));
        session_write_close();
    } else {
        $expectedOrigin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $csrf = $_SESSION['csrf'] ?? '';
        if (($_SERVER['HTTP_ORIGIN'] ?? $expectedOrigin) !== $expectedOrigin || $csrf === ''
            || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')) {
            skillsApiError('invalid_session', 'Sessão inválida. Recarregue a página.', 403);
        }
        $needsConfirmationKey = in_array($action, ['prepare-save', 'save'], true);
        if ($needsConfirmationKey) {
            $_SESSION['skillConfirmationKey'] ??= bin2hex(random_bytes(32));
            $confirmationKey = $_SESSION['skillConfirmationKey'];
        }
        session_write_close();
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            skillsApiError('invalid_content_type', 'Envie os dados da operação em JSON.', 415);
        }
        $body = file_get_contents('php://input', false, null, 0, ONMYOJI_SKILL_API_BYTES + 1);
        if (is_string($body) && strlen($body) > ONMYOJI_SKILL_API_BYTES) {
            skillsApiError('file_too_large', 'Os dados excedem o limite desta operação.', 413);
        }
        $data = is_string($body) ? json_decode($body, false, 24) : null;
        if (!$data instanceof stdClass) {
            skillsApiError('invalid_request', 'Os dados da operação são inválidos.', 400);
        }
        $input = (array) $data;
        unset($input['_confirmationKey']);
        if ($needsConfirmationKey) {
            $input['_confirmationKey'] = $confirmationKey;
        }
    }
    if ($action === 'catalog') {
        $catalog = readSkills($root);
        if (isset($catalog['error'])) {
            skillsApiError('catalog_unavailable', $catalog['error'], 503);
        }
        portalJson(['ok' => true, 'data' => $catalog]);
    }

    try {
        $instance = readInstance($root);
        $data = webPythonOperation($root, $instance, 'onmyoji_daemon.skill_editor', 'de Skills', $action, 20,
            $input, ['_confirmationKey'], ONMYOJI_SKILL_API_BYTES, ONMYOJI_SKILL_API_BYTES);
    } catch (WebPythonOperationException $error) {
        $status = match (true) {
            str_contains($error->reason, 'not_found') => 404,
            in_array($error->reason, ['file_too_large', 'too_large'], true) => 413,
            $error->reason === 'unsafe_path' => 403,
            $error->reason === 'invalid_input' => 400,
            str_contains($error->reason, 'conflict'), str_contains($error->reason, 'stale'),
                in_array($error->reason, ['already_exists', 'confirmation_required', 'file_changed', 'skills_busy',
                    'destination_exists', 'operation_pending', 'proposal_changed'], true) => 409,
            default => 422,
        };
        skillsApiError($error->reason, $error->getMessage(), $status, $error->details);
    } catch (RuntimeException $error) {
        skillsApiError('skills_unavailable', $error->getMessage(), 503);
    }
    if ($action === 'asset') {
        outputSkillAsset($data, $method, $input['path']);
    }
    portalJson(['ok' => true, 'data' => $data]);
}
