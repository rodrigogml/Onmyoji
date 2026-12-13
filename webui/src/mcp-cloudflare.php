<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function mcpCloudflareCall(string $root, array $instance, string $action, #[SensitiveParameter] array $input = []): array
{
    $timeout = in_array($action, ['test', 'test_draft'], true) ? 150 : 100;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.cloudflare.web', 'do MCP Cloudflare', $action,
        $timeout, $input, sensitiveFields: ['token']);
}

function submitMcpCloudflare(string $root, array $instance, string $action, #[SensitiveParameter] array $form): string
{
    $intent = $form['intent'] ?? 'save';
    $editing = in_array($action, ['create', 'edit'], true);
    if ($editing && !in_array($intent, ['save', 'check_credential', 'test_draft'], true)) {
        throw new RuntimeException('Operação do MCP Cloudflare inválida.', 400);
    }
    $fields = match ($action) {
        'create', 'edit' => ['description', 'credential_profile', 'credential_entry_path',
            'customize_credential_entry_path', 'zone_id', 'start_disabled', 'replace_token'],
        'remove' => ['confirm'],
        'enable', 'disable', 'test' => [],
        default => throw new RuntimeException('Operação do MCP Cloudflare inválida.', 400),
    };
    if ($editing && $intent !== 'check_credential') {
        $fields[] = 'token';
    }
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        if (!is_string($value) || strlen($value) > 2048 || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil Cloudflare inválidos.', 400);
        }
        $input[$key] = $key === 'token' ? $value : trim($value);
    }
    if ($editing && $intent !== 'save') {
        $input['creating'] = $action === 'create' ? '1' : '0';
        $action = $intent;
    }
    if (!in_array($action, ['test', 'test_draft', 'check_credential'], true)) {
        ignore_user_abort(true);
    }
    $result = mcpCloudflareCall($root, $instance, $action, $input);
    $message = $result['message'] ?? null;
    if (!is_string($message) || $message === '' || strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw new RuntimeException('O MCP Cloudflare não confirmou o resultado da operação.');
    }
    return $message;
}
