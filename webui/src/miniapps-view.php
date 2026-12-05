<?php

declare(strict_types=1);

$miniAppsSettings = $cloudflareState['settings'] ?? [];
$miniAppsTunnel = $cloudflareState['tunnel'] ?? [];
$miniAppsGateway = $cloudflareState['gateway'] ?? [];
$miniAppsGatewayHealth = $miniAppsGateway['publication_health'] ?? [];
$miniAppsTunnelRecovery = $miniAppsTunnel['recovery'] ?? [];
$miniAppsZones = $cloudflareState['miniapps_zones'] ?? [];
$miniAppsVaults = $cloudflareState['vault_profiles'] ?? [];
$miniAppsPublicationOp = $cloudflareResults['inspect_publication'] ?? [];
$miniAppsPreview = $miniAppsPublicationOp['result'] ?? [];
$miniAppsBackups = $cloudflareState['rollback_previews'] ?? [];
$miniAppsChecks = $cloudflareResults['diagnose']['checks'] ?? [];
$miniAppsRevision = $cloudflareState['revision'] ?? '';
$miniAppsUrl = $sectionUrl('mini-apps');
$miniAppsCloudflareUrl = $sectionUrl('cloudflare');
$miniAppsErrors = array_unique([
    'status' => $cloudflareState['error'] ?? '',
    'configuration' => $cloudflareState['configuration_issue']['message'] ?? '',
    'catalog' => $cloudflareState['catalog_issue']['message'] ?? '',
    'tunnel' => $miniAppsTunnel['last_error'] ?? '',
]);
$miniAppsIsProvisioned = ($miniAppsTunnel['provisioned'] ?? false) === true;
$miniAppsCanInspect = $miniAppsRevision !== '' && ($cloudflareState['daemon_running'] ?? false)
    && ($miniAppsTunnel['configured'] ?? false) && ($miniAppsTunnel['cloudflared_available'] ?? false);
