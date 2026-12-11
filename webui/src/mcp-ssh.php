<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function mcpSshCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['edit', 'test', 'enable', 'password_check', 'password_save'], true) ? 85 : 25;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.ssh.web', 'do SSH', $action, $timeout,
        $input, sensitiveFields: ['password'], maxInputBytes: 16384);
}

function submitMcpSsh(string $root, array $instance, string $action, array $form): array
{
    if ($action === 'confirm_host') {
        $confirmation = $_SESSION['mcp_ssh_confirmation'] ?? null;
        $ticket = $form['ticket'] ?? null;
        if (!is_array($confirmation) || !is_string($ticket) || !hash_equals($confirmation['ticket'], $ticket)
            || $confirmation['expires'] < time()) {
            throw new WebPythonOperationException('stale_preview', 'A confirmação expirou. Consulte a chave SSH novamente.', []);
        }
        $input = $confirmation['form'];
        $input['confirmed_fingerprint'] = $confirmation['preview']['fingerprint'];
        ignore_user_abort(true);
        $result = mcpSshCall($root, $instance, $confirmation['action'], $input);
        unset($_SESSION['mcp_ssh_confirmation']);
        return $result;
    }
    $fields = match ($action) {
        'create', 'edit' => ['description', 'host', 'port', 'username', 'auth_mode', 'credential_profile',
            'credential_entry_path', 'password_field', 'key_attachment', 'certificate_attachment', 'passphrase_field',
            'readable_roots', 'writable_roots'],
        'remove' => ['confirm'],
        'password_save' => ['password', 'password_ticket', 'replace_password'],
        'verify_host', 'test', 'enable', 'disable', 'password_check' => [],
        default => throw new RuntimeException('Operação do MCP SSH inválida.', 400),
    };
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        $limit = in_array($key, ['readable_roots', 'writable_roots'], true) ? 4096 : 1024;
        if (!is_string($value) || strlen($value) > $limit || !preg_match('//u', $value)
            || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil SSH inválidos.', 400);
        }
        $input[$key] = $key === 'password' ? $value : trim($value);
    }
    if (!in_array($action, ['test', 'verify_host', 'password_check'], true)) {
        ignore_user_abort(true);
    }
    $result = mcpSshCall($root, $instance, $action, $input);
    if (isset($result['host_preview'])) {
        $ticket = bin2hex(random_bytes(32));
        $_SESSION['mcp_ssh_confirmation'] = ['ticket' => $ticket, 'form' => $input, 'action' => $action,
            'preview' => $result['host_preview'], 'expires' => time() + 300];
        $result['host_preview']['ticket'] = $ticket;
        $result['host_preview']['trigger'] = match ($action) {
            'create' => 'mcp-ssh-add',
            'edit' => 'mcp-ssh-edit-' . $input['name'],
            default => 'mcp-ssh-verify-' . $input['name'],
        };
    }
    return $result;
}
