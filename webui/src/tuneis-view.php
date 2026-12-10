<?php

declare(strict_types=1);

$tunnelsUrl = $cloudflareUrl('tuneis');

$accounts = $management['accounts'] ?? [];
$zonesByAlias = array_column($management['zones'] ?? [], null, 'alias');
$catalogTunnels = $management['tunnels'] ?? [];
$publishedTunnelApps ??= [];
$tunnels = array_filter($catalogTunnels, static fn (array $record): bool => !isset($record['destination_type']));
$registeredTunnels = array_filter($catalogTunnels, static fn (array $record): bool => isset($record['destination_type']));
$requiresTunnelActivationConfirmation = static fn (array $tunnel): bool => ($tunnel['active'] ?? $tunnel['enabled'] ?? false) !== true
    && empty($tunnel['delete_pending']) && (empty($tunnel['tunnel_id']) || !empty($tunnel['configuration_pending']));
$instanceName = $instance['name'] ?? 'Shikigami';
$catalogIssue = trim(($management['error'] ?? '') ?: $cloudflareError);
$tunnelIncludeBlocker = match (true) {
    $catalogRevision === '' || !empty($management['error']) => ($catalogIssue ?: 'O catálogo Cloudflare está indisponível.')
        . ' Confira a configuração do Cloudflare e reabra a aba Túneis.',
    $accounts === [] => 'Cadastre uma conta Cloudflare em Configurações > Cloudflare > Contas e Zonas antes de incluir túneis.',
    $zonesByAlias === [] => 'Cadastre um domínio em Configurações > Cloudflare > Contas e Zonas antes de incluir túneis.',
    default => '',
};
$binaryAvailable = $management['cloudflared_available'] ?? $cloudflareState['active_binary_available'] ?? null;
$tunnelIncludeWarning = $binaryAvailable === false
    ? 'Selecione ou instale o cloudflared em Configurações > Cloudflare > Executável para ativar o túnel.'
    : '';

