<?php

declare(strict_types=1);

$page = $schedules['page'];
$detail = $schedules['selected'] ?? null;
$scheduleUrl = static fn (int $page, ?string $id = null): string => $sectionUrl('agendamentos')
    . ($page > 1 ? '&schedules_page=' . $page : '') . ($id !== null ? '&schedule=' . rawurlencode($id) : '');
$states = [
    'enabled' => 'Ativo', 'disabled' => 'Desativado', 'invalid' => 'Configuração inválida',
    'pending' => 'Pendente', 'not_started' => 'Não iniciada', 'reserved' => 'Na fila', 'running' => 'Em execução',
    'completed' => 'Concluída', 'failed' => 'Falhou', 'uncertain' => 'Incerta', 'resolved' => 'Resolvida',
    'discarded' => 'Descartada', 'stopped' => 'Parado', 'starting' => 'Iniciando', 'stopping' => 'Parando',
    'unavailable' => 'Indisponível', 'confirmed' => 'Confirmada', 'suppressed' => 'Sem notificação',
    'filtered' => 'Bloqueado pelo filtro', 'accepted' => 'Aceito pelo Gateway', 'retryable' => 'Aguardando nova tentativa',
    'acceptance_uncertain' => 'Aceite incerto', 'baseline' => 'Linha de base', 'submitting' => 'Enviando ao Gateway',
];
$state = static fn (?string $value): string => $states[$value] ?? ($value ?? '—');
$date = static function (?string $value) use ($escape): string {
    if (!$value) {
        return '—';
    }
    $serverTime = (new DateTimeImmutable($value))->setTimezone(new DateTimeZone(date_default_timezone_get()));
    return '<time data-schedule-time datetime="' . $escape($serverTime->format(DATE_ATOM)) . '">'
        . $escape($serverTime->format('d/m/Y H:i:s')) . '</time>';
};
$frequency = static function (array $rule): string {
    if (($rule['type'] ?? null) === 'interval') {
        $seconds = $rule['every_seconds'];
        return $seconds % 3600 === 0 ? 'A cada ' . intdiv($seconds, 3600) . ' h'
            : ($seconds % 60 === 0 ? 'A cada ' . intdiv($seconds, 60) . ' min' : "A cada $seconds s");
    }
    return match ($rule['type'] ?? null) {
        'cron' => $rule['expression'] . ' · ' . $rule['timezone'],
        default => '—',
    };
};
$cell = static function (string $label, ?string $value, ?callable $format = null) use ($escape): void { ?>
    <td role="cell"><span class="schedule-cell-label" aria-hidden="true"><?= $escape($label) ?></span><span><?= $format ? $format($value) : $escape($value) ?></span></td>
<?php };
$checkNow = static function (array $item) use ($schedules, $scheduleUrl, $page, $detail, $csrf, $escape): void {
    $ready = $schedules['service'] === 'running' && in_array($item['status'], ['enabled', 'reserved', 'running'], true); ?>
    <form class="schedule-check-now" method="post" action="<?= $escape($scheduleUrl($page, $detail['id'] ?? null)) ?>"
          data-portal-form data-portal-pending="Solicitando checagem…">
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="scheduler">
        <input type="hidden" name="action" value="scheduler:check_email_now">
        <input type="hidden" name="schedule_id" value="<?= $escape($item['id']) ?>">
        <button class="primary-button secondary-button" type="submit"
                aria-label="<?= $escape('Checar Agora · ' . $item['description']) ?>"<?= $ready ? '' : ' disabled' ?>>Checar Agora</button>
    </form>
<?php };

