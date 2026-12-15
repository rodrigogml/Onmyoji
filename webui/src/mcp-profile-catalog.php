<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação no runtime que administra os perfis e resolve o KeePass. */
function mcpProfileCatalogCall(string $root, array $instance, string $section, string $label, string $action,
    #[SensitiveParameter] array $input = []): array
{
    $timeout = in_array($action, ['create', 'edit', 'enable', 'test'], true) ? 110 : 25;
    $operation = substr($section, strlen('mcp-')) . ':' . $action;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.web_profile_catalog', 'de ' . $label,
        $operation, $timeout, $input, sensitiveFields: ['token', 'app_key', 'app_secret']);
}

/** Encaminha os campos permitidos da operação, com a revisão observada pelo usuário. */
function submitMcpProfileCatalog(string $root, array $instance, string $section, string $label, string $action,
    #[SensitiveParameter] array $form): array
{
    $reference = ['credential_profile', 'credential_entry_path', 'customize_credential_entry_path'];
    $selectors = $section === 'mcp-omie' ? ['app_key_field', 'app_secret_field'] : ['credential_field'];
    $secrets = $section === 'mcp-omie' ? ['app_key', 'app_secret'] : ['token'];
    $extra = match ($section) {
        'mcp-forward-email' => ['domain'],
        'mcp-notion' => ['readable_roots'],
        default => [],
    };
    $fields = match ($action) {
        'create', 'edit' => [...$reference, ...$selectors, ...$secrets, ...$extra, 'description', 'credential_ticket', 'replace_credentials'],
        'inspect' => [...$reference, ...$selectors, 'editor_action'],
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
        $limit = $key === 'readable_roots' ? 4096 : 2048;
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