$miniAppsOperationLabels = [
    'miniapps_bind' => 'Vincular hostname',
    'configure' => 'Salvar configuração legada',
    'inspect_publication' => 'Consultar publicação',
    'provision' => 'Provisionar publicação',
    'adopt_publication' => 'Reutilizar Tunnel',
    'rollback_publication' => 'Restaurar publicação',
];
$miniAppsOperations = array_filter(
    array_intersect_key($cloudflareResults, $miniAppsOperationLabels),
    static fn (array $operation): bool => isset($operation['operation_id'], $operation['state'])
);
$miniAppsStateLabel = static fn (string $state): string => match ($state) {
    'queued', 'pending' => 'Aguardando',
    'running' => 'Em andamento',
    'ok', 'succeeded' => 'Concluído',
    'failed', 'error' => 'Falhou',
    'interrupted' => 'Interrompido',
    'cancelled' => 'Cancelado',
    default => $state,
};
$miniAppsForm = static function (string $action) use ($csrf, $miniAppsRevision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($miniAppsRevision) ?>">
    <input type="hidden" name="action" value="mini-apps:<?= $escape($action) ?>">
<?php };
$miniAppsRows = static function (array $rows) use ($escape): void { ?>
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
<section class="panel cloudflare-panel cloudflare-status-panel" id="miniapps-status" data-portal-fragment="miniapps-status" aria-labelledby="miniapps-status-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="miniapps-status-title">Publicação das Mini Apps</h2>
    </header>
    <?php foreach ($miniAppsErrors as $source => $error) : ?>
        <?php renderPortalMessage('error', $error, 'mini-apps:' . $source); ?>
    <?php endforeach; ?>
    <?php $miniAppsRows([
        'Hostname público' => ($miniAppsSettings['hostname'] ?? '') ?: 'A configurar',
        'Gateway HTTPS' => ($miniAppsGateway['ready'] ?? false) ? 'Pronto' : 'Aguardando',
        'Daemon' => ($cloudflareState['daemon_running'] ?? false) ? 'Em execução' : 'Indisponível',
        'Tunnel' => match (true) {
            ($miniAppsTunnel['provisioned'] ?? false) === true => 'Provisionado',
            ($miniAppsTunnel['configured'] ?? false) === true => 'Configurado',
            default => 'A configurar',
        },
        'Conector' => match (true) {
            ($miniAppsTunnel['connected'] ?? false) === true => 'Conectado',
            isset($miniAppsTunnelRecovery['retry_in_seconds']) => 'Nova tentativa em ' . (int) $miniAppsTunnelRecovery['retry_in_seconds'] . ' s',
            ($miniAppsTunnel['running'] ?? false) === true => 'Aguardando conexão',
            default => 'Parado',
        },
        'Configuração da origem' => ($miniAppsTunnel['ingress_ready'] ?? false) ? 'Confirmada' : 'Aguardando confirmação',
        'Sondagem HTTPS local' => $miniAppsGatewayHealth['origin']['detail'] ?? 'Aguardando',
        'Sondagem HTTPS pública' => match ($miniAppsGatewayHealth['public']['state'] ?? '') {
            'ok' => 'Confirmada',
            'error' => $miniAppsGatewayHealth['public']['detail'] ?? 'Indisponível',
            default => 'Aguardando',
        },
    ]); ?>
</section>

<section class="panel cloudflare-panel" id="miniapps-bind" data-portal-fragment="miniapps-bind" aria-labelledby="miniapps-bind-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="miniapps-bind-title">Hostname das Mini Apps</h2>
    </header>
    <?php if ($miniAppsZones === []) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Cadastre uma zona e um hostname em <a href="<?= $escape($miniAppsCloudflareUrl) ?>">Cloudflare</a> para vincular a publicação.</p>
        </div>
    <?php else : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
            <?php $miniAppsForm('miniapps_bind'); ?>
            <div class="form-fields cloudflare-fields">
                <label class="cloudflare-field">
                    <span>Zona do catálogo</span>
                    <select name="zone_alias" required>
                        <option value="" disabled<?= empty($miniAppsSettings['catalog_zone_alias']) ? ' selected' : '' ?>>Selecione a zona</option>
                        <?php foreach ($miniAppsZones as $zone) : ?>
                            <option value="<?= $escape($zone['alias']) ?>"<?= ($miniAppsSettings['catalog_zone_alias'] ?? '') === $zone['alias'] ? ' selected' : '' ?>><?= $escape($zone['domain'] . ' · ' . $zone['account']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-field">
                    <span>Hostname público</span>
                    <?php if ($miniAppsIsProvisioned) : ?>
                        <input type="hidden" name="hostname" value="<?= $escape($miniAppsSettings['hostname'] ?? '') ?>">
                        <input value="<?= $escape($miniAppsSettings['hostname'] ?? '') ?>" disabled>
                    <?php else : ?>
                        <input name="hostname" list="miniapps-hostnames" value="<?= $escape($miniAppsSettings['hostname'] ?? '') ?>" placeholder="apps.exemplo.com" maxlength="253" autocomplete="off" spellcheck="false" required>
                        <datalist id="miniapps-hostnames">
                            <?php foreach (($cloudflareState['miniapps_hostnames'] ?? []) as $candidate) : ?>
                                <option value="<?= $escape($candidate['hostname']) ?>"><?= $escape($candidate['zone']) ?></option>
                            <?php endforeach; ?>
                        </datalist>
                    <?php endif; ?>
                </label>
                <?php if ($miniAppsIsProvisioned) : ?>
                    <p class="cloudflare-help">Preserve o hostname para manter os links de Mini Apps e as URIs OAuth que ainda usam esse endereço.</p>
                <?php else : ?>
                    <label class="cloudflare-confirmation cloudflare-field-wide">
                        <input type="checkbox" name="register_hostname" value="1">
                        <span>Cadastrar o hostname na zona selecionada se ainda estiver disponível.</span>
                    </label>
                <?php endif; ?>
                <label class="cloudflare-confirmation cloudflare-field-wide">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Autorizo vincular este hostname e suas referências KeePass à publicação das Mini Apps.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button" type="submit"<?= $miniAppsRevision === '' ? ' disabled' : '' ?>>Vincular hostname</button>
            </footer>
        </form>
    <?php endif; ?>
    <?php if (($miniAppsTunnel['configured'] ?? false) && empty($miniAppsSettings['catalog_zone_alias']) && $miniAppsVaults !== []) : ?>
        <details class="cloudflare-block">
            <summary>Configuração da publicação legada</summary>
            <form method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
                <?php $miniAppsForm('configure'); ?>
                <div class="form-fields cloudflare-fields">
                    <?php foreach (['account_id' => 'Account ID', 'zone_id' => 'Zone ID', 'hostname' => 'Hostname público'] as $field => $label) : ?>
                        <label class="cloudflare-field">
                            <span><?= $escape($label) ?></span>
                            <?php if ($miniAppsIsProvisioned) : ?>
                                <input type="hidden" name="<?= $escape($field) ?>" value="<?= $escape($miniAppsSettings[$field] ?? '') ?>">
                                <input value="<?= $escape($miniAppsSettings[$field] ?? '') ?>" disabled>
                            <?php else : ?>
                                <input name="<?= $escape($field) ?>" value="<?= $escape($miniAppsSettings[$field] ?? '') ?>" autocomplete="off" required>
                            <?php endif; ?>
                        </label>
                    <?php endforeach; ?>
                    <label class="cloudflare-field">
                        <span>Perfil KeePass</span>
                        <select name="credential_profile" required>
                            <option value="" disabled>Selecione o perfil</option>
                            <?php foreach ($miniAppsVaults as $profile) : ?>
                                <option value="<?= $escape($profile) ?>"<?= ($miniAppsSettings['credential_profile'] ?? '') === $profile ? ' selected' : '' ?>><?= $escape($profile) ?></option>
                            <?php endforeach; ?>
                        </select>
                    </label>
                    <label class="cloudflare-field cloudflare-field-wide">
                        <span>Entrada KeePass com o API Token</span>
                        <input name="credential_entry_path" value="<?= $escape($miniAppsSettings['credential_entry_path'] ?? '') ?>" maxlength="512" autocomplete="off" required>
                    </label>
                    <label class="cloudflare-confirmation cloudflare-field-wide">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span>Autorizo atualizar a referência KeePass da publicação existente.</span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button cloudflare-secondary-button" type="submit"<?= $miniAppsRevision === '' ? ' disabled' : '' ?>>Salvar configuração legada</button>
                </footer>
            </form>
        </details>
    <?php endif; ?>
</section>

<section class="panel cloudflare-panel" id="miniapps-publication" data-portal-fragment="miniapps-publication" aria-labelledby="miniapps-publication-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="miniapps-publication-title">Preparar ou recuperar publicação</h2>
    </header>
    <?php if (!($miniAppsTunnel['cloudflared_available'] ?? false)) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Configure o executável em <a href="<?= $escape($miniAppsCloudflareUrl) ?>">Cloudflare</a> antes de preparar a publicação.</p>
        </div>
    <?php endif; ?>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
        <?php $miniAppsForm('inspect_publication'); ?>
        <div class="form-fields">
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo iniciar o Gateway e o serviço do Tunnel, se necessário.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit"<?= $miniAppsCanInspect ? '' : ' disabled' ?>>Consultar publicação</button>
        </footer>
    </form>
    <?php if ($miniAppsPreview !== []) : ?>
        <?php
        $miniAppsIsExisting = ($miniAppsPreview['status'] ?? '') === 'existing';
        $miniAppsPreviewId = $miniAppsIsExisting ? ($miniAppsPreview['preview_id'] ?? '') : ($miniAppsPublicationOp['operation_id'] ?? '');
        ?>
        <div class="cloudflare-block">
            <h3><?= $miniAppsIsExisting ? 'Publicação existente' : 'Nova publicação' ?></h3>
            <?php $miniAppsRows(array_merge([
                'Hostname público' => $miniAppsPreview['hostname'] ?? '',
                'Origem do Gateway' => $miniAppsPreview['new_origin'] ?? '',
            ], $miniAppsIsExisting ? [
                'Tunnel existente' => ($miniAppsPreview['tunnel_name'] ?? '') . ' · ' . ($miniAppsPreview['tunnel_id'] ?? ''),
                'Origem atual' => ($miniAppsPreview['current_origin'] ?? '') ?: 'Sem origem',
                'DNS' => ($miniAppsPreview['dns_action'] ?? '') === 'reuse' ? 'Reutilizar CNAME existente' : 'Criar CNAME',
            ] : [])); ?>
        </div>
        <?php if ($miniAppsPreviewId !== '' && in_array($miniAppsPreview['status'] ?? '', ['existing', 'new'], true)) : ?>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
                <?php $miniAppsForm($miniAppsIsExisting ? 'adopt_publication' : 'provision'); ?>
                <input type="hidden" name="preview_id" value="<?= $escape($miniAppsPreviewId) ?>">
                <div class="form-fields">
                    <label class="cloudflare-confirmation">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span><?= $miniAppsIsExisting ? 'Autorizo reutilizar o Tunnel e atualizar a origem HTTPS.' : 'Autorizo criar o Tunnel, a rota e o registro DNS.' ?></span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button" type="submit"><?= $miniAppsIsExisting ? 'Reutilizar Tunnel' : 'Provisionar publicação' ?></button>
                </footer>
            </form>
        <?php endif; ?>
    <?php endif; ?>
    <?php if ($miniAppsBackups !== []) : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
            <?php $miniAppsForm('rollback_publication'); ?>
            <div class="form-fields">
                <label class="cloudflare-field">
                    <span>Publicação anterior</span>
                    <select name="preview_id" required>
                        <option value="" selected disabled>Selecione uma recuperação</option>
                        <?php foreach ($miniAppsBackups as $backup) : ?>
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

<section class="panel cloudflare-panel" id="miniapps-operations" data-portal-fragment="miniapps-operations" aria-labelledby="miniapps-operations-title"<?= $miniAppsOperations === [] ? ' hidden' : '' ?>>
    <header class="panel-header">
        <?= $icon('clock') ?>
        <h2 id="miniapps-operations-title">Operações recentes</h2>
    </header>
    <?php foreach (array_reverse($miniAppsOperations, true) as $action => $operation) : ?>
        <div class="cloudflare-block">
            <h3><?= $escape($miniAppsOperationLabels[$action]) ?></h3>
            <?php if (in_array($operation['state'], ['queued', 'running'], true)) : ?>
                <?php $portalOperationProgress($operation, $miniAppsStateLabel($operation['state'])); ?>
                <form method="post" action="<?= $escape($miniAppsUrl) ?>" data-portal-form data-portal-poll
                      data-portal-notification-key="mini-apps:<?= $escape($action) ?>">
                    <?php $miniAppsForm('operation_status'); ?>
                    <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
                    <button class="primary-button cloudflare-secondary-button" type="submit">Atualizar estado</button>
                </form>
            <?php else : ?>
                <p class="cloudflare-help"><?= $escape($miniAppsStateLabel($operation['state'])) ?></p>
            <?php endif; ?>
        </div>
    <?php endforeach; ?>
</section>

<section class="panel cloudflare-panel" id="miniapps-diagnostics" data-portal-fragment="miniapps-diagnostics" aria-labelledby="miniapps-diagnostics-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="miniapps-diagnostics-title">Diagnóstico</h2>
    </header>
    <?php if ($miniAppsChecks !== []) : ?>
        <dl class="detail-list">
            <?php foreach ($miniAppsChecks as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd><?= $escape($miniAppsStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?><?php if (!empty($check['action'])) : ?><br><span class="cloudflare-help"><?= $escape($check['action']) ?></span><?php endif; ?></dd>
                </div>
            <?php endforeach; ?>
        </dl>
    <?php endif; ?>
    <form method="post" class="form-footer" action="<?= $escape($miniAppsUrl) ?>" data-portal-form>
        <?php $miniAppsForm('diagnose'); ?>
        <button class="primary-button cloudflare-secondary-button" type="submit">Executar diagnóstico</button>
    </form>
</section>
