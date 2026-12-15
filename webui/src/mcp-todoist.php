<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Executa a operação no runtime que administra os perfis e resolve o KeePass. */
function mcpTodoistCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['create', 'edit', 'enable', 'test'], true) ? 110 : 25;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.todoist.web', 'do Todoist',
        $action, $timeout, $input, sensitiveFields: ['token']);
}

/** Encaminha os campos permitidos da operação, com a revisão observada pelo usuário. */
function submitMcpTodoist(string $root, array $instance, string $action, #[SensitiveParameter] array $form): array
{
    $reference = ['credential_profile', 'credential_entry_path', 'credential_field', 'customize_credential_entry_path'];
    $fields = match ($action) {
        'create', 'edit' => [...$reference, 'description', 'token', 'token_ticket', 'replace_token'],
        'inspect' => [...$reference, 'editor_action'],
        'remove' => ['confirm'],
        'test', 'enable', 'disable' => [],
        default => throw new RuntimeException('Operação do MCP Todoist inválida.', 400),
    };
    $input = [];
    foreach (array_intersect_key($form, array_fill_keys(['name', 'revision', ...$fields], true)) as $key => $value) {
        if (!is_string($value) || strlen($value) > 2048 || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do perfil Todoist inválidos.', 400);
        }
        $input[$key] = trim($value);
    }
    if (!in_array($action, ['test', 'inspect'], true)) {
        ignore_user_abort(true);
    }
    return mcpTodoistCall($root, $instance, $action, $input);
}
