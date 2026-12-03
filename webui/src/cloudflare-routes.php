<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$zonesByAlias = array_column($management['zones'] ?? [], null, 'alias');
$hostnames = $management['hostnames'] ?? [];
$origins = $management['origins'] ?? [];
$originsByAlias = array_column($origins, null, 'alias');
$catalogTunnels = $management['tunnels'] ?? [];
$tunnels = array_filter($catalogTunnels, static fn (array $record): bool => !isset($record['destination_type']));
$registeredTunnels = array_filter($catalogTunnels, static fn (array $record): bool => isset($record['destination_type']));
$requiresTunnelActivationConfirmation = static fn (array $tunnel): bool => ($tunnel['active'] ?? $tunnel['enabled'] ?? false) !== true
    && empty($tunnel['delete_pending']) && (empty($tunnel['tunnel_id']) || !empty($tunnel['configuration_pending']));
$tunnelsByAlias = array_column($tunnels, null, 'alias');
$routes = $management['routes'] ?? [];
$boundOrigins = array_column($routes, 'origin');
$boundHostnames = array_column($routes, 'hostname');
$gatewayHostname = $management['gateway']['hostname'] ?? $cloudflareState['settings']['hostname'] ?? '';
$routeUrl = $cloudflareUrl('tuneis');
$instanceName = $instance['name'] ?? 'Shikigami';
$canRegisterTunnel = $catalogRevision !== '' && $zonesByAlias !== [];
$routePreview = $cloudflareResults['preview_route']['result'] ?? [];
$remoteTunnels = $cloudflareResults['list_tunnels']['result'] ?? null;
$lastRouteChange = $cloudflareResults['apply_route'] ?? [];
$rollbackRoute = match ($lastRouteChange['state'] ?? '') {
    'succeeded' => $lastRouteChange['result']['preview_id'] ?? '',
    'failed', 'interrupted' => $lastRouteChange['requested_preview_id'] ?? '',
    default => '',
};
$lastRestoredPreview = $cloudflareResults['rollback_route']['result']['preview_id'] ?? '';
$routePreviewId = $routePreview['preview_id'] ?? '';
if (($lastRouteChange['result']['preview_id'] ?? null) === $routePreviewId && $rollbackRoute !== '') {
    $routePreview = [];
}
$availableHostnames = array_filter($hostnames, static fn (array $item): bool => $item['hostname'] !== $gatewayHostname
    && !in_array($item['hostname'], $boundHostnames, true));

$renderOriginField = static function (array $record = []) use ($origins, $escape): void { ?>
    <label class="cloudflare-field">
        <span>Origem</span>
        <select name="origin" required>
            <option value="" disabled<?= empty($record['origin']) ? ' selected' : '' ?>>Selecione uma origem</option>
            <?php foreach ($origins as $origin) : ?>
                <option value="<?= $escape($origin['alias']) ?>"<?= ($record['origin'] ?? '') === $origin['alias'] ? ' selected' : '' ?>>
                    <?= $escape($origin['alias'] . ' · ' . $origin['url']) ?>
                </option>
            <?php endforeach; ?>
        </select>
    </label>
<?php };

