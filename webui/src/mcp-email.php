<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação administrativa no mesmo runtime que lê o cadastro MCP. */
function mcpEmailCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['test', 'enable', 'edit'], true) ? 100 : 20;
    $signature = $action === 'signature_save' || $action === 'signature_image';
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.email.web', 'de e-mail', $action, $timeout, $input,
        maxInputBytes: $signature ? 1_420_000 : 32768, maxOutputBytes: $signature ? 360_000 : 262144);
}

/** Entrega a prévia pelo painel autenticado, sem expor a pasta de configuração. */
function mcpEmailSignatureImage(string $root, string $method, mixed $name): never
{
    session_write_close();
    if (($method !== 'GET' && $method !== 'HEAD') || !is_string($name) || preg_match('/\A[A-Za-z0-9_-]{1,100}\z/', $name) !== 1) {
        http_response_code(404);
        exit;
    }
    try {
        $image = mcpEmailCall($root, readInstance($root), 'signature_image', ['name' => $name]);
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

/** Encaminha somente os campos do cadastro. O formulário recebe referências KeePass. */
function submitMcpEmail(string $root, array $instance, string $action, array $form): array
{
    $fields = match ($action) {
        'create', 'edit' => ['address', 'display_name', 'description', 'allowed_senders', 'readable_roots', 'writable_roots',
            'sent_copy', 'inbox', 'sent', 'drafts', 'trash', 'archive'],
        'remove' => ['confirm'],
        'signature_save' => ['signature_text', 'image_offset', 'max_width', 'max_height', 'max_kib', 'remove_signature_image'],
        'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação de e-mail inválida.', 400),
    };
    $pick = static function (array $source, array $keys): array {
        $values = [];
        foreach (array_intersect_key($source, array_fill_keys($keys, true)) as $key => $value) {
            $maximum = $key === 'signature_text' ? 16000 : 8192;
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