$renderTunnelForm = static function (array $record) use (
    $tunnelsUrl, $catalogRevision, $accounts, $cloudflareForm, $escape
): void {
    $alias = $record['alias'];
    ?>
    <form class="cloudflare-action-form" id="cloudflare-tunnel-form-edit-<?= $escape(rawurlencode($alias)) ?>"
          method="post" action="<?= $escape($tunnelsUrl) ?>" data-portal-form data-portal-refresh-dialog>
        <?php $cloudflareForm('save_tunnel', $catalogRevision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="form-field">
                <span>Alias</span>
                <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                <input value="<?= $escape($alias) ?>" disabled>
            </label>
            <label class="form-field">
                <span>Conta</span>
                <select name="account" required>
                    <option value="" disabled<?= empty($record['account']) ? ' selected' : '' ?>>Selecione uma conta</option>
                    <?php foreach ($accounts as $account) : ?>
                        <option value="<?= $escape($account['alias']) ?>"<?= ($record['account'] ?? '') === $account['alias'] ? ' selected' : '' ?>><?= $escape($account['alias']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="form-field">
                <span>Nome do túnel</span>
                <input name="name" value="<?= $escape($record['name'] ?? '') ?>" required maxlength="100" autocomplete="off" spellcheck="false">
            </label>
            <label class="form-field">
                <span>Tunnel ID existente<?= empty($record['tunnel_id']) ? ' (opcional)' : '' ?></span>
                <input name="tunnel_id" value="<?= $escape($record['tunnel_id'] ?? '') ?>" maxlength="36" autocomplete="off" spellcheck="false">
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $catalogRevision !== '' && $accounts !== [] ? '' : ' disabled' ?>>Salvar túnel</button>
        </footer>
    </form>
<?php };

$connectorAction = static function (string $action, string $alias, string $label) use (
    $tunnelsUrl, $catalogRevision, $cloudflareForm, $daemonRunning, $escape
): void { ?>
    <form method="post" action="<?= $escape($tunnelsUrl) ?>" data-portal-form data-portal-refresh-dialog>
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

<?php $renderContentPanel('cloudflare-tunnels', 'tunnel', 'Túneis', static function () use (
    $cloudflareOperations, $catalogTunnels, $tunnels, $renderCatalogTable, $escape, $icon, $instanceName,
    $tunnelIncludeBlocker, $tunnelIncludeWarning, $catalogRevision, $tunnelsUrl, $registeredTunnelAction,
    $requiresTunnelActivationConfirmation, $isCurrentTab
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'start_connector' => 'Iniciando o conector…', 'stop_connector' => 'Parando o conector…',
        'restart_connector' => 'Reiniciando o conector…',
        'set_tunnel_active' => 'Atualizando a ativação do túnel…',
        'update_tunnel' => 'Salvando túnel…', 'delete_registered_tunnel' => 'Excluindo túnel…',
    ]); ?>
    <?php foreach ($tunnels as $tunnel) : ?>
        <?php if (!empty($tunnel['restart_pending'])) : ?>
            <?php renderPortalMessage('warning', 'Reinicie o conector ' . $tunnel['name'] . ' para usar a seleção atual de cloudflared.',
                'cloudflare-restart-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
        <?php endif; ?>
        <?php if (!empty($tunnel['last_error'])) : ?>
            <?php renderPortalMessage('error', $tunnel['name'] . ' · ' . $tunnel['last_error'],
                'cloudflare-tunnel-error-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
        <?php endif; ?>
    <?php endforeach; ?>
    <?php
    $rows = array_map(static function (array $tunnel) use ($instanceName, $requiresTunnelActivationConfirmation): array {
        $registered = isset($tunnel['destination_type']);
        $active = ($tunnel['active'] ?? $tunnel['enabled'] ?? false) === true;
        $retryIn = $tunnel['recovery']['retry_in_seconds'] ?? null;
        $legacyStatus = match (true) {
            !empty($tunnel['connected']) => 'Conectado',
            $active && $retryIn !== null => 'Nova tentativa em ' . (int) $retryIn . ' s',
            !empty($tunnel['running']) => 'Conectando',
            empty($tunnel['tunnel_id']) => 'A criar',
            default => 'Parado',
        };
        $health = $tunnel['operational_state'] ?? (empty($tunnel['configuration_pending']) ? 'inactive' : 'pending');
        $healthLabel = match ($health) {
            'active' => 'Conectado',
            'degraded' => 'Publicação degradada',
            'error' => 'Falha operacional',
            'pending' => !empty($tunnel['configuration_pending']) ? 'Aguardando validação' : 'Aguardando conexão',
            default => !empty($tunnel['configuration_pending']) ? 'Aguardando validação' : 'Conector parado',
        };
        if ($active && $retryIn !== null && empty($tunnel['connected'])) {
            $healthLabel .= ' · Nova tentativa em ' . (int) $retryIn . ' s';
        }
        $originRecovery = match ($tunnel['origin_recovery'] ?? '') {
            'start_requested', 'pending' => 'Aguardando a partida do serviço de origem.',
            'running' => 'O serviço de origem está ativo, mas a porta recusa conexões.',
            'access_denied' => 'A conta do daemon não tem permissão no serviço de origem.',
            'disabled' => 'O serviço de origem está desabilitado no Windows.',
            'missing' => 'O serviço de origem não foi encontrado no Windows.',
            'unsupported' => 'O runtime não tem acesso ao gerenciador de serviços Windows.',
            'failed', 'invalid_binding' => 'Não foi possível iniciar o serviço de origem.',
            default => '',
        };
        $reference = match ($tunnel['destination_type'] ?? '') {
            'instance' => ($tunnel['origin_url'] ?? '') ?: $instanceName,
            'mini-app' => 'Mini App · ' . ($tunnel['mini_app'] ?? ''),
            'forward' => $tunnel['destination_url'],
            default => $tunnel['account'],
        };
        return [
            'id' => 'cloudflare-tunnel-record-' . rawurlencode($tunnel['alias']),
            'label' => $registered ? $tunnel['hostname'] : $tunnel['name'],
            'details' => array_values(array_unique([$tunnel['name'] ?? $tunnel['alias'], $reference])),
            'legacy' => !$registered,
            'alias' => $tunnel['alias'],
            'active' => $active,
            'delete_pending' => !empty($tunnel['delete_pending']),
            'first_activation' => $registered && $requiresTunnelActivationConfirmation($tunnel),
            'health' => $health,
            'health_label' => $registered
                ? (!empty($tunnel['delete_pending']) ? 'Exclusão pendente' : $healthLabel)
                : $legacyStatus . (!empty($tunnel['restart_pending']) ? ' · Reinício pendente' : ''),
            'health_error' => implode(' ', array_filter([$tunnel['operational_error'] ?? '', $originRecovery])),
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
    $renderTunnelActions = static function (array $row) use ($registeredTunnelAction, $tunnelsUrl, $escape, $icon, $disabled): void {
        $key = $escape(rawurlencode($row['alias']));
        ?>
        <?php if ($row['legacy']) : ?>
            <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-manage-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-manage-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-manage-tunnel-dialog-<?= $key ?>"
                    title="Gerenciar túnel" aria-label="Gerenciar túnel <?= $escape($row['label']) ?>"><?= $icon('sliders') ?><span class="tunnel-action-label">Gerenciar</span></button>
        <?php else : ?>
            <?php if (filter_var($row['label'], FILTER_VALIDATE_DOMAIN, FILTER_FLAG_HOSTNAME) !== false) : ?>
                <a class="primary-button secondary-button catalog-icon-button" id="cloudflare-open-tunnel-<?= $key ?>"
                   href="https://<?= $escape($row['label']) ?>" target="_blank" rel="noopener noreferrer"
                   title="Abrir túnel em nova aba" aria-label="Abrir <?= $escape($row['label']) ?> em nova aba"><?= $icon('external-link') ?><span class="tunnel-action-label">Abrir</span></a>
            <?php endif; ?>
            <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-edit-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-edit-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-edit-tunnel-dialog-<?= $key ?>"
                    title="Editar túnel" aria-label="Editar túnel <?= $escape($row['label']) ?>"<?= $row['delete_pending'] ? ' disabled' : $disabled ?>><?= $icon('edit') ?><span class="tunnel-action-label">Editar</span></button>
            <form method="post" action="<?= $escape($tunnelsUrl) ?>" data-portal-form>
                <?php $registeredTunnelAction('test_registered_tunnel', $row['alias'], false); ?>
                <button class="primary-button secondary-button catalog-icon-button" id="cloudflare-test-tunnel-<?= $key ?>" type="submit"
                        data-portal-open-dialog="cloudflare-registered-tunnel-diagnostic-dialog" data-portal-pending="Diagnosticando túnel…"
                        data-portal-busy-button="keep-label" aria-haspopup="dialog" aria-controls="cloudflare-registered-tunnel-diagnostic-dialog"
                        title="Diagnóstico do túnel" aria-label="Diagnóstico de <?= $escape($row['label']) ?>"<?= $disabled ?>>
                    <span><?= $icon('stethoscope') ?></span>
                    <span class="tunnel-action-label">Diagnóstico</span>
                    <span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php
            $active = $row['active'];
            $confirmation = $row['first_activation'];
            ?>
            <?php if (!$confirmation) : ?>
                <form method="post" action="<?= $escape($tunnelsUrl) ?>" id="cloudflare-tunnel-active-form-<?= $key ?>"
                      data-portal-form data-cloudflare-tunnel-active-form>
                    <?php $registeredTunnelAction('set_tunnel_active', $row['alias']); ?>
                    <input type="hidden" name="active" value="<?= $active ? '0' : '1' ?>">
            <?php endif; ?>
            <button class="primary-button secondary-button catalog-icon-button activation-switch" id="cloudflare-tunnel-active-<?= $key ?>"
                    type="<?= $confirmation ? 'button' : 'submit' ?>" role="switch" aria-checked="<?= $active ? 'true' : 'false' ?>"
                    aria-label="Ativação do túnel <?= $escape($row['label']) ?>" title="<?= $active ? 'Desativar túnel' : 'Ativar túnel' ?>"
                    data-portal-pending="<?= $active ? 'Desativando túnel…' : 'Ativando túnel…' ?>"
                    <?php if ($confirmation) : ?>aria-haspopup="dialog" aria-controls="cloudflare-activate-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-activate-tunnel-dialog-<?= $key ?>"<?php endif; ?><?= $row['delete_pending'] ? ' disabled' : $disabled ?>>
                <span class="activation-switch-icon" aria-hidden="true"></span>
                <span class="tunnel-action-label"><?= $active ? 'Desativar' : 'Ativar' ?></span>
            </button>
            <?php if (!$confirmation) : ?></form><?php endif; ?>
            <?php $deleteLabel = $row['delete_pending'] ? 'Concluir exclusão' : 'Excluir túnel'; ?>
            <button class="primary-button catalog-icon-button danger-button" id="cloudflare-delete-tunnel-<?= $key ?>" type="button"
                    aria-haspopup="dialog" aria-controls="cloudflare-delete-tunnel-dialog-<?= $key ?>"
                    data-cloudflare-open-dialog="cloudflare-delete-tunnel-dialog-<?= $key ?>"
                    title="<?= $deleteLabel ?>" aria-label="<?= $escape($deleteLabel . ' ' . $row['label']) ?>"<?= $disabled ?>><?= $icon('delete') ?><span class="tunnel-action-label"><?= $row['delete_pending'] ? $deleteLabel : 'Excluir' ?></span></button>
        <?php endif; ?>
    <?php };
    $renderCatalogTable('cloudflare-tunnels-title', 'Hostname', $rows, $renderTunnelActions,
        tableId: 'cloudflare-tunnel-table', renderStatus: $renderTunnelStatus);
    ?>
    <footer class="form-footer catalog-footer">
        <button class="primary-button" id="cloudflare-include-tunnel" type="button"
                data-cloudflare-open-dialog="cloudflare-include-tunnel-dialog"
                <?php if ($tunnelIncludeBlocker !== '') : ?>
                    data-cloudflare-include-blocker="<?= $escape($tunnelIncludeBlocker) ?>"
                <?php else : ?>
                    aria-haspopup="dialog" aria-controls="cloudflare-include-tunnel-dialog"
                    <?php if ($tunnelIncludeWarning !== '') : ?>
                        data-cloudflare-include-warning="<?= $escape($tunnelIncludeWarning) ?>"
                    <?php endif; ?>
                <?php endif; ?>>Incluir túnel</button>
    </footer>
<?php }, classes: 'cloudflare-panel catalog-panel cloudflare-tunnels-panel', fragment: true); ?>

<?php $renderRegisteredTunnelEditor = static function (array $record = []) use (
    $escape, $icon, $tunnelsUrl, $cloudflareForm, $catalogRevision, $zonesByAlias, $instanceName, $tunnelIncludeBlocker,
    $publishedTunnelApps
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
    $miniApp = ($record['destination_type'] ?? '') === 'mini-app';
    $appFieldId = $formId . '-mini-app';
    $canSave = $tunnelIncludeBlocker === '' && empty($record['delete_pending']);
    ?>
<dialog class="cloudflare-dialog" id="<?= $escape($dialogId) ?>" data-portal-dialog data-cloudflare-tunnel-dialog
        aria-labelledby="<?= $escape($dialogId) ?>-title">
    <header class="panel-header">
        <?= $icon($editing ? 'edit' : 'server') ?>
        <h2 id="<?= $escape($dialogId) ?>-title"><?= $editing ? 'Editar túnel' : 'Incluir túnel' ?></h2>
    </header>
    <div class="portal-dialog-body">
        <form class="form-fields cloudflare-fields" id="<?= $escape($formId) ?>" method="post" action="<?= $escape($tunnelsUrl) ?>"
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
            <?php if (!$editing) : ?>
                <label class="form-field cloudflare-field-wide">
                    <span>Tunnel ID existente (opcional)</span>
                    <input type="text" name="tunnel_id" maxlength="36" autocomplete="off" spellcheck="false"
                           pattern="[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}">
                    <small>Informe o ID para adotar um túnel Cloudflare já publicado neste hostname.</small>
                </label>
            <?php endif; ?>
            <fieldset class="form-field cloudflare-field-wide cloudflare-tunnel-types">
                <legend>Tipo</legend>
                <label class="cloudflare-confirmation">
                    <input type="radio" name="destination_type" value="instance"<?= $forwards || $miniApp ? '' : ' checked' ?>>
                    <span>Apontar para a interface web de <?= $escape($instanceName) ?></span>
                </label>
                <label class="cloudflare-confirmation">
                    <input type="radio" name="destination_type" value="forward" aria-controls="<?= $escape($urlFieldId) ?>"<?= $forwards ? ' checked' : '' ?>>
                    <span>Túnel de redirecionamento</span>
                </label>
                <label class="cloudflare-confirmation">
                    <input type="radio" name="destination_type" value="mini-app" aria-controls="<?= $escape($appFieldId) ?>"<?= $miniApp ? ' checked' : '' ?>>
                    <span>Apontar para uma Mini App</span>
                </label>
            </fieldset>
            <label class="form-field cloudflare-field-wide" id="<?= $escape($appFieldId) ?>" data-cloudflare-mini-app<?= $miniApp ? '' : ' hidden' ?>>
                <span>Mini App publicada</span>
                <select name="mini_app"<?= $miniApp ? ' required' : ' disabled' ?>>
                    <option value=""><?= $publishedTunnelApps === [] ? 'Nenhuma Mini App publicada' : 'Selecione uma Mini App' ?></option>
                    <?php foreach ($publishedTunnelApps as $slug => $title) : ?>
                        <option value="<?= $escape($slug) ?>"<?= ($record['mini_app'] ?? '') === $slug ? ' selected' : '' ?>><?= $escape($title) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="form-field cloudflare-field-wide" id="<?= $escape($urlFieldId) ?>" data-cloudflare-tunnel-destination-url<?= $forwards ? '' : ' hidden' ?>>
                <span>URL de destino</span>
                <input type="url" name="destination_url" maxlength="1024" value="<?= $escape($record['destination_url'] ?? '') ?>"
                       placeholder="http://127.0.0.1:8080" autocomplete="off" spellcheck="false"<?= $forwards ? ' required' : ' disabled' ?>>
            </label>
            <label class="form-field cloudflare-field-wide" data-cloudflare-origin-service<?= $forwards ? '' : ' hidden' ?>>
                <span>Serviço Windows da origem (opcional)</span>
                <input type="text" name="origin_windows_service" maxlength="128" value="<?= $escape($record['origin_windows_service'] ?? '') ?>"
                       autocomplete="off" spellcheck="false"<?= $forwards ? '' : ' disabled' ?>>
                <small>Use o nome interno do serviço. Em um destino de loopback, o daemon pode iniciá-lo se estiver parado.</small>
            </label>
            <label class="form-field cloudflare-field-wide">
                <span>Intervalo de revalidação (minutos)</span>
                <input type="number" name="revalidation_interval_minutes" min="0.5" max="1440" step="0.1" required
                       value="<?= $escape((string) ($record['revalidation_interval_minutes'] ?? 1.5)) ?>">
                <small>Define a frequência de verificação de DNS, ingress, origem e HTTPS público.</small>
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
    $icon, $escape, $tunnelsUrl, $registeredTunnelAction, $catalogRevision
): void {
    $key = rawurlencode($record['alias']);
    $dialogId = ($activate ? 'cloudflare-activate-tunnel-dialog-' : 'cloudflare-delete-tunnel-dialog-') . $key;
    $formId = ($activate ? 'cloudflare-tunnel-active-form-' : 'cloudflare-delete-tunnel-form-') . $key;
    $resuming = !$activate && !empty($record['delete_pending']);
    $label = $activate ? 'Ativar túnel' : ($resuming ? 'Concluir exclusão' : 'Excluir túnel');
    ?>
    <dialog class="cloudflare-dialog" id="<?= $escape($dialogId) ?>" data-portal-dialog data-cloudflare-tunnel-dialog
            aria-labelledby="<?= $escape($dialogId) ?>-title" aria-describedby="<?= $escape($dialogId) ?>-description">
        <header class="panel-header">
            <?= $icon($activate ? 'server' : 'delete') ?>
            <h2 id="<?= $escape($dialogId) ?>-title"><?= $label ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields" id="<?= $escape($formId) ?>" method="post" action="<?= $escape($tunnelsUrl) ?>" data-portal-form
                  <?= $activate ? 'data-cloudflare-tunnel-active-form' : 'data-cloudflare-tunnel-delete-form' ?>>
                <?php $registeredTunnelAction($activate ? 'set_tunnel_active' : 'delete_registered_tunnel', $record['alias']); ?>
                <?php if ($activate) : ?><input type="hidden" name="active" value="1"><?php endif; ?>
                <p class="cloudflare-help" id="<?= $escape($dialogId) ?>-description">
                    <?php if ($activate) : ?>
                        Ativar o túnel de <strong><?= $escape($record['hostname']) ?></strong> publica esse endereço na Cloudflare e inicia o conector.
                    <?php elseif ($resuming) : ?>
                        Retomar a exclusão de <strong><?= $escape($record['hostname']) ?></strong>. Se a Cloudflare já tiver excluído o túnel, esta ação conclui a limpeza do cadastro local.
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
$diagnosticWait = static fn (int $seconds): string => match (true) {
    $seconds < 1 => 'em instantes',
    $seconds < 60 => 'em cerca de ' . $seconds . ' s',
    default => 'em cerca de ' . (int) ceil($seconds / 60) . ' min',
};
?>
<dialog class="cloudflare-dialog" id="cloudflare-registered-tunnel-diagnostic-dialog" data-portal-dialog
        aria-labelledby="cloudflare-registered-tunnel-diagnostic-title">
    <header class="panel-header">
        <?= $icon('stethoscope') ?>
        <h2 id="cloudflare-registered-tunnel-diagnostic-title">Diagnóstico do túnel</h2>
    </header>
    <div class="portal-dialog-body">
        <div id="cloudflare-registered-tunnel-diagnostic" data-portal-fragment="cloudflare-registered-tunnel-diagnostic" aria-live="polite">
            <?php $cloudflareOperations('tuneis', [
                'test_registered_tunnel' => 'Diagnosticando túnel…',
                'repair_registered_tunnel' => 'Aplicando a correção e verificando o túnel…',
            ]); ?>
            <?php if ($tunnelDiagnosticBusy) : ?>
                <p class="cloudflare-help">O andamento aparece nesta janela enquanto o Onmyōji executa a operação.</p>
            <?php endif; ?>
            <div data-cloudflare-registered-tunnel-test-result="<?= $escape($diagnosticAlias) ?>"<?= $tunnelDiagnosticBusy ? ' hidden' : '' ?>>
                <?php if (!empty($tunnelDiagnostic['hostname'])) : ?>
                    <div class="cloudflare-block"><p class="cloudflare-help"><?= $escape($tunnelDiagnostic['hostname']) ?></p></div>
                <?php endif; ?>
                <?php if (!empty($tunnelDiagnostic['checks'])) : ?>
                    <dl class="cloudflare-diagnostic-checks">
                        <?php foreach ($tunnelDiagnostic['checks'] as $check) : ?>
                            <?php
                            $checkRepairs = $showRepairs ? array_filter($check['repairs'] ?? [],
                                static fn (array $repair): bool => $repair['repair_id'] !== $usedRepairId) : [];
                            $nextStep = $check['next_step'] ?? '';
                            $stateLabel = match ($nextStep) {
                                'action' => 'Ação necessária',
                                'local' => 'Onmyōji em andamento',
                                'external' => ($check['error_code'] ?? '') === 'dns_name_missing' ? 'Aguardando DNS' : 'Aguardando Cloudflare',
                                default => $cloudflareStateLabel($check['state']),
                            };
                            ?>
                            <div class="cloudflare-diagnostic-check">
                                <dt>
                                    <span><?= $escape($check['label']) ?></span>
                                    <span class="cloudflare-diagnostic-state" data-check-state="<?= $escape($check['state']) ?>"
                                          data-next-step="<?= $escape($nextStep) ?>"><?= $escape($stateLabel) ?></span>
                                </dt>
                                <dd>
                                    <span><?= $escape($check['detail']) ?></span>
                                    <?php if (isset($check['tls_server_name'])) : ?>
                                        <span class="cloudflare-help">Nome TLS da origem <code><?= $escape($check['tls_server_name']) ?></code></span>
                                    <?php endif; ?>
                                    <?php if (isset($check['guidance'])) : ?>
                                        <span class="cloudflare-help"><?= $escape($check['guidance']) ?></span>
                                    <?php endif; ?>
                                    <?php if (isset($check['retry_in_seconds'])) : ?>
                                        <span class="cloudflare-help">Nova tentativa prevista <?= $escape($diagnosticWait((int) $check['retry_in_seconds'])) ?>.</span>
                                    <?php elseif (isset($check['recheck_in_seconds'])) : ?>
                                        <span class="cloudflare-help">Atualize o diagnóstico <?= $escape($diagnosticWait((int) $check['recheck_in_seconds'])) ?>.</span>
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
                        <div class="cloudflare-block"><p class="cloudflare-help">O catálogo mudou. Atualize o diagnóstico para rever as opções de correção.</p></div>
                    <?php endif; ?>
                <?php endif; ?>
                <?php if ($diagnosticAlias !== '' && $catalogRevision !== '') : ?>
                    <form method="post" action="<?= $escape($tunnelsUrl) ?>" class="form-footer" data-portal-form>
                        <?php $registeredTunnelAction('test_registered_tunnel', $diagnosticAlias, false); ?>
                        <button class="primary-button secondary-button" type="submit" id="cloudflare-retest-tunnel"
                                data-portal-busy-button="keep-label"<?= $daemonRunning ? '' : ' disabled' ?>>
                            <span data-portal-busy-label aria-hidden="true"></span>Atualizar diagnóstico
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
                        <form class="form-fields" method="post" action="<?= $escape($tunnelsUrl) ?>" id="<?= $repairDialogId ?>-form" data-portal-form>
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
