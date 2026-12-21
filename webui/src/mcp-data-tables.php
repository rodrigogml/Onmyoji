<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function mcpDataTablesCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = in_array($action, ['validate', 'apply'], true) ? 120 : 25;
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.data_tables.web',
        'de Tabelas de dados', $action, $timeout, $input, maxOutputBytes: 1048576);
}

/** Envia apenas a seleção e as revisões. O Python reconstitui o plano pelas fontes da skill. */
function submitMcpDataTables(string $root, array $instance, string $action, array $form): string
{
    $fields = match ($action) {
        'authoring' => ['enabled'],
        'enable', 'disable', 'validate' => ['schema', 'plan_revision'],
        'apply' => ['schema', 'plan_revision', 'confirm'],
        default => throw new RuntimeException('Operação de Tabelas de dados inválida.', 400),
    };
    $input = [];
    foreach (['revision', ...$fields] as $key) {
        $value = $form[$key] ?? '';
        if (!is_string($value) || strlen($value) > 128 || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do formulário de Tabelas de dados inválidos.', 400);
        }
        $input[$key] = $value;
    }
    if ($action !== 'validate') {
        ignore_user_abort(true);
    }
    return mcpDataTablesCall($root, $instance, $action, $input)['message'];
}
