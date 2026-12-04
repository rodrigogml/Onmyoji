<?php

declare(strict_types=1);

$cloudflareResults ??= [];
$cloudflareRevision = $cloudflareState['revision'] ?? '';
$cloudflareError = $cloudflareState['error'] ?? $cloudflareState['configuration_issue']['message'] ?? '';
$management = $cloudflareState['management'] ?? [];
$catalogRevision = isset($management['revision']) ? (string) $management['revision'] : '';
$daemonRunning = ($cloudflareState['daemon_running'] ?? false) === true;

$cloudflareForm = static function (string $action, string $revision) use ($csrf, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <input type="hidden" name="action" value="cloudflare:<?= $escape($action) ?>">
<?php };

$cloudflareStateLabel = static fn (string $state): string => match ($state) {
    'queued', 'pending' => 'Aguardando',
    'running' => 'Em andamento',
    'ok', 'ready', 'passed', 'success', 'succeeded', 'completed' => 'Concluído',
    'failed', 'error' => 'Falhou',
    'warning', 'warn' => 'Atenção',
    'blocked', 'missing', 'unavailable' => 'Pendente',
    'interrupted' => 'Interrompido',
    'cancelled', 'canceled' => 'Cancelado',
    default => $state,
};

$cloudflareOperations = static function (string $tab, array $actions) use (
    $cloudflareResults, $cloudflareRevision, $cloudflareForm, $cloudflareUrl, $portalOperationProgress, $escape
): void {
    $pending = array_filter(
        array_intersect_key($cloudflareResults, $actions),
        static fn (array $result): bool => isset($result['operation_id']) && in_array($result['state'] ?? '', ['queued', 'running'], true),
    );
    ?>
    <?php foreach (array_reverse($pending, true) as $action => $operation) : ?>
        <?php $portalOperationProgress($operation, $actions[$action]); ?>
        <form method="post" action="<?= $escape($cloudflareUrl($tab)) ?>" hidden data-portal-form data-portal-poll
              data-portal-notification-key="cloudflare:<?= $escape($action) ?>">
            <?php $cloudflareForm('operation_status', $cloudflareRevision); ?>
            <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
        </form>
    <?php endforeach; ?>
<?php };
