<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const MCP_EMAIL_SIGNATURE_SOURCE_BYTES = 12 * 1024 * 1024;

/** Executa a operação administrativa no mesmo runtime que lê o cadastro MCP. */
function mcpEmailCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['test', 'enable', 'edit'], true) ? 100
        : (in_array($action, ['monitor_editor', 'monitor_save'], true) ? 55 : 20);
    $signature = $action === 'signature_save' || $action === 'signature_image';
    $maxInput = match ($action) {
        'create', 'edit' => 98_304,
        'monitor_save' => 640_000,
        'signature_save', 'signature_image' => 1_420_000,
        default => 32_768,
    };
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.email.web', 'de e-mail', $action, $timeout, $input,
        maxInputBytes: $maxInput, maxOutputBytes: $action === 'monitor_editor' ? 640_000 : ($signature ? 360_000 : 262144));
}

/** Lê as opções da checagem após o operador abrir o diálogo. */
function mcpEmailMonitorEditor(string $root, string $method, mixed $name): never
{
    if ($method !== 'GET') {
        header('Allow: GET');
        portalJson(['ok' => false, 'message' => 'Abra a checagem pela lista de contas.'], 405);
    }
    if (!is_string($name) || preg_match('/\A[A-Za-z0-9_-]{1,100}\z/', $name) !== 1) {
        portalJson(['ok' => false, 'message' => 'A conta de e-mail é inválida.'], 400);
    }
    session_write_close();
    try {
        $editor = mcpEmailCall($root, readInstance($root), 'monitor_editor', ['name' => $name]);
        portalJson(['ok' => true, 'editor' => $editor]);
    } catch (WebPythonOperationException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], $error->reason === 'account_conflict' ? 404 : 422);
    } catch (RuntimeException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], 503);
    }
}

/** Entrega a prévia pelo painel autenticado, sem expor a pasta de configuração. */
function mcpEmailSignatureImage(string $root, string $method, mixed $name): never
{
    $scope = hash('sha256', session_id());
    session_write_close();
    if (($method !== 'GET' && $method !== 'HEAD') || !is_string($name) || preg_match('/\A[A-Za-z0-9_-]{1,100}\z/', $name) !== 1) {
        http_response_code(404);
        exit;
    }
    try {
        $reference = array_intersect_key($_GET, ['ticket' => true, 'v' => true]);
        $image = mcpEmailCall($root, readInstance($root), 'signature_image', [
            'name' => $name, 'scope' => $scope, 'ticket' => $reference['ticket'] ?? '', 'asset' => $reference['v'] ?? '',
        ]);
        $mime = $image['content_type'] ?? null;
        $data = base64_decode($image['image'] ?? '', true);
        if (!in_array($mime, ['image/jpeg', 'image/png'], true) || $data === false || $data === '') {
            throw new RuntimeException();
        }
    } catch (RuntimeException) {
        http_response_code(404);
        exit;
    }
    header('Content-Type: ' . $mime);
    header('Content-Length: ' . strlen($data));
    if ($method === 'GET') {
        echo $data;
    }
    exit;
}

function mcpEmailSignatureError(string $code, string $message, int $status): never
{
    portalJson(['ok' => false, 'error' => compact('code', 'message')], $status);
}