$renderContentPanel('schedules', 'schedule', 'Agendamentos', static function () use (
    $schedules, $page, $scheduleUrl, $detail, $state, $date, $frequency, $renderDataTable, $escape, $icon, $cell, $checkNow
): void { ?>
    <div class="schedule-toolbar">
        <?php if (isset($schedules['error'])) : ?>
            <p class="cloudflare-help" role="alert"><?= $escape($schedules['error']) ?></p>
        <?php else : ?>
            <p class="cloudflare-help">
                Agendador <strong><?= $escape($state($schedules['service'])) ?></strong>
                <?php if ($schedules['ingress_enabled'] === false) : ?> · Ingresso de eventos de e-mail desabilitado<?php endif; ?>
            </p>
        <?php endif; ?>
        <a class="primary-button secondary-button" href="<?= $escape($scheduleUrl($page, $schedules['id'])) ?>">Atualizar</a>
    </div>
    <?php if (isset($schedules['error'])) {
        return;
    }
    if ($schedules['items'] === []) : ?>
        <p class="cloudflare-help"><?= $schedules['total'] === 0 ? 'Nenhum agendamento cadastrado.' : 'Nenhum agendamento nesta página.' ?></p>
    <?php else : ?>
        <?php $renderDataTable(['Agendamento', 'Origem', 'Frequência', 'Estado', 'Próxima execução', 'Último resultado'],
            static function () use ($schedules, $page, $scheduleUrl, $detail, $state, $date, $frequency, $escape, $icon, $cell, $checkNow): void {
                foreach ($schedules['items'] as $item) {
                    [$origin, $symbol] = match ($item['origin']) {
                        'email' => ['MCP E-mail', 'mail'], 'script' => ['Script', 'code'], 'event' => ['Evento do agente', 'activity'],
                        default => ['—', null],
                    };
                    $status = $item['status'] === 'enabled' && $schedules['service'] !== 'running'
                        ? 'Agendador ' . strtolower($state($schedules['service'])) : $state($item['status']);
                    $last = match (true) {
                        !$schedules['history_available'] => 'Histórico indisponível',
                        $item['last_result'] !== null => $state($item['last_result']),
                        in_array($item['status'], ['reserved', 'running'], true) => 'Aguardando resultado',
                        default => 'Sem execuções registradas',
                    }; ?>
                    <tr role="row">
                        <th scope="row" role="rowheader">
                            <a href="<?= $escape($scheduleUrl($page, $item['id'])) ?>"<?= ($detail['id'] ?? null) === $item['id'] ? ' aria-current="true"' : '' ?>><?= $escape($item['description']) ?></a>
                            <?php if ($item['origin'] === 'email') { $checkNow($item); } ?>
                        </th>
                        <td role="cell"><span class="schedule-cell-label" aria-hidden="true">Origem</span><span class="schedule-origin"><?php if ($symbol !== null) : ?><?= $icon($symbol) ?><?php endif; ?><?= $escape($origin) ?></span></td>
                        <?php if (($item['time']['type'] ?? null) === 'once') : ?>
                            <?php $cell('Frequência', $item['time']['at'], static fn ($instant) => 'Uma vez · ' . $date($instant)); ?>
                        <?php else : $cell('Frequência', $frequency($item['time'])); endif; ?>
                        <?php $cell('Estado', $status); ?>
                        <?php $cell('Próxima execução', $item['next_run_at'], $date); ?>
                        <?php $cell('Último resultado', $last); ?>
                    </tr>
                <?php }
            }, headingId: 'schedules-title', frameClasses: 'schedule-table-frame', mobileCards: true); ?>
    <?php endif; ?>
    <?php if ($page > 1 || $schedules['total'] > $page * $schedules['limit']) : ?>
        <nav class="form-footer schedule-pages" aria-label="Páginas de agendamentos">
            <?php if ($page > 1) : ?><a href="<?= $escape($scheduleUrl($page - 1)) ?>">Anterior</a><?php endif; ?>
            <span>Página <?= $page ?></span>
            <?php if ($schedules['total'] > $page * $schedules['limit']) : ?><a href="<?= $escape($scheduleUrl($page + 1)) ?>">Próxima</a><?php endif; ?>
        </nav>
    <?php endif; ?>
    <?php if ($schedules['selection_missing']) : ?>
        <p class="cloudflare-help" role="status">O agendamento selecionado já não está no catálogo.</p>
    <?php endif; ?>
<?php }, classes: 'schedule-panel');

