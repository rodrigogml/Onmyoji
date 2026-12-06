<?php

declare(strict_types=1);

$daemonStateLabels = ['running' => 'Em execução', 'degraded' => 'Com falhas', 'stopped' => 'Parado',
    'unresponsive' => 'Sem resposta confirmada', 'not_installed' => 'Não instalado'];
$daemonStateLabel = $daemonStateLabels[$daemon['state'] ?? ''] ?? 'Indisponível';
$daemonServiceLabels = ['telegram' => 'Gateway Telegram', 'gateway' => 'Gateway HTTP', 'mini-apps' => 'Mini Apps',
    'callbacks' => 'Callbacks', 'btg-payments-monitor' => 'Monitor de pagamentos BTG', 'cloudflare-tunnel' => 'Cloudflare Tunnel',
    'cloudflare-management' => 'Gestão Cloudflare', 'task-scheduler' => 'Agendador'];
?>
<div data-daemon-controls data-daemon-csrf="<?= $escape($csrf) ?>">
<dl class="summary-grid" aria-label="Resumo do daemon">
    <?php $renderKpiCard('activity', 'Supervisor', $daemonStateLabel, id: 'daemon-state-kpi'); ?>
    <?php $renderKpiCard('server', 'Modo', ($daemon['mode'] ?? '') === 'service' ? 'Serviço' : ($daemon === null ? 'Indisponível' : 'Processo'), id: 'daemon-mode-kpi'); ?>
    <?php $renderKpiCard('clock', 'Tempo ativo', isset($daemon['uptime']) ? (string) intdiv($daemon['uptime'], 60) . ' min' : 'Indisponível', id: 'daemon-uptime-kpi'); ?>
