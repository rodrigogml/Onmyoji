<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const MCP_BIS_SECTIONS = ['mcp-bis2cmd', 'mcp-bis10cmd'];
const MCP_OAUTH_SECTIONS = ['mcp-google', 'mcp-spotify'];

/** Executa a operação no runtime que administra os perfis e resolve o KeePass. */
function mcpProfileCatalogCall(string $root, array $instance, string $section, string $label, string $action,
    #[SensitiveParameter] array $input = []): array
{
    $connectionTimeout = in_array($section, MCP_BIS_SECTIONS, true) ? 210 : 110;
    $timeout = in_array($action, ['create', 'edit', 'enable', 'test'], true) ? $connectionTimeout : 25;
    $operation = substr($section, strlen('mcp-')) . ':' . $action;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.web_profile_catalog', 'de ' . $label,
        $operation, $timeout, $input, sensitiveFields: ['token', 'app_key', 'app_secret',
            'db_username', 'db_password', 'access_key_id', 'secret_access_key', 'client_id', 'client_secret'], maxInputBytes: 32768);
}

/** Encaminha os campos permitidos da operação, com a revisão observada pelo usuário. */
function submitMcpProfileCatalog(string $root, array $instance, string $section, string $label, string $action,
    #[SensitiveParameter] array $form): array
{
    [$selectors, $secrets] = match ($section) {
        'mcp-omie' => [['app_key_field', 'app_secret_field'], ['app_key', 'app_secret']],
        'mcp-mysql' => [['username_field', 'password_field'], ['db_username', 'db_password']],
        'mcp-aws' => [['access_key_id_field', 'secret_access_key_field'], ['access_key_id', 'secret_access_key']],
        'mcp-google' => [['client_id_field', 'client_secret_field'], ['client_id', 'client_secret']],
        'mcp-spotify' => [['client_id_field', 'refresh_token_field'], ['client_id']],
        'mcp-bis2cmd', 'mcp-bis10cmd' => [['username_field', 'password_field'], []],
        default => [['credential_field'], ['token']],
    };
    $reference = [];
    foreach ($section === 'mcp-bis10cmd' ? ['jndi_', 'bis_'] : [''] as $prefix) {
        foreach (['credential_profile', 'credential_entry_path', 'customize_credential_entry_path', ...$selectors] as $field) {
            $reference[] = $prefix . $field;
        }
    }
    $extra = match ($section) {
        'mcp-forward-email' => ['domain'],
        'mcp-notion' => ['readable_roots'],
        'mcp-mysql' => ['host', 'database', 'socket', 'readable_roots', 'allow_client_commands'],
        'mcp-aws' => ['cli_path', 'region', 'expected_account_id', 'readable_roots', 'writable_roots'],
        'mcp-google' => ['oauth_profile', 'user_id', 'readable_roots', 'writable_roots'],
        'mcp-spotify' => ['callback_port'],
        'mcp-bis2cmd' => ['installation_id', 'host', 'port', 'readable_roots', 'writable_roots'],
        'mcp-bis10cmd' => ['installation_id', 'host', 'port', 'locale'],
        default => [],
    };
    $isBis = in_array($section, MCP_BIS_SECTIONS, true);
    $updates = $isBis ? [] : [...$secrets, 'credential_ticket', 'replace_credentials'];
    $fields = match ($action) {
        'create', 'edit' => [...$reference, ...$updates, ...$extra, 'description'],
        'inspect' => $isBis ? [...$reference, 'editor_action', 'credential_kind'] : [...$reference, 'editor_action'],
        'rename' => $section === 'mcp-bis2cmd' ? ['new_name', 'confirm'] : throw new RuntimeException('Operação de perfil MCP inválida.', 400),
        'remove' => ['confirm'],
        'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação de perfil MCP inválida.', 400),
    };
    if ($section === 'mcp-todoist') {
        $form['credential_ticket'] ??= $form['token_ticket'] ?? '';
        $form['replace_credentials'] ??= $form['replace_token'] ?? '';
    }
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        $limit = in_array($key, ['readable_roots', 'writable_roots'], true) ? 4096 : 2048;
        if (!is_string($value) || strlen($value) > $limit || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil MCP inválidos.', 400);
        }
        $input[$key] = trim($value);
    }
    if (!in_array($action, ['test', 'inspect'], true)) {
        ignore_user_abort(true);
    }
    return mcpProfileCatalogCall($root, $instance, $section, $label, $action, $input);
}