$renderTunnelForm = static function (array $record) use (
    $routeUrl, $catalogRevision, $accounts, $cloudflareForm, $escape
): void {
    $alias = $record['alias'];
    ?>
    <form class="cloudflare-action-form" id="cloudflare-tunnel-form-edit-<?= $escape(rawurlencode($alias)) ?>"
          method="post" action="<?= $escape($routeUrl) ?>" data-portal-form data-portal-refresh-dialog>
        <?php $cloudflareForm('save_tunnel', $catalogRevision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="cloudflare-field">
                <span>Alias</span>
                <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                <input value="<?= $escape($alias) ?>" disabled>
            </label>
            <label class="cloudflare-field">
                <span>Conta</span>
                <select name="account" required>
                    <option value="" disabled<?= empty($record['account']) ? ' selected' : '' ?>>Selecione uma conta</option>
                    <?php foreach ($accounts as $account) : ?>
                        <option value="<?= $escape($account['alias']) ?>"<?= ($record['account'] ?? '') === $account['alias'] ? ' selected' : '' ?>><?= $escape($account['alias']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="cloudflare-field">
                <span>Nome do túnel</span>
                <input name="name" value="<?= $escape($record['name'] ?? '') ?>" required maxlength="100" autocomplete="off" spellcheck="false">
            </label>
            <label class="cloudflare-field">
                <span>Tunnel ID existente<?= empty($record['tunnel_id']) ? ' (opcional)' : '' ?></span>
                <input name="tunnel_id" value="<?= $escape($record['tunnel_id'] ?? '') ?>" maxlength="36" autocomplete="off" spellcheck="false">
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $catalogRevision !== '' && $accounts !== [] ? '' : ' disabled' ?>>Salvar túnel</button>
        </footer>
    </form>
<?php };

$renderOriginForm = static function (array $record = []) use ($routeUrl, $catalogRevision, $cloudflareForm, $escape): void {
    $alias = $record['alias'] ?? '';
    ?>
    <form class="cloudflare-action-form" id="cloudflare-origin-form-<?= $escape($alias === '' ? 'new' : 'edit-' . rawurlencode($alias)) ?>"
          method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
        <?php $cloudflareForm('save_origin', $catalogRevision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="cloudflare-field">
                <span>Alias</span>
                <?php if ($alias === '') : ?>
                    <input name="alias" required maxlength="64" autocomplete="off" spellcheck="false">
                <?php else : ?>
                    <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                    <input value="<?= $escape($alias) ?>" disabled>
                <?php endif; ?>
            </label>
            <label class="cloudflare-field">
                <span>URL da origem</span>
                <input type="url" name="url" value="<?= $escape($record['url'] ?? '') ?>" placeholder="http://127.0.0.1:8080" required maxlength="1024" autocomplete="off" spellcheck="false">
            </label>
            <p class="cloudflare-help">Indique um serviço HTTP ou HTTPS que o Akuma pode alcançar na máquina do conector.</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $catalogRevision !== '' ? '' : ' disabled' ?>>Salvar origem</button>
        </footer>
    </form>
<?php };

$connectorAction = static function (string $action, string $alias, string $label) use (
    $routeUrl, $catalogRevision, $cloudflareForm, $daemonRunning, $escape
): void { ?>
    <form method="post" action="<?= $escape($routeUrl) ?>" data-portal-form data-portal-refresh-dialog>
        <?php $cloudflareForm($action, $catalogRevision); ?>
        <input type="hidden" name="tunnel" value="<?= $escape($alias) ?>">
        <input type="hidden" name="confirm" value="1">
        <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>><?= $escape($label) ?></button>
    </form>
<?php }; ?>

<?php $registeredTunnelAction = static function (string $action, string $alias, bool $confirm = true) use (
    $catalogRevision, $cloudflareForm, $escape
): void { ?>
    <?php $cloudflareForm($action, $catalogRevision); ?>
    <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
    <?php if ($confirm) : ?><input type="hidden" name="confirm" value="1"><?php endif; ?>
<?php }; ?>

<?php $renderContentPanel('cloudflare-tunnels', 'server', 'Túneis e conectores', static function () use (
    $cloudflareOperations, $accounts, $catalogTunnels, $tunnels, $zonesByAlias, $renderCatalogTable,
    $escape, $icon, $instanceName, $canRegisterTunnel, $isCurrentTab, $catalogRevision, $routeUrl, $registeredTunnelAction,
    $requiresTunnelActivationConfirmation
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'start_connector' => 'Iniciando o conector…', 'stop_connector' => 'Parando o conector…',
        'restart_connector' => 'Reiniciando o conector…',
        'set_tunnel_active' => 'Atualizando a ativação do túnel…',
        'update_tunnel' => 'Salvando túnel…', 'delete_registered_tunnel' => 'Excluindo túnel…',
        ...($accounts === [] ? ['list_tunnels' => 'Consultando túneis na Cloudflare…'] : []),
    ]); ?>
    <?php if ($accounts === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta Cloudflare para adicionar túneis.</p></div>
    <?php elseif ($zonesByAlias === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre um domínio em Contas e Zonas para incluir um túnel.</p></div>
    <?php endif; ?>
    <?php foreach ($tunnels as $tunnel) : ?>
        <?php if (!empty($tunnel['restart_pending'])) : ?>
            <?php renderPortalMessage('warning', 'Reinicie o conector ' . $tunnel['name'] . ' para usar a seleção atual de cloudflared.', 'cloudflare-restart-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
        <?php endif; ?>
        <?php if (!empty($tunnel['last_error'])) : ?>
            <?php renderPortalMessage('error', $tunnel['name'] . ' · ' . $tunnel['last_error'], 'cloudflare-tunnel-error-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
        <?php endif; ?>
    <?php endforeach; ?>
    <?php
    $rows = array_map(static function (array $tunnel) use ($instanceName, $requiresTunnelActivationConfirmation): array {
        $registered = isset($tunnel['destination_type']);
        $active = ($tunnel['active'] ?? $tunnel['enabled'] ?? false) === true;
        $legacyStatus = match (true) {
            !empty($tunnel['connected']) => 'Conectado',
            !empty($tunnel['running']) => 'Conectando',
            empty($tunnel['tunnel_id']) => 'A criar',
            default => 'Parado',
        };
        $health = $tunnel['operational_state'] ?? (empty($tunnel['configuration_pending']) ? 'inactive' : 'pending');
        $healthLabel = match ($health) {
            'active' => 'Conectado',
            'degraded' => 'Conexão instável',
            'error' => 'Falha operacional',
            'pending' => !empty($tunnel['configuration_pending']) ? 'Aguardando validação' : 'Aguardando conexão',
            default => !empty($tunnel['configuration_pending']) ? 'Aguardando validação' : 'Conector parado',
        };
        $reference = match ($tunnel['destination_type'] ?? '') {
            'instance' => ($tunnel['origin_url'] ?? '') ?: $instanceName,
            'forward' => $tunnel['destination_url'],
            default => $tunnel['account'],
        };
        return [
            'id' => 'cloudflare-tunnel-record-' . rawurlencode($tunnel['alias']),
            'label' => $registered ? $tunnel['hostname'] : $tunnel['name'],
            'details' => [$reference],
            'legacy' => !$registered,
            'alias' => $tunnel['alias'],
            'active' => $active,
            'delete_pending' => !empty($tunnel['delete_pending']),
            'first_activation' => $registered && $requiresTunnelActivationConfirmation($tunnel),
            'health' => $health,
            'health_label' => $registered
                ? (!empty($tunnel['delete_pending']) ? 'Exclusão pendente' : $healthLabel)
                : $legacyStatus . (!empty($tunnel['restart_pending']) ? ' · Reinício pendente' : ''),
            'health_error' => $tunnel['operational_error'] ?? '',
        ];
    }, $catalogTunnels);
    $disabled = $catalogRevision === '' ? ' disabled' : '';
    $renderTunnelStatus = static function (array $row) use ($escape): void { ?>
        <span class="cloudflare-tunnel-health" data-cloudflare-tunnel-live-status="<?= $escape($row['alias']) ?>"
              data-tunnel-health="<?= $escape($row['legacy'] ? '' : $row['health']) ?>" aria-live="polite"
              <?php if ($row['health_error'] !== '') : ?>title="<?= $escape($row['health_error']) ?>"<?php endif; ?>>
            <?= $escape($row['health_label']) ?>
            <?php if ($row['health_error'] !== '') : ?>
                <span class="cloudflare-tunnel-health-detail"> · <?= $escape($row['health_error']) ?></span>
            <?php endif; ?>
        </span>
    <?php };
    $renderTunnelActions = static function (array $row) use ($registeredTunnelAction, $routeUrl, $escape, $icon, $disabled): void {
        $key = $escape(rawurlencode($row['alias']));
        ?>
        <?php if ($row['legacy']) : ?>
            <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-manage-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-manage-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-manage-tunnel-dialog-<?= $key ?>"
                    title="Gerenciar túnel" aria-label="Gerenciar túnel <?= $escape($row['label']) ?>"><?= $icon('sliders') ?></button>
        <?php else : ?>
            <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-edit-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-edit-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-edit-tunnel-dialog-<?= $key ?>"
                    title="Editar túnel" aria-label="Editar túnel <?= $escape($row['label']) ?>"<?= $row['delete_pending'] ? ' disabled' : $disabled ?>><?= $icon('edit') ?></button>
            <form method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
                <?php $registeredTunnelAction('test_registered_tunnel', $row['alias'], false); ?>
                <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-test-tunnel-<?= $key ?>" type="submit"
                        data-portal-open-dialog="cloudflare-registered-tunnel-diagnostic-dialog" data-portal-pending="Testando túnel…"
                        data-portal-busy-button aria-haspopup="dialog" aria-controls="cloudflare-registered-tunnel-diagnostic-dialog"
                        title="Testar túnel" aria-label="Testar túnel <?= $escape($row['label']) ?>"<?= $disabled ?>>
                    <span><?= $icon('test') ?></span>
                    <span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php
            $active = $row['active'];
            $confirmation = $row['first_activation'];
            ?>
            <?php if (!$confirmation) : ?>
                <form method="post" action="<?= $escape($routeUrl) ?>" id="cloudflare-tunnel-active-form-<?= $key ?>"
                      data-portal-form data-cloudflare-tunnel-active-form>
                    <?php $registeredTunnelAction('set_tunnel_active', $row['alias']); ?>
                    <input type="hidden" name="active" value="<?= $active ? '0' : '1' ?>">
            <?php endif; ?>
            <button class="primary-button secondary-button catalog-icon-button cloudflare-tunnel-switch" id="cloudflare-tunnel-active-<?= $key ?>"
                    type="<?= $confirmation ? 'button' : 'submit' ?>" role="switch" aria-checked="<?= $active ? 'true' : 'false' ?>"
                    aria-label="Ativação do túnel <?= $escape($row['label']) ?>" title="<?= $active ? 'Desativar túnel' : 'Ativar túnel' ?>"
                    data-portal-pending="<?= $active ? 'Desativando túnel…' : 'Ativando túnel…' ?>"
                    <?php if ($confirmation) : ?>aria-haspopup="dialog" aria-controls="cloudflare-activate-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-activate-tunnel-dialog-<?= $key ?>"<?php endif; ?><?= $row['delete_pending'] ? ' disabled' : $disabled ?>>
                <span class="cloudflare-tunnel-switch-track" aria-hidden="true"></span>
            </button>
            <?php if (!$confirmation) : ?></form><?php endif; ?>
            <button class="primary-button catalog-icon-button danger-button" id="cloudflare-delete-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-delete-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-delete-tunnel-dialog-<?= $key ?>"
                    title="Excluir túnel" aria-label="Excluir túnel <?= $escape($row['label']) ?>"<?= $disabled ?>><?= $icon('delete') ?></button>
        <?php endif; ?>
    <?php };
    $renderCatalogTable('cloudflare-tunnels-title', 'Hostname', $rows, $renderTunnelActions,
        tableId: 'cloudflare-tunnel-table', renderStatus: $renderTunnelStatus);
    ?>
    <footer class="form-footer catalog-footer">
        <button class="primary-button" id="cloudflare-include-tunnel" type="button" aria-haspopup="dialog"
                aria-controls="cloudflare-include-tunnel-dialog" data-cloudflare-open-dialog="cloudflare-include-tunnel-dialog"<?= $canRegisterTunnel ? '' : ' disabled' ?>>Incluir túnel</button>
    </footer>
<?php }, classes: 'cloudflare-panel catalog-panel cloudflare-tunnels-panel', fragment: true); ?>

<?php $renderRegisteredTunnelEditor = static function (array $record = []) use (
    $escape, $icon, $routeUrl, $cloudflareForm, $catalogRevision, $zonesByAlias, $instanceName, $canRegisterTunnel
): void {
    $alias = $record['alias'] ?? '';
    $editing = $alias !== '';
    $key = rawurlencode($alias);
    $dialogId = $editing ? 'cloudflare-edit-tunnel-dialog-' . $key : 'cloudflare-include-tunnel-dialog';
    $formId = $editing ? 'cloudflare-tunnel-edit-' . $key : 'cloudflare-tunnel-new';
    $urlFieldId = $editing ? 'cloudflare-tunnel-destination-url-' . $key : 'cloudflare-tunnel-destination-url';
    $zoneAlias = $record['zone'] ?? '';
    $hostname = $record['hostname'] ?? '';
    $hostnameLabel = $record['hostname_label'] ?? explode('.', $hostname, 2)[0];
    $forwards = ($record['destination_type'] ?? 'instance') === 'forward';
    $canSave = $canRegisterTunnel && empty($record['delete_pending']);
    ?>
<dialog class="cloudflare-dialog" id="<?= $escape($dialogId) ?>" data-portal-dialog data-cloudflare-tunnel-dialog
        aria-labelledby="<?= $escape($dialogId) ?>-title">
    <header class="panel-header">
        <?= $icon($editing ? 'edit' : 'server') ?>
        <h2 id="<?= $escape($dialogId) ?>-title"><?= $editing ? 'Editar túnel' : 'Incluir túnel' ?></h2>
    </header>
    <div class="portal-dialog-body">
        <form class="form-fields cloudflare-fields" id="<?= $escape($formId) ?>" method="post" action="<?= $escape($routeUrl) ?>"
              data-portal-form data-cloudflare-tunnel-form>
            <?php $cloudflareForm($editing ? 'update_tunnel' : 'register_tunnel', $catalogRevision); ?>
            <input type="hidden" name="confirm" value="1">
            <?php if ($editing) : ?><input type="hidden" name="alias" value="<?= $escape($alias) ?>"><?php endif; ?>
            <label class="form-field">
                <span>Hostname</span>
                <input type="text" name="hostname_label" required maxlength="63" pattern="[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?"
                       value="<?= $escape($hostnameLabel) ?>" placeholder="painel" autocomplete="off" autocapitalize="none" spellcheck="false" autofocus>
            </label>
            <label class="form-field">
                <span>Domínio</span>
                <select name="zone" required>
                    <option value=""<?= isset($zonesByAlias[$zoneAlias]) ? '' : ' selected' ?> disabled>Selecione um domínio</option>
                    <?php foreach ($zonesByAlias as $zone) : ?>
                        <option value="<?= $escape($zone['alias']) ?>"<?= $zone['alias'] === $zoneAlias ? ' selected' : '' ?>
                                data-cloudflare-zone-domain="<?= $escape($zone['domain']) ?>"><?= $escape($zone['domain']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="form-field cloudflare-field-wide">
                <span>DNS completo</span>
                <input type="text" value="<?= $escape($hostname) ?>" data-cloudflare-tunnel-hostname-preview disabled>
            </label>
            <fieldset class="form-field cloudflare-field-wide cloudflare-tunnel-types">
                <legend>Tipo</legend>
                <label class="cloudflare-confirmation">
                    <input type="radio" name="destination_type" value="instance"<?= $forwards ? '' : ' checked' ?>>
                    <span>Apontar para a interface web de <?= $escape($instanceName) ?></span>
                </label>
                <label class="cloudflare-confirmation">
                    <input type="radio" name="destination_type" value="forward" aria-controls="<?= $escape($urlFieldId) ?>"<?= $forwards ? ' checked' : '' ?>>
                    <span>Túnel de redirecionamento</span>
                </label>
            </fieldset>
            <label class="form-field cloudflare-field cloudflare-field-wide" id="<?= $escape($urlFieldId) ?>" data-cloudflare-tunnel-destination-url<?= $forwards ? '' : ' hidden' ?>>
                <span>URL de destino</span>
                <input type="url" name="destination_url" maxlength="1024" value="<?= $escape($record['destination_url'] ?? '') ?>"
                       placeholder="http://127.0.0.1:8080" autocomplete="off" spellcheck="false"<?= $forwards ? ' required' : ' disabled' ?>>
            </label>
        </form>
    </div>
    <footer class="form-footer">
        <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
        <button class="primary-button" type="submit" form="<?= $escape($formId) ?>"
                data-portal-pending="<?= $editing ? 'Salvando túnel…' : 'Cadastrando túnel…' ?>"<?= $canSave ? '' : ' disabled' ?>>Salvar túnel</button>
    </footer>
</dialog>
<?php }; ?>

<?php $renderRegisteredTunnelConfirmation = static function (array $record, bool $activate) use (
    $icon, $escape, $routeUrl, $registeredTunnelAction, $catalogRevision
): void {
    $key = rawurlencode($record['alias']);
    $dialogId = ($activate ? 'cloudflare-activate-tunnel-dialog-' : 'cloudflare-delete-tunnel-dialog-') . $key;
    $formId = ($activate ? 'cloudflare-tunnel-active-form-' : 'cloudflare-delete-tunnel-form-') . $key;
    $label = $activate ? 'Ativar túnel' : 'Excluir túnel';
    ?>
    <dialog class="cloudflare-dialog" id="<?= $escape($dialogId) ?>" data-portal-dialog data-cloudflare-tunnel-dialog
            aria-labelledby="<?= $escape($dialogId) ?>-title" aria-describedby="<?= $escape($dialogId) ?>-description">
        <header class="panel-header">
            <?= $icon($activate ? 'server' : 'delete') ?>
            <h2 id="<?= $escape($dialogId) ?>-title"><?= $label ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields" id="<?= $escape($formId) ?>" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form
                  <?= $activate ? 'data-cloudflare-tunnel-active-form' : 'data-cloudflare-tunnel-delete-form' ?>>
                <?php $registeredTunnelAction($activate ? 'set_tunnel_active' : 'delete_registered_tunnel', $record['alias']); ?>
                <?php if ($activate) : ?><input type="hidden" name="active" value="1"><?php endif; ?>
                <p class="cloudflare-help" id="<?= $escape($dialogId) ?>-description">
                    <?php if ($activate) : ?>
                        Ativar o túnel de <strong><?= $escape($record['hostname']) ?></strong> publica esse endereço na Cloudflare e inicia o conector.
                    <?php elseif (empty($record['tunnel_id'])) : ?>
                        Remover o cadastro de <strong><?= $escape($record['hostname']) ?></strong>?
                    <?php else : ?>
                        Esta ação desativa a publicação de <strong><?= $escape($record['hostname']) ?></strong> e exclui o túnel gerenciado desta instância e da Cloudflare.
                    <?php endif; ?>
                </p>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
            <button class="primary-button<?= $activate ? '' : ' danger-button' ?>" type="submit" form="<?= $escape($formId) ?>"
                    data-portal-pending="<?= $activate ? 'Ativando túnel…' : 'Excluindo túnel…' ?>"<?= $catalogRevision === '' ? ' disabled' : '' ?>><?= $label ?></button>
        </footer>
    </dialog>
<?php }; ?>

<div id="cloudflare-tunnel-editors" data-portal-fragment="cloudflare-tunnel-editors">
    <?php $renderRegisteredTunnelEditor(); ?>
    <?php foreach ($registeredTunnels as $tunnel) : ?>
        <?php $renderRegisteredTunnelEditor($tunnel); ?>
        <?php if ($requiresTunnelActivationConfirmation($tunnel)) : ?>
            <?php $renderRegisteredTunnelConfirmation($tunnel, true); ?>
        <?php endif; ?>
        <?php $renderRegisteredTunnelConfirmation($tunnel, false); ?>
    <?php endforeach; ?>
</div>

<?php
$tunnelDiagnosticOperation = $cloudflareResults['test_registered_tunnel'] ?? [];
$tunnelRepairOperation = $cloudflareResults['repair_registered_tunnel'] ?? [];
$tunnelDiagnosticBusy = in_array($tunnelDiagnosticOperation['state'] ?? '', ['queued', 'running'], true)
    || in_array($tunnelRepairOperation['state'] ?? '', ['queued', 'running'], true);
$tunnelDiagnostic = $tunnelDiagnosticOperation['result'] ?? [];
$diagnosticAlias = $tunnelDiagnostic['alias'] ?? $tunnelDiagnosticOperation['requested_tunnel_alias'] ?? '';
$diagnosticRevision = (string) ($tunnelDiagnostic['revision'] ?? '');
$staleDiagnostic = $diagnosticRevision !== '' && $diagnosticRevision !== $catalogRevision;
$usedRepairId = in_array($tunnelRepairOperation['state'] ?? '', ['failed', 'interrupted', 'cancelled'], true)
    ? ($tunnelRepairOperation['requested_repair_id'] ?? '') : '';
$diagnosticRepairs = [];
$showRepairs = !$tunnelDiagnosticBusy && !$staleDiagnostic && $diagnosticAlias !== '' && $diagnosticRevision !== '';
?>
<dialog class="cloudflare-dialog" id="cloudflare-registered-tunnel-diagnostic-dialog" data-portal-dialog
        aria-labelledby="cloudflare-registered-tunnel-diagnostic-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="cloudflare-registered-tunnel-diagnostic-title">Diagnóstico do túnel</h2>
    </header>
    <div class="portal-dialog-body">
        <div id="cloudflare-registered-tunnel-diagnostic" data-portal-fragment="cloudflare-registered-tunnel-diagnostic" aria-live="polite">
            <?php $cloudflareOperations('tuneis', [
                'test_registered_tunnel' => 'Testando túnel…',
                'repair_registered_tunnel' => 'Aplicando a correção e testando o túnel…',
            ]); ?>
            <div data-cloudflare-registered-tunnel-test-result="<?= $escape($diagnosticAlias) ?>"<?= $tunnelDiagnosticBusy ? ' hidden' : '' ?>>
                <?php if (!empty($tunnelDiagnostic['hostname'])) : ?>
                    <div class="cloudflare-block"><p class="cloudflare-help"><?= $escape($tunnelDiagnostic['hostname']) ?></p></div>
                <?php endif; ?>
                <?php if (!empty($tunnelDiagnostic['checks'])) : ?>
                    <dl class="cloudflare-diagnostic-checks">
                        <?php foreach ($tunnelDiagnostic['checks'] as $check) : ?>
                            <?php $checkRepairs = $showRepairs ? array_filter($check['repairs'] ?? [],
                                static fn (array $repair): bool => $repair['repair_id'] !== $usedRepairId) : []; ?>
                            <div class="cloudflare-diagnostic-check">
                                <dt>
                                    <span><?= $escape($check['label']) ?></span>
                                    <span class="cloudflare-diagnostic-state" data-check-state="<?= $escape($check['state']) ?>"><?= $escape($cloudflareStateLabel($check['state'])) ?></span>
                                </dt>
                                <dd>
                                    <span><?= $escape($check['detail']) ?></span>
                                    <?php if (isset($check['guidance'])) : ?>
                                        <span class="cloudflare-help"><?= $escape($check['guidance']) ?></span>
                                    <?php endif; ?>
                                    <?php if ($checkRepairs !== []) : ?>
                                        <div class="form-footer cloudflare-diagnostic-actions">
                                            <?php foreach ($checkRepairs as $repair) : ?>
                                                <?php
                                                $repairId = $repair['repair_id'];
                                                $repairDialogId = 'cloudflare-tunnel-repair-' . $escape($repairId);
                                                $diagnosticRepairs[$repairId] = $repair;
                                                ?>
                                                <button class="primary-button secondary-button" type="button" id="<?= $repairDialogId ?>-open"
                                                        aria-haspopup="dialog" aria-controls="<?= $repairDialogId ?>" data-portal-show-dialog="<?= $repairDialogId ?>"
                                                        <?= $daemonRunning ? '' : 'disabled' ?>><?= $escape($repair['label']) ?></button>
                                            <?php endforeach; ?>
                                        </div>
                                    <?php endif; ?>
                                </dd>
                            </div>
                        <?php endforeach; ?>
                    </dl>
                    <?php if ($staleDiagnostic) : ?>
                        <div class="cloudflare-block"><p class="cloudflare-help">O catálogo mudou. Teste novamente para atualizar as opções de correção.</p></div>
                    <?php endif; ?>
                <?php endif; ?>
                <?php if ($diagnosticAlias !== '' && $catalogRevision !== '') : ?>
                    <form method="post" action="<?= $escape($routeUrl) ?>" class="form-footer" data-portal-form>
                        <?php $registeredTunnelAction('test_registered_tunnel', $diagnosticAlias, false); ?>
                        <button class="primary-button secondary-button" type="submit" id="cloudflare-retest-tunnel"
                                data-portal-busy-button="keep-label"<?= $daemonRunning ? '' : ' disabled' ?>>
                            <span data-portal-busy-label aria-hidden="true"></span>Testar novamente
                        </button>
                    </form>
                <?php endif; ?>
            </div>
            <?php foreach ($diagnosticRepairs as $repairId => $repair) : ?>
                <?php $repairDialogId = 'cloudflare-tunnel-repair-' . $escape($repairId); ?>
                <dialog class="cloudflare-dialog" id="<?= $repairDialogId ?>" data-portal-dialog data-cloudflare-repair-confirmation
                        aria-labelledby="<?= $repairDialogId ?>-title" aria-describedby="<?= $repairDialogId ?>-detail">
                    <header class="panel-header">
                        <?= $icon('sliders') ?>
                        <h2 id="<?= $repairDialogId ?>-title"><?= $escape($repair['label']) ?></h2>
                    </header>
                    <div class="portal-dialog-body">
                        <form class="form-fields" method="post" action="<?= $escape($routeUrl) ?>" id="<?= $repairDialogId ?>-form" data-portal-form>
                            <?php $cloudflareForm('repair_registered_tunnel', $diagnosticRevision); ?>
                            <input type="hidden" name="alias" value="<?= $escape($diagnosticAlias) ?>">
                            <input type="hidden" name="repair_id" value="<?= $escape($repairId) ?>">
                            <input type="hidden" name="confirm" value="1">
                            <p><strong><?= $escape($tunnelDiagnostic['hostname'] ?? $diagnosticAlias) ?></strong></p>
                            <p class="cloudflare-help" id="<?= $repairDialogId ?>-detail"><?= $escape($repair['detail']) ?></p>
                        </form>
                    </div>
                    <footer class="form-footer">
                        <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
                        <button class="primary-button" type="submit" form="<?= $repairDialogId ?>-form" id="<?= $repairDialogId ?>-confirm"
                                data-portal-busy-button="keep-label"<?= $daemonRunning ? '' : ' disabled' ?>>
                            <span data-portal-busy-label aria-hidden="true"></span>Confirmar correção
                        </button>
                    </footer>
                </dialog>
            <?php endforeach; ?>
        </div>
    </div>
    <footer class="form-footer">
        <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Fechar</button>
    </footer>
</dialog>

<?php foreach ($tunnels as $tunnel) : ?>
    <?php $key = $escape(rawurlencode($tunnel['alias'])); ?>
    <dialog class="cloudflare-dialog" id="cloudflare-manage-tunnel-dialog-<?= $key ?>" data-portal-dialog
            aria-labelledby="cloudflare-manage-tunnel-title-<?= $key ?>">
        <header class="panel-header">
            <?= $icon('sliders') ?>
            <h2 id="cloudflare-manage-tunnel-title-<?= $key ?>"><?= $escape($tunnel['name']) ?></h2>
        </header>
        <div class="portal-dialog-body">
            <?php $renderTunnelForm($tunnel); ?>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Fechar</button>
            <?php if (!empty($tunnel['running'])) : ?>
                <?php $connectorAction('stop_connector', $tunnel['alias'], 'Parar conector'); ?>
                <?php $connectorAction('restart_connector', $tunnel['alias'], 'Reiniciar conector'); ?>
            <?php else : ?>
                <?php $connectorAction('start_connector', $tunnel['alias'], empty($tunnel['tunnel_id']) ? 'Criar e iniciar conector' : 'Iniciar conector'); ?>
            <?php endif; ?>
        </footer>
    </dialog>
<?php endforeach; ?>

<?php if ($accounts !== []) : ?>
    <?php $renderContentPanel('cloudflare-remote-tunnels', 'globe', 'Túneis na Cloudflare', static function () use (
        $cloudflareOperations, $routeUrl, $escape, $cloudflareForm,
        $catalogRevision, $remoteTunnels, $accounts, $daemonRunning
    ): void { ?>
        <?php $cloudflareOperations('tuneis', ['list_tunnels' => 'Consultando túneis na Cloudflare…']); ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form
              data-portal-pending="Consultando túneis na Cloudflare…">
            <?php $cloudflareForm('list_tunnels', $catalogRevision); ?>
            <div class="form-fields">
                <label class="cloudflare-field">
                    <span>Conta</span>
                    <select name="account" required>
                        <option value="" disabled<?= empty($remoteTunnels['account']) ? ' selected' : '' ?>>Selecione uma conta</option>
                        <?php foreach ($accounts as $account) : ?>
                            <option value="<?= $escape($account['alias']) ?>"<?= ($remoteTunnels['account'] ?? '') === $account['alias'] ? ' selected' : '' ?>><?= $escape($account['alias']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Consultar túneis remotos</button>
            </footer>
        </form>
        <?php if ($remoteTunnels !== null && empty($remoteTunnels['tunnels'])) : ?>
            <?php renderPortalMessage('info', 'Nenhum túnel encontrado na conta ' . ($remoteTunnels['account'] ?? 'consultada') . '.',
                                   'cloudflare-remote-tunnels-empty', 'cloudflare:list_tunnels'); ?>
        <?php elseif ($remoteTunnels !== null) : ?>
            <div class="cloudflare-block">
                <h3><?= $escape($remoteTunnels['account'] ?? '') ?></h3>
                <dl class="detail-list detail-list-plain">
                    <?php foreach ($remoteTunnels['tunnels'] as $remoteTunnel) : ?>
                        <div class="detail-row">
                            <dt><?= $escape($remoteTunnel['name']) ?></dt>
                            <dd><?= $escape($remoteTunnel['tunnel_id']) ?><br>
                                <?= match ($remoteTunnel['config_src'] ?? '') {
                                    'cloudflare' => 'Gerenciado na Cloudflare',
                                    'local' => 'Configuração local',
                                    default => 'Origem da configuração indisponível',
                                } ?>
                                <?= !empty($remoteTunnel['reserved']) ? ' · Reservado para Mini Apps' : '' ?>
                            </dd>
                        </div>
                    <?php endforeach; ?>
                </dl>
            </div>
        <?php endif; ?>
    <?php }, classes: 'cloudflare-panel'); ?>
<?php endif; ?>

<?php $renderContentPanel('cloudflare-origins', 'layers', 'Origens autorizadas', static function () use (
    $origins, $renderOriginForm, $escape, $boundOrigins
): void { ?>
    <details class="cloudflare-record" id="cloudflare-origin-add"<?= $origins === [] ? ' open' : '' ?>>
        <summary>Nova origem</summary>
        <?php $renderOriginForm(); ?>
    </details>
    <?php foreach ($origins as $origin) : ?>
        <details class="cloudflare-record" id="cloudflare-origin-record-<?= $escape(rawurlencode($origin['alias'])) ?>">
            <summary><?= $escape($origin['alias']) ?> <small><?= $escape($origin['url']) ?></small></summary>
            <?php if (in_array($origin['alias'], $boundOrigins, true)) : ?>
                <div class="cloudflare-block"><p class="cloudflare-help">Origem em uso. Cadastre outro alias e prepare a alteração na rota.</p></div>
            <?php else : ?>
                <?php $renderOriginForm($origin); ?>
            <?php endif; ?>
        </details>
    <?php endforeach; ?>
<?php }, classes: 'cloudflare-panel'); ?>

<?php $renderContentPanel('cloudflare-routes', 'globe', 'Rotas externas', static function () use (
    $cloudflareOperations, $zonesByAlias, $cloudflareHostnameForm, $catalogRevision,
    $availableHostnames, $tunnels, $origins, $routeUrl, $escape, $cloudflareForm, $renderOriginField,
    $daemonRunning, $routes, $cloudflareDetails, $tunnelsByAlias, $originsByAlias
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'diagnose_route' => 'Testando a rota…', 'preview_route' => 'Preparando a rota…',
        'apply_route' => 'Aplicando a mudança na rota…', 'rollback_route' => 'Restaurando a rota…',
    ]); ?>
    <?php if ($zonesByAlias !== []) : ?>
        <details class="cloudflare-record" id="cloudflare-route-register-hostname">
            <summary>Cadastrar hostname</summary>
            <?php $cloudflareHostnameForm('tuneis', $catalogRevision, $zonesByAlias); ?>
        </details>
    <?php endif; ?>
    <?php if ($availableHostnames === [] || $tunnels === [] || $origins === []) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Cadastre um hostname disponível, um túnel e uma origem para preparar uma rota.</p>
        </div>
    <?php else : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form data-cloudflare-route-form>
            <?php $cloudflareForm('preview_route', $catalogRevision); ?>
            <input type="hidden" name="route_action" value="publish">
            <div class="form-fields cloudflare-fields">
                <label class="cloudflare-field">
                    <span>Hostname público</span>
                    <select name="hostname" required>
                        <option value="" selected disabled>Selecione um hostname</option>
                        <?php foreach ($availableHostnames as $item) : ?>
                            <option value="<?= $escape($item['hostname']) ?>" data-cloudflare-account="<?= $escape($zonesByAlias[$item['zone']]['account'] ?? '') ?>"><?= $escape($item['hostname']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-field">
                    <span>Túnel</span>
                    <select name="tunnel" required>
                        <option value="" selected disabled>Selecione um túnel da conta</option>
                        <?php foreach ($tunnels as $tunnel) : ?>
                            <option value="<?= $escape($tunnel['alias']) ?>" data-cloudflare-account="<?= $escape($tunnel['account']) ?>"><?= $escape($tunnel['name'] . ' · ' . $tunnel['account']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <?php $renderOriginField(); ?>
            </div>
            <footer class="form-footer">
                <button class="primary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Preparar nova rota</button>
            </footer>
        </form>
    <?php endif; ?>
    <?php foreach ($routes as $route) : ?>
        <details class="cloudflare-record" id="cloudflare-route-record-<?= $escape(rawurlencode($route['hostname'])) ?>">
            <summary><?= $escape($route['hostname']) ?> <small><?= empty($route['dns_record_id']) ? 'Reservada' : 'Publicada' ?></small></summary>
            <?php $cloudflareDetails([
                'Zona' => $zonesByAlias[$route['zone']]['domain'] ?? $route['zone'],
                'Túnel' => $tunnelsByAlias[$route['tunnel']]['name'] ?? $route['tunnel'],
                'Origem' => $route['origin_url'] ?? $originsByAlias[$route['origin']]['url'] ?? $route['origin'],
            ]); ?>
            <form class="form-footer" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
                <?php $cloudflareForm('diagnose_route', $catalogRevision); ?>
                <input type="hidden" name="hostname" value="<?= $escape($route['hostname']) ?>">
                <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Testar rota</button>
            </form>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
                <?php $cloudflareForm('preview_route', $catalogRevision); ?>
                <input type="hidden" name="route_action" value="publish">
                <input type="hidden" name="hostname" value="<?= $escape($route['hostname']) ?>">
                <input type="hidden" name="tunnel" value="<?= $escape($route['tunnel']) ?>">
                <div class="form-fields"><?php $renderOriginField($route); ?></div>
                <footer class="form-footer">
                    <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Preparar alteração de origem</button>
                </footer>
            </form>
            <form class="form-footer" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
                <?php $cloudflareForm('preview_route', $catalogRevision); ?>
                <input type="hidden" name="route_action" value="remove">
                <input type="hidden" name="hostname" value="<?= $escape($route['hostname']) ?>">
                <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Preparar retirada da rota</button>
            </form>
        </details>
    <?php endforeach; ?>
<?php }, classes: 'cloudflare-panel'); ?>

<?php $routeDiagnostic = $cloudflareResults['diagnose_route']['result'] ?? []; ?>
<?php if (!empty($routeDiagnostic['checks'])) : ?>
    <?php $renderContentPanel(
        'cloudflare-route-diagnostic', 'activity', 'Diagnóstico de ' . ($routeDiagnostic['hostname'] ?? ''),
        static function () use ($routeDiagnostic, $escape, $cloudflareStateLabel): void { ?>
        <dl class="detail-list detail-list-plain" aria-live="polite">
            <?php foreach ($routeDiagnostic['checks'] as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd><?= $escape($cloudflareStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?></dd>
                </div>
            <?php endforeach; ?>
        </dl>
    <?php }, classes: 'cloudflare-panel'); ?>
<?php endif; ?>

<?php if (($routePreview['preview_id'] ?? '') !== '') : ?>
    <?php
    $willRemove = ($routePreview['action'] ?? '') === 'remove';
    $previewZone = $zonesByAlias[$routePreview['zone'] ?? ''] ?? [];
    $previewTunnel = $tunnelsByAlias[$routePreview['tunnel'] ?? ''] ?? [];
    $existingRoute = in_array($routePreview['hostname'] ?? '', $boundHostnames, true);
    ?>
    <?php $renderContentPanel('cloudflare-route-preview', 'check', $willRemove ? 'Prévia de retirada' : 'Prévia de publicação', static function () use (
        $cloudflareDetails, $routePreview, $previewZone, $previewTunnel, $originsByAlias, $willRemove,
        $existingRoute, $routeUrl, $escape, $cloudflareForm, $catalogRevision, $daemonRunning
    ): void { ?>
        <?php $cloudflareDetails([
            'Hostname' => $routePreview['hostname'] ?? '',
            'Conta' => $previewZone['account'] ?? $previewTunnel['account'] ?? '',
            'Zona' => $previewZone['domain'] ?? $routePreview['zone'] ?? '',
            'Túnel' => $previewTunnel['name'] ?? $routePreview['tunnel'] ?? '',
            'Origem' => $routePreview['origin_url'] ?? $originsByAlias[$routePreview['origin'] ?? '']['url'] ?? ($routePreview['origin'] ?? ''),
            'Ingress' => $willRemove ? 'Remover regra' : ($existingRoute ? 'Atualizar regra' : 'Adicionar regra'),
            'DNS' => match ($routePreview['dns_action'] ?? '') {
                'create' => 'Criar CNAME',
                'reuse', 'keep' => 'Reutilizar CNAME',
                'delete', 'remove' => 'Remover CNAME',
                'preserve' => 'Preservar registro DNS existente',
                'none' => 'Nenhum registro a alterar',
                default => $routePreview['dns_action'] ?? 'Aguardando verificação',
            },
        ]); ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
            <?php $cloudflareForm('apply_route', $catalogRevision); ?>
            <input type="hidden" name="preview_id" value="<?= $escape($routePreview['preview_id']) ?>">
            <div class="form-fields">
                <?php if (!$willRemove) : ?>
                    <p class="cloudflare-help">O hostname é público. Para restringir o acesso, use a autenticação da aplicação ou uma política Cloudflare Access associada ao hostname.</p>
                <?php endif; ?>
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span><?= $willRemove ? 'Autorizo retirar a rota e aplicar as mudanças de DNS apresentadas.' : 'Autorizo publicar este hostname para a origem da prévia e aplicar as mudanças de DNS apresentadas.' ?></span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>><?= $willRemove ? 'Retirar rota' : 'Publicar rota' ?></button>
            </footer>
        </form>
    <?php }, classes: 'cloudflare-panel'); ?>
<?php endif; ?>

<?php if ($rollbackRoute !== '' && $rollbackRoute !== $lastRestoredPreview) : ?>
    <?php $renderContentPanel('cloudflare-route-rollback', 'clock', 'Restaurar mudança de rota', static function () use (
        $routeUrl, $escape, $cloudflareForm, $catalogRevision, $rollbackRoute, $daemonRunning
    ): void { ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
            <?php $cloudflareForm('rollback_route', $catalogRevision); ?>
            <input type="hidden" name="preview_id" value="<?= $escape($rollbackRoute) ?>">
            <div class="form-fields">
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Autorizo restaurar o DNS e o ingress da última mudança.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Restaurar rota</button>
            </footer>
        </form>
    <?php }, classes: 'cloudflare-panel'); ?>
<?php endif; ?>
