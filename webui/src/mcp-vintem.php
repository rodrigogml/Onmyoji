<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação no runtime que mantém os perfis MCP e resolve o KeePass. */
function mcpVintemCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['create', 'edit', 'enable', 'test', 'token_check', 'token_save'], true) ? 85 : 25;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.vintem.web', 'do Vintém', $action,
        $timeout, $input, sensitiveFields: ['token'], maxInputBytes: 50_000);
}

/** Encaminha o cadastro ou a gravação do token com a revisão do formulário. */
function submitMcpVintem(string $root, array $instance, string $action, array $form): array
{
    $fields = match ($action) {
        'create', 'edit' => ['description', 'origin', 'mode', 'credential_profile', 'credential_entry_path', 'credential_field',
            'customize_credential_entry_path', 'readable_roots'],
        'remove' => ['confirm'],
        'token_save' => ['token', 'token_ticket', 'replace_token'],
        'test', 'enable', 'disable', 'token_check' => [],
        default => throw new RuntimeException('Operação do MCP Vintém inválida.', 400),
    };
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        if (!is_string($value) || strlen($value) > ($key === 'readable_roots' ? 41_000 : 2048)
            || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil Vintém inválidos.', 400);
        }
        $input[$key] = trim($value);
    }
    if (!in_array($action, ['test', 'token_check'], true)) {
        ignore_user_abort(true);
    }
    $result = mcpVintemCall($root, $instance, $action, $input);
    $message = $result['message'] ?? null;
    if (!is_string($message) || $message === '' || strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw new RuntimeException('O MCP Vintém não confirmou o resultado da operação.');
    }
    return ['text' => $message, 'tokenEditor' => $result['token_editor'] ?? null];
}