if ($detail !== null) {
    $renderContentPanel('schedule-history', 'clock', 'Últimas execuções', static function () use (
        $detail, $state, $date, $renderDataTable, $escape, $scheduleUrl, $page, $cell
    ): void { ?>
        <div class="schedule-toolbar">
            <div><strong><?= $escape($detail['description']) ?></strong><code class="catalog-row-detail"><?= $escape($detail['id']) ?></code></div>
            <a href="<?= $escape($scheduleUrl($page)) ?>">Fechar histórico</a>
        </div>
        <?php if ($detail['diagnosis']) : ?><p class="cloudflare-help">Diagnóstico da configuração <code><?= $escape($detail['diagnosis']) ?></code></p><?php endif; ?>
        <?php if ($detail['runs'] === null) : ?>
            <p class="cloudflare-help">Histórico indisponível.</p>
        <?php elseif ($detail['runs'] === []) : ?>
            <p class="cloudflare-help">Sem execuções registradas para este agendamento.</p>
        <?php else : ?>
            <?php $renderDataTable(['Horário previsto', 'Início', 'Duração', 'Resultado'],
                static function () use ($detail, $state, $date, $escape, $cell): void {
                    foreach ($detail['runs'] as $run) {
                        $summary = $run['summary'];
                        $counts = ['new' => 'novas', 'processed' => 'avaliadas', 'baseline' => 'na linha de base'];
                        $totals = ['filtered' => 'filtradas', 'accepted' => 'aceitas pelo Gateway', 'retryable' => 'aguardando nova tentativa', 'acceptance_uncertain' => 'com aceite incerto'];
                        $describe = static function (array $labels) use ($summary): string {
                            $parts = [];
                            foreach (array_intersect_key($labels, $summary) as $key => $label) {
                                $parts[] = $summary[$key] . ' ' . $label;
                            }
                            return implode(' · ', $parts);
                        };
                        $runCounts = $describe($counts);
                        $accountTotals = $describe($totals);
                        $retentionTotals = $describe(['retention_waiting' => 'aguardando', 'retention_protected' => 'protegidas',
                            'retention_removed' => 'removidas', 'retention_source_missing' => 'já ausentes da origem']);
                        $reason = $run['reason'] ?? ($summary['diagnosis'] ?? null); ?>
                        <tr role="row">
                            <th scope="row" role="rowheader"><span class="schedule-cell-label" aria-hidden="true">Horário previsto</span><?= $date($run['scheduled_at']) ?></th>
                            <?php $cell('Início', $run['started_at'], $date); ?>
                            <?php $cell('Duração', $run['duration'] === null ? '—' : str_replace('.', ',', (string) $run['duration']) . ' s'); ?>
                            <td role="cell"><span class="schedule-cell-label" aria-hidden="true">Resultado</span><div><?= $escape($state($run['status'])) ?>
                                <?php if ($run['manual']) : ?><small class="catalog-row-detail">Checagem manual</small><?php endif; ?>
                                <?php if ($reason) : ?><code class="catalog-row-detail"><?= $escape($reason) ?></code><?php endif; ?>
                                <?php if ($runCounts !== '') : ?><small class="catalog-row-detail">Na checagem · <?= $escape($runCounts) ?></small><?php endif; ?>
                                <?php if ($accountTotals !== '') : ?><small class="catalog-row-detail">Totais da conta · <?= $escape($accountTotals) ?></small><?php endif; ?>
                                <?php if ($retentionTotals !== '') : ?><small class="catalog-row-detail">Retenção da conta · <?= $escape($retentionTotals) ?></small><?php endif; ?>
                                <?php if (isset($summary['execution'])) : ?><small class="catalog-row-detail">Codex · <?= $escape($state($summary['execution'])) ?></small><?php endif; ?>
                                <?php if (isset($summary['delivery'])) : ?><small class="catalog-row-detail">Entrega · <?= $escape($state($summary['delivery'])) ?></small><?php endif; ?>
                                <?php if (isset($summary['exit_code'])) : ?><small class="catalog-row-detail">Código de saída <?= $escape((string) $summary['exit_code']) ?></small><?php endif; ?>
                            </div></td>
                        </tr>
                    <?php }
                }, headingId: 'schedule-history-title', frameClasses: 'schedule-table-frame', mobileCards: true); ?>
        <?php endif; ?>
        <?php if (array_key_exists('email_events', $detail)) : ?>
            <h3 id="schedule-email-events-title" class="schedule-subheading">Eventos recentes da conta</h3>
            <?php if (!$detail['email_events']) : ?>
                <p class="cloudflare-help"><?= $detail['email_events'] === null ? 'Diagnóstico de e-mail indisponível.' : 'Sem eventos de e-mail registrados.' ?></p>
            <?php else : ?>
                <?php $renderDataTable(['Evento', 'Monitor', 'Codex', 'Entrega'], static function () use ($detail, $state, $escape, $cell): void {
                    foreach ($detail['email_events'] as $event) { ?>
                        <tr role="row">
                            <th scope="row" role="rowheader"><span class="schedule-cell-label" aria-hidden="true">Evento</span><code><?= $escape($event['id']) ?></code></th>
                            <td role="cell"><span class="schedule-cell-label" aria-hidden="true">Monitor</span><div><?= $escape($state($event['status'])) ?>
                                <?php if ($event['reason']) : ?><code class="catalog-row-detail"><?= $escape($event['reason']) ?></code><?php endif; ?>
                            </div></td>
                            <?php $cell('Codex', $state($event['gateway']['execution'] ?? null)); ?>
                            <td role="cell"><span class="schedule-cell-label" aria-hidden="true">Entrega</span><div><?= $escape($state($event['gateway']['delivery'] ?? null)) ?>
                                <?php if ($event['gateway']['reason'] ?? null) : ?><code class="catalog-row-detail"><?= $escape($event['gateway']['reason']) ?></code><?php endif; ?>
                            </div></td>
                        </tr>
                    <?php }
                }, headingId: 'schedule-email-events-title', frameClasses: 'schedule-table-frame', mobileCards: true); ?>
            <?php endif; ?>
        <?php endif; ?>
    <?php }, classes: 'schedule-panel');
}
