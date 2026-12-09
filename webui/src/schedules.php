<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Consulta a página pedida e carrega ocorrências somente para o item selecionado. */
function readSchedules(string $root, array $instance, array $query): array
{
    $page = filter_var($query['schedules_page'] ?? 1, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1, 'max_range' => 100000]]) ?: 1;
    $id = $query['schedule'] ?? null;
    if (!is_string($id) || preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z/', $id) !== 1) {
        $id = null;
    }
    $context = ['page' => $page, 'id' => $id];
    try {
        return $context + webPythonOperation($root, $instance, 'onmyoji_daemon.task_scheduler.web', 'de agendamentos', 'inspect',
            14, ['page' => $page, 'id' => $id]);
    } catch (RuntimeException) {
        return $context + ['error' => 'Não foi possível consultar os agendamentos.'];
    }
}