/** Envia o original ao runtime para recortar e preparar a imagem que aparecerá no editor. */
function mcpEmailPrepareSignatureImage(string $root, string $method, bool $secure): never
{
    if ($method !== 'POST') {
        header('Allow: POST');
        mcpEmailSignatureError('method_not_allowed', 'Envie a imagem pelo diálogo de recorte da assinatura.', 405);
    }
    $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
    $csrf = $_SESSION['csrf'] ?? '';
    if (($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin || $csrf === ''
        || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')) {
        mcpEmailSignatureError('invalid_session', 'A sessão não autorizou o recorte. Recarregue o painel e tente novamente.', 403);
    }
    $scope = hash('sha256', session_id());
    session_write_close();
    if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/octet-stream') {
        mcpEmailSignatureError('invalid_content_type', 'Envie o arquivo original pelo diálogo de recorte.', 415);
    }
    $input = array_intersect_key($_GET, array_flip(['name', 'x', 'y', 'width', 'height']));
    if (!is_string($input['name'] ?? null) || preg_match('/\A[A-Za-z0-9_-]{1,100}\z/', $input['name']) !== 1) {
        mcpEmailSignatureError('invalid_account', 'A conta de e-mail é inválida. Reabra a assinatura pela lista de contas.', 422);
    }
    foreach (['x', 'y', 'width', 'height'] as $key) {
        if (!is_string($input[$key] ?? null) || preg_match('/\A[0-9]{1,8}\z/', $input[$key]) !== 1) {
            mcpEmailSignatureError('invalid_signature_crop', 'As coordenadas são inválidas. Use Selecionar tudo ou ajuste as alças.', 422);
        }
    }
    $directory = resolveOnmyojiPath($root, 'tmp/web-ui');
    $id = bin2hex(random_bytes(16));
    $path = $directory === null ? null : $directory . DIRECTORY_SEPARATOR . 'email-signature-input-' . $id;
    $target = $path === null ? false : @fopen($path, 'xb');
    if ($target === false) {
        mcpEmailSignatureError('signature_input_unavailable', 'O servidor não conseguiu receber o arquivo. Confira o espaço e o acesso em tmp/web-ui e tente novamente.', 503);
    }
    if (PHP_OS_FAMILY !== 'Windows') {
        @chmod($path, 0600);
    }
    try {
        $source = fopen('php://input', 'rb');
        $size = $source === false ? false : @stream_copy_to_stream($source, $target, MCP_EMAIL_SIGNATURE_SOURCE_BYTES + 1);
        if ($source !== false) {
            fclose($source);
        }
        fclose($target);
        if ($size === false || (isset($_SERVER['CONTENT_LENGTH']) && $size < min((int) $_SERVER['CONTENT_LENGTH'], MCP_EMAIL_SIGNATURE_SOURCE_BYTES + 1))) {
            $error = ['signature_input_incomplete', 'O envio ficou incompleto. Verifique a conexão com o painel e tente novamente.', 400];
        } elseif ($size > MCP_EMAIL_SIGNATURE_SOURCE_BYTES) {
            $error = ['signature_image_too_large', 'O original excede 12 MiB. Selecione um arquivo menor ou exporte uma cópia compactada.', 413];
        } else {
            $result = mcpEmailCall($root, readInstance($root), 'signature_prepare', [...$input, 'upload' => $id, 'scope' => $scope]);
        }
    } catch (WebPythonOperationException $exception) {
        $status = match ($exception->reason) {
            'signature_image_too_large' => 413,
            'runtime_not_ready', 'signature_input_unavailable', 'signature_preview_unavailable', 'operation_failed' => 503,
            default => 422,
        };
        $error = [$exception->reason, $exception->getMessage(), $status];
    } catch (RuntimeException $exception) {
        $error = ['signature_processing_unavailable', $exception->getMessage(), 503];
    } finally {
        @unlink($path);
    }
    if (isset($error)) {
        mcpEmailSignatureError(...$error);
    }
    portalJson(['ok' => true, 'image' => $result]);
}

/** Encaminha somente os campos do cadastro. O formulário recebe referências KeePass. */
function submitMcpEmail(string $root, array $instance, string $action, array $form): array
{
    if ($action === 'check_now') {
        return ['text' => submitEmailCheckNow($root), 'kind' => 'success'];
    }
    $fields = match ($action) {
        'create', 'edit' => ['address', 'display_name', 'description', 'allowed_senders', 'readable_roots', 'writable_roots',
            'sent_copy', 'smtp_copy_cc', 'smtp_copy_bcc', 'smtp_copy_to', 'inbox', 'sent', 'drafts', 'trash', 'archive'],
        'remove' => ['confirm'],
        'signature_save' => ['signature_text', 'signature_items', 'image_offset', 'remove_signature_image'],
        'monitor_save' => ['enabled', 'interval', 'instructions', 'thread_policy', 'filter_default', 'filter_rules',
            'channel_type', 'destination', 'smtp_account', 'subject', 'conversation', 'model', 'reasoning_effort', 'service_tier', 'turn_access',
            'retention_mode', 'retention_days'],
        'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação de e-mail inválida.', 400),
    };
    $pick = static function (array $source, array $keys): array {
        $values = [];
        foreach (array_intersect_key($source, array_fill_keys($keys, true)) as $key => $value) {
            $maximum = match ($key) {
                'filter_rules' => 480_000,
                'instructions' => 40_000,
                'signature_text', 'signature_items' => 16_000,
                default => 8192,
            };
            if (!is_string($value) || strlen($value) > $maximum || !preg_match('//u', $value) || str_contains($value, "\0")) {
                throw new RuntimeException('Dados de e-mail inválidos.', 400);
            }
            $values[$key] = $key === 'signature_text' ? $value : trim($value);
        }
        return $values;
    };
    $input = $pick($form, ['name', 'revision', ...$fields]);
    if ($action === 'signature_save') {
        $upload = $form['signature_upload'] ?? '';
        if (!is_string($upload) || strlen($upload) > 1_398_104 || preg_match('/[^A-Za-z0-9+\/=]/', $upload)) {
            throw new RuntimeException('Use a imagem preparada pelo recorte ou redimensionamento.', 400);
        }
        $input['signature_upload'] = $upload;
        $input['scope'] = hash('sha256', session_id());
    }
    if (in_array($action, ['create', 'edit'], true)) {
        foreach (['incoming', 'smtp'] as $kind) {
            $endpoint = $form[$kind] ?? [];
            if (!is_array($endpoint)) {
                throw new RuntimeException('Conexão de e-mail inválida.', 400);
            }
            $input[$kind] = (object) $pick($endpoint, ['protocol', 'host', 'security', 'port', 'username',
                'credential_profile', 'credential_entry_path']);
        }
    }
    if ($action !== 'test') {
        ignore_user_abort(true);
    }
    $result = mcpEmailCall($root, $instance, $action, $input);
    $message = $result['message'] ?? null;
    if (!is_string($message) || $message === '' || strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw new RuntimeException('O MCP de e-mail não confirmou o resultado da operação.');
    }
    return ['text' => $message, 'kind' => ($result['connected'] ?? true) ? 'success' : 'error'];
}
