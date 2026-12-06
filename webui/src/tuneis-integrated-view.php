<?php

declare(strict_types=1);

$integratedTunnelSettings = $cloudflareState['settings'] ?? [];
$integratedTunnelStatus = $cloudflareState['tunnel'] ?? [];
$integratedTunnelGateway = $cloudflareState['gateway'] ?? [];
$integratedTunnelGatewayHealth = $integratedTunnelGateway['publication_health'] ?? [];
$integratedTunnelRecovery = $integratedTunnelStatus['recovery'] ?? [];
$integratedTunnelZones = $cloudflareState['miniapps_zones'] ?? [];
$integratedTunnelVaults = $cloudflareState['vault_profiles'] ?? [];
$integratedTunnelPublicationOp = $cloudflareResults['inspect_publication'] ?? [];
$integratedTunnelPreview = $integratedTunnelPublicationOp['result'] ?? [];
$integratedTunnelBackups = $cloudflareState['rollback_previews'] ?? [];
$integratedTunnelChecks = $cloudflareResults['diagnose']['checks'] ?? [];
$integratedTunnelRevision = $cloudflareState['revision'] ?? '';
$integratedTunnelUrl = $sectionUrl('tuneis');
$integratedTunnelCloudflareUrl = $sectionUrl('cloudflare');
$integratedTunnelErrors = array_unique([
    'status' => $cloudflareState['error'] ?? '',
    'configuration' => $cloudflareState['configuration_issue']['message'] ?? '',
    'catalog' => $cloudflareState['catalog_issue']['message'] ?? '',
    'tunnel' => $integratedTunnelStatus['last_error'] ?? '',
]);
$integratedTunnelIsProvisioned = ($integratedTunnelStatus['provisioned'] ?? false) === true;
$integratedTunnelCanInspect = $integratedTunnelRevision !== '' && ($cloudflareState['daemon_running'] ?? false)
    && ($integratedTunnelStatus['configured'] ?? false) && ($integratedTunnelStatus['cloudflared_available'] ?? false);
$integratedTunnelOperationLabels = [
    'miniapps_bind' => 'Vincular hostname',
    'configure' => 'Salvar configuração legada',
    'inspect_publication' => 'Consultar publicação',
    'provision' => 'Provisionar publicação',
    'adopt_publication' => 'Reutilizar Tunnel',
    'rollback_publication' => 'Restaurar publicação',
];
$integratedTunnelOperations = array_filter(
    array_intersect_key($cloudflareResults, $integratedTunnelOperationLabels),
    static fn (array $operation): bool => isset($operation['operation_id'], $operation['state'])
);
$integratedTunnelStateLabel = static fn (string $state): string => match ($state) {
    'queued', 'pending' => 'Aguardando',
    'running' => 'Em andamento',
    'ok', 'succeeded' => 'Concluído',
    'failed', 'error' => 'Falhou',
    'interrupted' => 'Interrompido',
    'cancelled' => 'Cancelado',
    default => $state,
};
$integratedTunnelForm = static function (string $action) use ($csrf, $integratedTunnelRevision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($integratedTunnelRevision) ?>">
    <input type="hidden" name="action" value="cloudflare:<?= $escape($action) ?>">
<?php };
$integratedTunnelRows = static function (array $rows) use ($escape): void { ?>
    <dl class="detail-list">
        <?php foreach ($rows as $label => $value) : ?>
            <div class="detail-row">
                <dt><?= $escape($label) ?></dt>
                <dd><?= $escape($value) ?></dd>
            </div>
        <?php endforeach; ?>
    </dl>
<?php };
?>
<section class="panel cloudflare-panel cloudflare-status-panel" id="integrated-tunnel-status" data-portal-fragment="integrated-tunnel-status" aria-labelledby="integrated-tunnel-status-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="integrated-tunnel-status-title">Túnel da instância</h2>
    </header>
    <?php foreach ($integratedTunnelErrors as $source => $error) : ?>
        <?php renderPortalMessage('error', $error, 'cloudflare:' . $source); ?>
    <?php endforeach; ?>
    <?php $integratedTunnelRows([
        'Hostname público' => ($integratedTunnelSettings['hostname'] ?? '') ?: 'A configurar',
        'Gateway HTTPS' => ($integratedTunnelGateway['ready'] ?? false) ? 'Pronto' : 'Aguardando',
        'Daemon' => ($cloudflareState['daemon_running'] ?? false) ? 'Em execução' : 'Indisponível',
        'Tunnel' => match (true) {
            ($integratedTunnelStatus['provisioned'] ?? false) === true => 'Provisionado',
            ($integratedTunnelStatus['configured'] ?? false) === true => 'Configurado',
            default => 'A configurar',
        },
        'Conector' => match (true) {
            ($integratedTunnelStatus['connected'] ?? false) === true => 'Conectado',
            isset($integratedTunnelRecovery['retry_in_seconds']) => 'Nova tentativa em ' . (int) $integratedTunnelRecovery['retry_in_seconds'] . ' s',
            ($integratedTunnelStatus['running'] ?? false) === true => 'Aguardando conexão',
            default => 'Parado',
        },
        'Configuração da origem' => ($integratedTunnelStatus['ingress_ready'] ?? false) ? 'Confirmada' : 'Aguardando confirmação',
        'Sondagem HTTPS local' => $integratedTunnelGatewayHealth['origin']['detail'] ?? 'Aguardando',
        'Sondagem HTTPS pública' => match ($integratedTunnelGatewayHealth['public']['state'] ?? '') {
            'ok' => 'Confirmada',
            'error' => $integratedTunnelGatewayHealth['public']['detail'] ?? 'Indisponível',
            default => 'Aguardando',
        },
    ]); ?>
