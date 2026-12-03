<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$zonesByAlias = array_column($management['zones'] ?? [], null, 'alias');
$hostnames = $management['hostnames'] ?? [];
$origins = $management['origins'] ?? [];
$originsByAlias = array_column($origins, null, 'alias');
$tunnels = $management['tunnels'] ?? [];
$tunnelsByAlias = array_column($tunnels, null, 'alias');
$routes = $management['routes'] ?? [];
$boundOrigins = array_column($routes, 'origin');
$boundHostnames = array_column($routes, 'hostname');
$gatewayHostname = $management['gateway']['hostname'] ?? $cloudflareState['settings']['hostname'] ?? '';
$routeUrl = $cloudflareUrl('tuneis');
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

$renderTunnelForm = static function (array $record = []) use (
    $routeUrl, $catalogRevision, $accounts, $cloudflareForm, $escape
): void {
    $alias = $record['alias'] ?? '';
    ?>
    <form class="cloudflare-action-form" id="cloudflare-tunnel-form-<?= $escape($alias === '' ? 'new' : 'edit-' . rawurlencode($alias)) ?>"
          method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
        <?php $cloudflareForm('save_tunnel', $catalogRevision); ?>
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
    <form method="post" action="<?= $escape($routeUrl) ?>" data-portal-form>
        <?php $cloudflareForm($action, $catalogRevision); ?>
        <input type="hidden" name="tunnel" value="<?= $escape($alias) ?>">
        <input type="hidden" name="confirm" value="1">
        <button class="primary-button secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>><?= $escape($label) ?></button>
    </form>
<?php }; ?>

<?php $renderContentPanel('cloudflare-tunnels', 'server', 'Túneis e conectores', static function () use (
    $cloudflareOperations, $accounts, $tunnels, $renderTunnelForm, $escape,
    $isCurrentTab, $connectorAction, $gatewayHostname, $sectionUrl
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'start_connector' => 'Iniciando o conector…', 'stop_connector' => 'Parando o conector…',
        'restart_connector' => 'Reiniciando o conector…',
        ...($accounts === [] ? ['list_tunnels' => 'Consultando túneis na Cloudflare…'] : []),
    ]); ?>
    <?php if ($accounts === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta Cloudflare para adicionar túneis.</p></div>
    <?php else : ?>
        <details class="cloudflare-record" id="cloudflare-tunnel-add"<?= $tunnels === [] ? ' open' : '' ?>>
            <summary>Novo túnel</summary>
            <?php $renderTunnelForm(); ?>
        </details>
    <?php endif; ?>
    <?php foreach ($tunnels as $tunnel) : ?>
        <?php $status = !empty($tunnel['connected'])
            ? 'Conectado'
            : (!empty($tunnel['running']) ? 'Conectando' : (empty($tunnel['tunnel_id']) ? 'A criar' : 'Parado')); ?>
        <details class="cloudflare-record" id="cloudflare-tunnel-record-<?= $escape(rawurlencode($tunnel['alias'])) ?>">
            <summary><?= $escape($tunnel['name']) ?> <small><?= $escape($tunnel['account']) ?> · <?= $escape($status) ?><?= !empty($tunnel['restart_pending']) ? ' · Reinício pendente' : '' ?></small></summary>
            <?php if (!empty($tunnel['restart_pending'])) : ?>
                <?php renderPortalMessage('warning', 'Reinicie o conector ' . $tunnel['name'] . ' para usar a seleção atual de cloudflared.', 'cloudflare-restart-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
            <?php endif; ?>
            <?php if (!empty($tunnel['last_error'])) : ?>
                <?php renderPortalMessage('error', $tunnel['name'] . ' · ' . $tunnel['last_error'], 'cloudflare-tunnel-error-' . $tunnel['alias'], fallback: $isCurrentTab); ?>
            <?php endif; ?>
            <?php $renderTunnelForm($tunnel); ?>
            <div class="form-footer">
                <?php if (!empty($tunnel['running'])) : ?>
                    <?php $connectorAction('stop_connector', $tunnel['alias'], 'Parar conector'); ?>
                    <?php $connectorAction('restart_connector', $tunnel['alias'], 'Reiniciar conector'); ?>
                <?php else : ?>
                    <?php $connectorAction('start_connector', $tunnel['alias'], empty($tunnel['tunnel_id']) ? 'Criar e iniciar conector' : 'Iniciar conector'); ?>
                <?php endif; ?>
            </div>
        </details>
    <?php endforeach; ?>
    <?php if ($gatewayHostname !== '') : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">
            <?= $escape($gatewayHostname) ?> está vinculado à <a href="<?= $escape($sectionUrl('mini-apps')) ?>">publicação de Mini Apps</a>.
        </p></div>
    <?php endif; ?>
<?php }, classes: 'cloudflare-panel'); ?>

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
