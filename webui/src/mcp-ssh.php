<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const MCP_SSH_UPLOAD_BYTES = 32_768;
const MCP_SSH_FORM_BYTES = 114_688;

function mcpSshReadJson(): array
{
    $raw = file_get_contents('php://input', false, null, 0, MCP_SSH_FORM_BYTES + 1);
    if (!is_string($raw) || strlen($raw) > MCP_SSH_FORM_BYTES) {
        throw new RuntimeException('Envie arquivos SSH de até 32 KiB cada.', 413);
    }
    $form = json_decode($raw, true, 4);
    if (!is_array($form) || !in_array($form['action'] ?? null, ['mcp-ssh:create', 'mcp-ssh:edit'], true)) {
        throw new RuntimeException('Envio de credenciais SSH inválido.', 400);
    }
    return $form;
}

function mcpSshCall(string $root, array $instance, string $action, #[SensitiveParameter] array $input = []): array
{
    $timeout = in_array($action, ['create', 'edit', 'test', 'enable'], true) ? 85 : 25;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.ssh.web', 'do SSH', $action, $timeout,
        $input, sensitiveFields: ['password', 'passphrase', 'private_key_file', 'certificate_file'], maxInputBytes: MCP_SSH_FORM_BYTES);
}

function mcpSshHostScope(string $action, array $form): array
{
    return [$action, $form['name'] ?? '', $form['revision'] ?? '', $form['host'] ?? '', $form['port'] ?? ''];
}

function submitMcpSsh(string $root, array $instance, string $action, #[SensitiveParameter] array $form): array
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
            'credential_entry_path', 'customize_credential_entry_path', 'password_field', 'key_attachment', 'certificate_attachment',
            'passphrase_field', 'readable_roots', 'writable_roots', 'password', 'passphrase', 'private_key_file',
            'certificate_file', 'replace_credentials', 'host_ticket'],
        'remove' => ['confirm'],
        'probe_host' => ['host', 'port', 'editor_action'],
        'verify_host', 'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação do MCP SSH inválida.', 400),
    };
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        $limit = match ($key) {
            'private_key_file', 'certificate_file' => 4 * (int) ceil(MCP_SSH_UPLOAD_BYTES / 3),
            'readable_roots', 'writable_roots' => 4096,
            default => 1024,
        };
        if (!is_string($value) || strlen($value) > $limit || !preg_match('//u', $value)
            || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil SSH inválidos.', 400);
        }
        $input[$key] = in_array($key, ['password', 'passphrase'], true) ? $value : trim($value);
    }
    if ($action === 'probe_host' && !in_array($input['editor_action'] ?? '', ['create', 'edit'], true)) {
        throw new RuntimeException('Consulta da chave SSH inválida.', 400);
    }
    $ticket = $input['host_ticket'] ?? '';
    unset($input['host_ticket']);
    if ($ticket !== '') {
        $host = $_SESSION['mcp_ssh_editor_host'] ?? null;
        if (!is_array($host) || $host['expires'] < time() || !hash_equals($host['ticket'], $ticket)
            || $host['scope'] !== mcpSshHostScope($action, $input)) {
            throw new WebPythonOperationException('stale_preview', 'Consulte a chave do servidor SSH novamente.', []);
        }
        $input['confirmed_fingerprint'] = $host['fingerprint'];
    }
    if (!in_array($action, ['test', 'verify_host', 'probe_host'], true)) {
        ignore_user_abort(true);
    }
    $result = mcpSshCall($root, $instance, $action, $input);
    if ($ticket !== '') {
        unset($_SESSION['mcp_ssh_editor_host']);
    }
    if ($action === 'probe_host') {
        $ticket = bin2hex(random_bytes(32));
        $_SESSION['mcp_ssh_editor_host'] = ['ticket' => $ticket, 'expires' => time() + 300,
            'scope' => mcpSshHostScope($input['editor_action'], $input), 'fingerprint' => $result['host_preview']['fingerprint']];
        $result['host_preview']['ticket'] = $ticket;
    } elseif ($action === 'verify_host' && isset($result['host_preview'])) {
        $ticket = bin2hex(random_bytes(32));
        $_SESSION['mcp_ssh_confirmation'] = ['ticket' => $ticket, 'form' => $input, 'action' => $action,
            'preview' => $result['host_preview'], 'expires' => time() + 300];
        $result['host_preview']['ticket'] = $ticket;
        $result['host_preview']['trigger'] = 'mcp-ssh-verify-' . $input['name'];
    }
    return $result;
}
