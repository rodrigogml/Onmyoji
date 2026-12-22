<?php

declare(strict_types=1);

/** Consulta ou controla uma sessão do perfil, sempre após a autenticação e a verificação CSRF do portal. */
function submitMcpOAuth(string $root, array $instance, string $section, string $action, array $form): array
{
    $fields = match ($action) {
        'active' => [],
        'start' => ['confirm', 'callback_url'],
        'status' => ['session_id'],
        'cancel' => ['confirm', 'session_id'],
        default => throw new RuntimeException('Operação OAuth inválida.'),
    };
    $input = [];
    foreach (['name', 'revision', ...$fields] as $field) {
        $value = $form[$field] ?? null;
        if (!is_string($value) || strlen($value) > 512 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
            throw new RuntimeException('Dados da autorização inválidos.');
        }
        $input[$field] = $value;
    }
    $operation = substr($section, 4) . ':' . $action;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.web_oauth', 'de autorização OAuth',
        $operation, in_array($action, ['start', 'cancel'], true) ? 210 : 15, $input);
}
