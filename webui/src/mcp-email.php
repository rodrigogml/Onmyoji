<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação administrativa no mesmo runtime que lê o cadastro MCP. */
function mcpEmailCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['test', 'enable', 'edit'], true) ? 100 : 15;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.email.web', 'de e-mail', $action, $timeout, $input,
        maxInputBytes: 32768);
}

/** Encaminha somente os campos do cadastro. O formulário recebe referências KeePass. */
function submitMcpEmail(string $root, array $instance, string $action, array $form): array
{
    $fields = match ($action) {
        'create', 'edit' => ['address', 'display_name', 'description', 'allowed_senders', 'readable_roots', 'writable_roots',
            'sent_copy', 'inbox', 'sent', 'drafts', 'trash', 'archive'],
        'remove' => ['confirm'],
        'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação de e-mail inválida.', 400),
    };
    $pick = static function (array $source, array $keys): array {
        $values = [];
        foreach (array_intersect_key($source, array_fill_keys($keys, true)) as $key => $value) {
            if (!is_string($value) || strlen($value) > 8192 || !preg_match('//u', $value) || str_contains($value, "\0")) {
                throw new RuntimeException('Dados de e-mail inválidos.', 400);
            }
            $values[$key] = trim($value);
        }
        return $values;
    };
    $input = $pick($form, ['name', 'revision', ...$fields]);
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