</section>

<section class="panel cloudflare-panel" id="integrated-tunnel-bind" data-portal-fragment="integrated-tunnel-bind" aria-labelledby="integrated-tunnel-bind-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="integrated-tunnel-bind-title">Hostname do túnel da instância</h2>
    </header>
    <?php if ($integratedTunnelZones === []) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Cadastre uma zona e um hostname em <a href="<?= $escape($integratedTunnelCloudflareUrl) ?>">Cloudflare</a> para vincular a publicação.</p>
        </div>
    <?php else : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
            <?php $integratedTunnelForm('miniapps_bind'); ?>
            <div class="form-fields cloudflare-fields">
                <label class="cloudflare-field">
                    <span>Zona do catálogo</span>
                    <select name="zone_alias" required>
                        <option value="" disabled<?= empty($integratedTunnelSettings['catalog_zone_alias']) ? ' selected' : '' ?>>Selecione a zona</option>
                        <?php foreach ($integratedTunnelZones as $zone) : ?>
                            <option value="<?= $escape($zone['alias']) ?>"<?= ($integratedTunnelSettings['catalog_zone_alias'] ?? '') === $zone['alias'] ? ' selected' : '' ?>><?= $escape($zone['domain'] . ' · ' . $zone['account']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-field">
                    <span>Hostname público</span>
                    <?php if ($integratedTunnelIsProvisioned) : ?>
                        <input type="hidden" name="hostname" value="<?= $escape($integratedTunnelSettings['hostname'] ?? '') ?>">
                        <input value="<?= $escape($integratedTunnelSettings['hostname'] ?? '') ?>" disabled>
                    <?php else : ?>
                        <input name="hostname" list="integrated-tunnel-hostnames" value="<?= $escape($integratedTunnelSettings['hostname'] ?? '') ?>" placeholder="apps.exemplo.com" maxlength="253" autocomplete="off" spellcheck="false" required>
                        <datalist id="integrated-tunnel-hostnames">
                            <?php foreach (($cloudflareState['miniapps_hostnames'] ?? []) as $candidate) : ?>
                                <option value="<?= $escape($candidate['hostname']) ?>"><?= $escape($candidate['zone']) ?></option>
                            <?php endforeach; ?>
                        </datalist>
                    <?php endif; ?>
                </label>
                <?php if ($integratedTunnelIsProvisioned) : ?>
                    <p class="cloudflare-help">Preserve o hostname para manter os links públicos que usam esse endereço.</p>
                <?php else : ?>
                    <label class="cloudflare-confirmation cloudflare-field-wide">
                        <input type="checkbox" name="register_hostname" value="1">
                        <span>Cadastrar o hostname na zona selecionada se ainda estiver disponível.</span>
                    </label>
                <?php endif; ?>
                <label class="cloudflare-confirmation cloudflare-field-wide">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Autorizo vincular este hostname e suas referências KeePass à publicação da instância.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button" type="submit"<?= $integratedTunnelRevision === '' ? ' disabled' : '' ?>>Vincular hostname</button>
            </footer>
        </form>
    <?php endif; ?>
    <?php if (($integratedTunnelStatus['configured'] ?? false) && empty($integratedTunnelSettings['catalog_zone_alias']) && $integratedTunnelVaults !== []) : ?>
        <details class="cloudflare-block">
            <summary>Configuração da publicação legada</summary>
            <form method="post" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
                <?php $integratedTunnelForm('configure'); ?>
                <div class="form-fields cloudflare-fields">
                    <?php foreach (['account_id' => 'Account ID', 'zone_id' => 'Zone ID', 'hostname' => 'Hostname público'] as $field => $label) : ?>
                        <label class="cloudflare-field">
                            <span><?= $escape($label) ?></span>
                            <?php if ($integratedTunnelIsProvisioned) : ?>
                                <input type="hidden" name="<?= $escape($field) ?>" value="<?= $escape($integratedTunnelSettings[$field] ?? '') ?>">
                                <input value="<?= $escape($integratedTunnelSettings[$field] ?? '') ?>" disabled>
                            <?php else : ?>
                                <input name="<?= $escape($field) ?>" value="<?= $escape($integratedTunnelSettings[$field] ?? '') ?>" autocomplete="off" required>
                            <?php endif; ?>
                        </label>
                    <?php endforeach; ?>
                    <label class="cloudflare-field">
                        <span>Perfil KeePass</span>
                        <select name="credential_profile" required>
                            <option value="" disabled>Selecione o perfil</option>
                            <?php foreach ($integratedTunnelVaults as $profile) : ?>
                                <option value="<?= $escape($profile) ?>"<?= ($integratedTunnelSettings['credential_profile'] ?? '') === $profile ? ' selected' : '' ?>><?= $escape($profile) ?></option>
                            <?php endforeach; ?>
                        </select>
                    </label>
                    <label class="cloudflare-field cloudflare-field-wide">
                        <span>Entrada KeePass com o API Token</span>
                        <input name="credential_entry_path" value="<?= $escape($integratedTunnelSettings['credential_entry_path'] ?? '') ?>" maxlength="512" autocomplete="off" required>
                    </label>
                    <label class="cloudflare-confirmation cloudflare-field-wide">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span>Autorizo atualizar a referência KeePass da publicação existente.</span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button cloudflare-secondary-button" type="submit"<?= $integratedTunnelRevision === '' ? ' disabled' : '' ?>>Salvar configuração legada</button>
                </footer>
            </form>
        </details>
    <?php endif; ?>
</section>

<section class="panel cloudflare-panel" id="integrated-tunnel-publication" data-portal-fragment="integrated-tunnel-publication" aria-labelledby="integrated-tunnel-publication-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="integrated-tunnel-publication-title">Preparar ou recuperar publicação</h2>
    </header>
    <?php if (!($integratedTunnelStatus['cloudflared_available'] ?? false)) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Configure o executável em <a href="<?= $escape($integratedTunnelCloudflareUrl) ?>">Cloudflare</a> antes de preparar a publicação.</p>
        </div>
    <?php endif; ?>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
        <?php $integratedTunnelForm('inspect_publication'); ?>
        <div class="form-fields">
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo iniciar o Gateway e o serviço do Tunnel, se necessário.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit"<?= $integratedTunnelCanInspect ? '' : ' disabled' ?>>Consultar publicação</button>
        </footer>
    </form>
    <?php if ($integratedTunnelPreview !== []) : ?>
        <?php
        $integratedTunnelIsExisting = ($integratedTunnelPreview['status'] ?? '') === 'existing';
        $integratedTunnelPreviewId = $integratedTunnelIsExisting ? ($integratedTunnelPreview['preview_id'] ?? '') : ($integratedTunnelPublicationOp['operation_id'] ?? '');
        ?>
        <div class="cloudflare-block">
            <h3><?= $integratedTunnelIsExisting ? 'Publicação existente' : 'Nova publicação' ?></h3>
            <?php $integratedTunnelRows(array_merge([
                'Hostname público' => $integratedTunnelPreview['hostname'] ?? '',
                'Origem do Gateway' => $integratedTunnelPreview['new_origin'] ?? '',
            ], $integratedTunnelIsExisting ? [
                'Tunnel existente' => ($integratedTunnelPreview['tunnel_name'] ?? '') . ' · ' . ($integratedTunnelPreview['tunnel_id'] ?? ''),
                'Origem atual' => ($integratedTunnelPreview['current_origin'] ?? '') ?: 'Sem origem',
                'DNS' => ($integratedTunnelPreview['dns_action'] ?? '') === 'reuse' ? 'Reutilizar CNAME existente' : 'Criar CNAME',
            ] : [])); ?>
        </div>
        <?php if ($integratedTunnelPreviewId !== '' && in_array($integratedTunnelPreview['status'] ?? '', ['existing', 'new'], true)) : ?>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
                <?php $integratedTunnelForm($integratedTunnelIsExisting ? 'adopt_publication' : 'provision'); ?>
                <input type="hidden" name="preview_id" value="<?= $escape($integratedTunnelPreviewId) ?>">
                <div class="form-fields">
                    <label class="cloudflare-confirmation">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span><?= $integratedTunnelIsExisting ? 'Autorizo reutilizar o Tunnel e atualizar a origem HTTPS.' : 'Autorizo criar o Tunnel, a rota e o registro DNS.' ?></span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button" type="submit"><?= $integratedTunnelIsExisting ? 'Reutilizar Tunnel' : 'Provisionar publicação' ?></button>
                </footer>
            </form>
        <?php endif; ?>
    <?php endif; ?>
    <?php if ($integratedTunnelBackups !== []) : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
            <?php $integratedTunnelForm('rollback_publication'); ?>
            <div class="form-fields">
                <label class="cloudflare-field">
                    <span>Publicação anterior</span>
                    <select name="preview_id" required>
                        <option value="" selected disabled>Selecione uma recuperação</option>
                        <?php foreach ($integratedTunnelBackups as $backup) : ?>
                            <option value="<?= $escape($backup['preview_id']) ?>"><?= $escape($backup['hostname'] . ' · ' . $backup['tunnel_name'] . ' · ' . substr($backup['preview_id'], 0, 8)) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Autorizo restaurar a configuração anterior desta publicação.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button cloudflare-secondary-button" type="submit">Restaurar publicação anterior</button>
            </footer>
        </form>
    <?php endif; ?>
</section>

<section class="panel cloudflare-panel" id="integrated-tunnel-operations" data-portal-fragment="integrated-tunnel-operations" aria-labelledby="integrated-tunnel-operations-title"<?= $integratedTunnelOperations === [] ? ' hidden' : '' ?>>
    <header class="panel-header">
        <?= $icon('clock') ?>
        <h2 id="integrated-tunnel-operations-title">Operações recentes</h2>
    </header>
    <?php foreach (array_reverse($integratedTunnelOperations, true) as $action => $operation) : ?>
        <div class="cloudflare-block">
            <h3><?= $escape($integratedTunnelOperationLabels[$action]) ?></h3>
            <?php if (in_array($operation['state'], ['queued', 'running'], true)) : ?>
                <?php $portalOperationProgress($operation, $integratedTunnelStateLabel($operation['state'])); ?>
                <form method="post" action="<?= $escape($integratedTunnelUrl) ?>" hidden data-portal-form data-portal-poll
                      data-portal-notification-key="cloudflare:<?= $escape($action) ?>">
                    <?php $integratedTunnelForm('operation_status'); ?>
                    <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
                    <button class="primary-button cloudflare-secondary-button" type="submit">Atualizar estado</button>
                </form>
            <?php else : ?>
                <p class="cloudflare-help"><?= $escape($integratedTunnelStateLabel($operation['state'])) ?></p>
            <?php endif; ?>
        </div>
    <?php endforeach; ?>
</section>

<section class="panel cloudflare-panel" id="integrated-tunnel-diagnostics" data-portal-fragment="integrated-tunnel-diagnostics" aria-labelledby="integrated-tunnel-diagnostics-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="integrated-tunnel-diagnostics-title">Diagnóstico</h2>
    </header>
    <?php if ($integratedTunnelChecks !== []) : ?>
        <dl class="detail-list">
            <?php foreach ($integratedTunnelChecks as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd><?= $escape($integratedTunnelStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?><?php if (!empty($check['action'])) : ?><br><span class="cloudflare-help"><?= $escape($check['action']) ?></span><?php endif; ?></dd>
                </div>
            <?php endforeach; ?>
        </dl>
    <?php endif; ?>
    <form method="post" class="form-footer" action="<?= $escape($integratedTunnelUrl) ?>" data-portal-form>
        <?php $integratedTunnelForm('diagnose'); ?>
        <button class="primary-button cloudflare-secondary-button" type="submit">Executar diagnóstico</button>
    </form>
</section>