</dl>
<div class="workspace-panels">
<?php $renderContentPanel('daemon-runtime', 'server', 'Estado atual', static function () use ($daemon, $daemonError, $daemonJob, $escape, $icon): void { ?>
    <dl class="detail-list detail-list-plain">
        <div class="detail-row"><dt>Versão em execução</dt><dd data-daemon-field="version"><?= $escape($daemon['version'] ?? 'Indisponível') ?></dd></div>
        <div class="detail-row"><dt>Versão instalada</dt><dd data-daemon-field="installed_version"><?= $escape($daemon['installed_version'] ?? 'Indisponível') ?></dd></div>
        <div class="detail-row"><dt>Controle local</dt><dd data-daemon-field="reachable"><?= !empty($daemon['reachable']) ? 'Respondendo' : 'Sem resposta confirmada' ?></dd></div>
        <div class="detail-row"><dt>Serviço no sistema</dt><dd data-daemon-field="service_active"><?= ($daemon['mode'] ?? '') !== 'service' ? 'Não utilizado' : (!empty($daemon['service_active']) ? 'Ativo' : 'Inativo ou indisponível') ?></dd></div>
        <div class="detail-row"><dt>Configuração e versão</dt><dd data-daemon-field="restart_pending"><?= $daemon === null || empty($daemon['reachable']) ? 'Sem confirmação' : (!empty($daemon['restart_pending']) ? 'Reinício pendente' : 'Carregadas') ?></dd></div>
    </dl>
    <details class="daemon-execution-details"><summary>Detalhes da execução</summary>
        <dl class="detail-list detail-list-plain">
            <div class="detail-row"><dt>Início</dt><dd data-daemon-field="started_at"><?= isset($daemon['started_at']) ? $escape(gmdate('d/m/Y H:i:s', $daemon['started_at']) . ' UTC') : 'Indisponível' ?></dd></div>
            <div class="detail-row"><dt>PID</dt><dd data-daemon-field="pid"><?= $escape($daemon['pid'] ?? 'Indisponível') ?></dd></div>
            <div class="detail-row"><dt>Vínculo com o serviço</dt><dd data-daemon-field="linked"><?= ($daemon['mode'] ?? '') !== 'service' ? 'Não utilizado' : (!empty($daemon['linked']) ? 'Confirmado' : 'Sem confirmação') ?></dd></div>
        </dl>
    </details>
    <div class="form-fields">
        <p data-daemon-status role="status"><?= $escape($daemonError ?? 'O estado é atualizado automaticamente enquanto esta página estiver aberta.') ?></p>
        <p data-daemon-block role="status" hidden></p>
    </div>
    <div class="form-footer">
        <button type="button" class="primary-button secondary-button" data-daemon-refresh data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Atualizar estado</button>
        <button type="button" class="primary-button secondary-button" data-daemon-open="stop" aria-haspopup="dialog" aria-controls="daemon-confirm"<?= empty($daemon['active']) ? ' hidden' : '' ?> disabled>Parar</button>
        <button type="button" class="primary-button" data-daemon-open="restart" aria-haspopup="dialog" aria-controls="daemon-confirm"<?= empty($daemon['active']) ? ' hidden' : '' ?> disabled data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Reiniciar</button>
        <button type="button" class="primary-button" data-daemon-open="start" aria-haspopup="dialog" aria-controls="daemon-confirm"<?= !empty($daemon['active']) ? ' hidden' : '' ?> disabled data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Iniciar</button>
    </div>
<?php }); ?>
<?php $renderContentPanel('daemon-services', 'layers', 'Serviços internos', static function () use ($daemon, $escape, $renderDataTable, $daemonServiceLabels): void { ?>
    <?php $renderDataTable(['Serviço', 'Estado'], static function () use ($daemon, $escape, $daemonServiceLabels): void { ?>
        <?php foreach ($daemon['services'] ?? [] as $service) : ?>
            <tr><th scope="row"><?= $escape($daemonServiceLabels[$service['name']] ?? $service['name']) ?></th><td><?= $escape(!$service['enabled'] ? 'Desabilitado' : ['running' => 'Em execução', 'starting' => 'Iniciando', 'stopping' => 'Parando', 'stopped' => 'Parado', 'failed' => 'Falha'][$service['state']]) ?></td></tr>
        <?php endforeach; ?>
    <?php }, headingId: 'daemon-services-title'); ?>
    <p class="form-fields" data-daemon-services-empty<?= !empty($daemon['services']) ? ' hidden' : '' ?>>Não foi possível confirmar os serviços internos.</p>
<?php }); ?>
<?php $renderContentPanel('daemon-operation', 'activity', 'Última operação', static function () use ($daemonJob, $escape): void { ?>
    <div class="form-fields" role="status" data-daemon-job-status><?= $escape($daemonJob['message'] ?? 'Nenhuma operação registrada pelo painel.') ?></div>
    <dl class="detail-list detail-list-plain">
        <div class="detail-row"><dt>Ação</dt><dd data-daemon-job-action>—</dd></div>
        <div class="detail-row"><dt>Resultado</dt><dd data-daemon-job-result>—</dd></div>
        <div class="detail-row"><dt>Solicitada em</dt><dd data-daemon-job-time>—</dd></div>
    </dl>
<?php }); ?>
</div>
<dialog id="daemon-confirm" data-portal-dialog aria-labelledby="daemon-confirm-title">
    <header class="panel-header"><?= $icon('server') ?><h2 id="daemon-confirm-title">Controlar daemon</h2></header>
    <div class="portal-dialog-body"><p data-daemon-confirm-message></p><p>Conversas e serviços em execução podem ser interrompidos. O acesso ao painel pode cair se depender do gateway ou túnel do daemon. A operação continuará no servidor.</p><p data-daemon-confirm-error role="alert" hidden></p></div>
    <form method="dialog" class="form-footer">
        <button type="submit" class="primary-button secondary-button" value="cancel" autofocus>Cancelar</button>
        <button type="button" class="primary-button" data-daemon-confirm data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Confirmar</button>
    </form>
</dialog>
<noscript><p class="form-fields">Ative o JavaScript para consultar e controlar o daemon por esta página. O setup continua disponível.</p></noscript>
</div>
