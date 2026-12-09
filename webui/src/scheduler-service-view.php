<?php

declare(strict_types=1);

$serviceUrl = $sectionUrl('agendamentos') . '&schedules_tab=service';
$serviceState = $scheduler['state'];
$labels = ['running' => 'Em execução', 'starting' => 'Iniciando', 'stopped' => 'Parado',
    'stopping' => 'Parando', 'failed' => 'Falhou', 'unavailable' => 'Indisponível'];
$controls = match ($serviceState) {
    'running' => ['stop' => 'Parar', 'restart' => 'Reiniciar'],
    'stopped', 'failed' => ['start' => 'Iniciar'],
    default => [],
};
if ($controls !== []) {
    $controls += $scheduler['enabled'] ? ['disable' => 'Desativar início automático'] : ['enable' => 'Ativar início automático'];
}
$confirmation = [
    'stop' => 'Checagens em andamento podem ser interrompidas. Se o início automático estiver ativo, o agendador volta na próxima inicialização do daemon.',
    'restart' => 'Checagens em andamento podem ser interrompidas durante o reinício do agendador.',
    'disable' => 'O agendador será parado e não iniciará junto com o daemon até você ativar o início automático novamente.',
];
$form = static function (string $action, string $label, bool $cancel = false) use ($escape, $serviceUrl, $csrf): void { ?>
    <form method="post" action="<?= $escape($serviceUrl) ?>" data-portal-form data-portal-pending="Aguardando resposta do daemon…"<?= $cancel ? ' class="form-footer" data-portal-refresh-dialog' : '' ?>>
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="scheduler">
        <input type="hidden" name="action" value="scheduler:<?= $escape($action) ?>">
        <?php if ($cancel) : ?><button type="button" class="primary-button secondary-button" data-portal-close-dialog autofocus>Cancelar</button><?php endif; ?>
        <button type="submit" class="primary-button<?= in_array($action, ['enable', 'disable_email_events'], true) ? ' secondary-button' : '' ?>"><?= $escape($label) ?></button>
    </form>
<?php };

$renderContentPanel('scheduler-service', 'daemon', 'Serviço do agendador', static function () use (
    $scheduler, $serviceState, $serviceUrl, $labels, $controls, $confirmation, $escape, $icon, $form
): void { ?>
    <dl class="detail-list detail-list-plain">
        <div class="detail-row"><dt>Estado</dt><dd><?= $escape($labels[$serviceState] ?? 'Indisponível') ?></dd></div>
        <div class="detail-row"><dt>Início com o daemon</dt><dd><?= isset($scheduler['enabled']) ? ($scheduler['enabled'] ? 'Ativado' : 'Desativado') : 'Indisponível' ?></dd></div>
        <?php if (isset($scheduler['active'], $scheduler['capacity'])) : ?>
            <div class="detail-row"><dt>Execuções em andamento</dt><dd><?= $escape($scheduler['active'] === 0 ? 'Nenhuma no momento' : $scheduler['active']) ?></dd></div>
            <div class="detail-row"><dt>Limite de execuções simultâneas</dt><dd><?= $escape($scheduler['capacity']) ?></dd></div>
        <?php endif; ?>
    </dl>
    <?php if ($scheduler['diagnostic'] !== null) : ?><p class="scheduler-note" role="status"><?= $escape($scheduler['diagnostic']) ?></p><?php endif; ?>
    <?php if ($serviceState === 'failed') : ?><p class="scheduler-note">Log local <code>state/daemon/runtime/logs/task-scheduler.log</code></p><?php endif; ?>
    <div class="form-footer scheduler-controls">
        <a class="primary-button secondary-button" href="<?= $escape($serviceUrl) ?>">Atualizar estado</a>
        <?php foreach ($controls as $action => $label) : ?>
            <?php if (isset($confirmation[$action])) : ?>
                <button type="button" class="primary-button secondary-button" data-portal-show-dialog="scheduler-<?= $escape($action) ?>"
                        aria-haspopup="dialog" aria-controls="scheduler-<?= $escape($action) ?>"><?= $escape($label) ?></button>
            <?php else : $form($action, $label); endif; ?>
        <?php endforeach; ?>
    </div>
    <?php foreach (array_intersect_key($controls, $confirmation) as $action => $label) : ?>
        <dialog id="scheduler-<?= $escape($action) ?>" data-portal-dialog aria-labelledby="scheduler-<?= $escape($action) ?>-title">
            <header class="panel-header"><?= $icon('daemon') ?><h2 id="scheduler-<?= $escape($action) ?>-title"><?= $escape($label) ?></h2></header>
            <div class="portal-dialog-body"><p><?= $escape($confirmation[$action]) ?></p></div>
            <?php $form($action, 'Confirmar', true); ?>
        </dialog>
    <?php endforeach; ?>
<?php });

$renderContentPanel('scheduler-email-events', 'mail', 'Ingresso de eventos de e-mail', static function () use ($scheduler, $form): void {
    $enabled = $scheduler['ingress_enabled'] ?? null; ?>
    <dl class="detail-list detail-list-plain">
        <div class="detail-row"><dt>Estado</dt><dd><?= match ($enabled) {
            true => 'Habilitado', false => 'Desabilitado', default => 'Indisponível',
        } ?></dd></div>
    </dl>
    <p class="scheduler-note">O Gateway encaminha ao Codex os e-mails das contas com checagem ativa que passam pelo filtro configurado.</p>
    <?php if ($enabled !== null) : ?>
        <div class="form-footer scheduler-controls">
            <?php $form($enabled ? 'disable_email_events' : 'enable_email_events', $enabled ? 'Desabilitar ingresso' : 'Habilitar ingresso'); ?>
        </div>
    <?php endif; ?>
<?php });
