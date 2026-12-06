<?php

declare(strict_types=1);

if ($publicHostsError !== null) {
    renderPortalMessage('error', $publicHostsError, 'hosts-catalog', fallback: true);
    return;
}

$hostsUrl = $sectionUrl('hosts');
$hosts = $publicHostsState['hosts'] ?? [];
$routes = $publicHostsState['tunnel_routes'] ?? [];
$bindings = $publicHostsState['bindings'] ?? [];
$services = ['web-ui' => 'Web UI', 'mini-apps' => 'Mini Apps', 'callbacks' => 'OAuth remoto', 'webhooks' => 'Webhooks'];
$scopes = ['server' => 'Servidor', 'server_local_address' => 'Servidor · endereço local',
    'server_public_address' => 'Servidor · endereço público', 'external_browser' => 'Navegador externo · confirmação do operador'];
$revision = (string) ($publicHostsState['revision'] ?? '');
$fields = static function (string $action = '') use ($csrf, $revision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <?php if ($action !== '') : ?><input type="hidden" name="action" value="hosts:<?= $escape($action) ?>"><?php endif; ?>
<?php };
$hostOptions = static function () use ($hosts, $escape): void {
    foreach ($hosts as $host) : ?>
        <option value="<?= $escape($host['alias']) ?>"><?= $escape($host['alias'] . ' · ' . $host['origin']) ?></option>
    <?php endforeach;
};

$renderContentPanel('hosts-catalog', 'globe', 'Endereços cadastrados', static function () use (
    $hosts, $routes, $publicHostsState, $hostsUrl, $fields, $renderCatalogTable, $services, $scopes, $escape
): void {
    $aliasFormat = 'Use de 1 a 64 caracteres, começando por uma letra minúscula (a–z) ou um número (0–9). Depois, também são permitidos hífens (-) e sublinhados (_). Um exemplo válido é akuma-web.';
    $rows = array_map(static fn (array $host): array => [
        ...$host, 'id' => 'host-' . $host['alias'], 'label' => $host['alias'],
        'details' => [$host['origin'], $host['access']['type'] === 'tunnel' ? 'Túnel · ' . $host['access']['tunnel_alias'] : 'Acesso direto'],
    ], $hosts);
    if ($rows === []) : ?>
        <div class="form-fields"><p>Cadastre um endereço direto ou vincule uma rota de túnel.</p></div>
    <?php endif;
    $renderCatalogTable('hosts-catalog-title', 'Host', $rows, renderStatus: static function (array $row) use ($services, $scopes, $escape): void {
        if ($row['state'] === 'pending') : ?>
            <p><?= $escape($row['message']) ?></p>
        <?php endif; ?>
        <?php if ($row['evidence'] === [] && $row['state'] !== 'pending') : ?>
            <span>Aguardando validação</span>
        <?php endif; ?>
        <?php if ($row['evidence'] !== []) : ?>
            <ul>
                <?php foreach ($row['evidence'] as $result) : ?>
                    <li>
                        <strong><?= $escape($services[$result['service']]) ?></strong>
                        <small class="catalog-row-detail"><?= $escape($scopes[$result['scope']] ?? '') ?></small>
                        <?= $escape($result['message']) ?>
                    </li>
                <?php endforeach; ?>
            </ul>
        <?php endif;
    });
    foreach (['direct' => 'Cadastrar host direto', 'tunnel' => 'Vincular rota de túnel'] as $type => $label) : ?>
        <details class="form-fields">
            <summary><?= $escape($label) ?></summary>
            <?php if ($type === 'tunnel' && $routes === []) : ?>
                <p><?= $escape($publicHostsState['tunnel_issue'] ?? 'Cadastre uma rota na tela Túneis.') ?></p>
            <?php else : ?>
                <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields">
                    <?php $fields('save'); ?>
                    <input type="hidden" name="source" value="<?= $escape($type) ?>">
                    <label class="form-field"><span>Alias</span>
                        <input name="alias" pattern="[a-z0-9][a-z0-9_\-]{0,63}" maxlength="64" required
                               title="<?= $escape($aliasFormat) ?>" data-portal-pattern-message="<?= $escape($aliasFormat) ?>">
                    </label>
                    <?php if ($type === 'direct') : ?>
                        <label class="form-field"><span>Endereço HTTPS</span>
                            <input type="url" name="origin" placeholder="https://painel.example.com" required>
                        </label>
                    <?php else : ?>
                        <label class="form-field"><span>Rota cadastrada</span>
                            <select name="tunnel_route" required>
                                <option value="">Selecione uma rota</option>
                                <?php foreach ($routes as $route) : ?>
                                    <option value="<?= $escape($route['tunnel_alias'] . '|' . $route['hostname']) ?>">
                                        <?= $escape($route['hostname'] . ' · ' . $route['tunnel_alias']) ?>
                                    </option>
                                <?php endforeach; ?>
                            </select>
                        </label>
                    <?php endif; ?>
                    <footer class="form-footer"><button class="primary-button" type="submit">Salvar host</button></footer>
                </form>
            <?php endif; ?>
        </details>
    <?php endforeach;
});

$renderContentPanel('hosts-defaults', 'globe', 'Padrões por serviço', static function () use (
    $hosts, $bindings, $services, $hostOptions, $hostsUrl, $fields, $escape
): void { ?>
    <dl class="detail-list detail-list-plain">
        <?php foreach ($services as $key => $label) : ?>
            <div class="detail-row"><dt><?= $escape($label) ?></dt>
                <dd><?= $escape($bindings[$key]['preferred_host'] ?? 'Sem padrão') ?></dd></div>
        <?php endforeach; ?>
    </dl>
    <?php if ($hosts !== []) : ?>
        <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields">
            <?php $fields('set_default'); ?>
            <label class="form-field"><span>Serviço</span><select name="service" required>
                <?php foreach ($services as $key => $label) : ?>
                    <option value="<?= $escape($key) ?>"><?= $escape($label) ?></option>
                <?php endforeach; ?>
            </select></label>
            <label class="form-field"><span>Host padrão</span><select name="host">
                <option value="">Sem padrão</option>
                <?php $hostOptions(); ?>
            </select></label>
            <footer class="form-footer"><button class="primary-button" type="submit">Salvar padrão</button></footer>
        </form>
    <?php endif;
});

$external = $publicHostsResults['start_external'] ?? null;
if ($hosts !== []) {
    $renderContentPanel('hosts-validation', 'activity', 'Validação de rotas', static function () use (
        $external, $services, $hostOptions, $hostsUrl, $fields, $escape
    ): void { ?>
        <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields"
              data-portal-pending="Verificando rota…">
            <?php $fields(); ?>
            <label class="form-field"><span>Host</span><select name="alias" required><?php $hostOptions(); ?></select></label>
            <label class="form-field"><span>Rota</span><select name="service" required>
                <?php foreach (['web-ui' => '/', 'mini-apps' => '/a/', 'callbacks' => '/oauth/'] as $key => $route) : ?>
                    <option value="<?= $escape($key) ?>"><?= $escape($services[$key] . ' · ' . $route) ?></option>
                <?php endforeach; ?>
            </select></label>
            <footer class="form-footer">
                <button class="primary-button" type="submit" name="action" value="hosts:probe">Testar do servidor</button>
                <button class="primary-button secondary-button" type="submit" name="action" value="hosts:start_external">Gerar link externo</button>
            </footer>
        </form>
        <?php if (is_array($external) && ($external['expires_at'] ?? 0) > time()
            && str_starts_with($external['url'] ?? '', 'https://')) : ?>
            <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields">
                <?php $fields('confirm_external'); ?>
                <?php foreach (['alias', 'service', 'nonce'] as $key) : ?>
                    <input type="hidden" name="<?= $escape($key) ?>" value="<?= $escape($external[$key]) ?>">
                <?php endforeach; ?>
                <p>Abra o link em um navegador fora da rede do servidor. O link expira em dois minutos.</p>
                <a href="<?= $escape($external['url']) ?>" target="_blank" rel="noopener noreferrer">
                    <?= $escape($external['alias'] . ' · ' . $services[$external['service']]) ?>
                </a>
                <label><input type="checkbox" name="confirm" value="1" required> Abri o link fora da rede do servidor</label>
                <footer class="form-footer"><button class="primary-button" type="submit">Confirmar teste externo</button></footer>
            </form>
        <?php endif;
    });
}

$preview = $publicHostsResults['preview_import'] ?? null;
$renderContentPanel('hosts-import', 'update', 'Importação de endereços existentes', static function () use (
    $preview, $hostsUrl, $fields, $escape
): void { ?>
    <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields">
        <?php $fields('preview_import'); ?>
        <footer class="form-footer"><button class="primary-button secondary-button" type="submit">Preparar prévia</button></footer>
    </form>
    <?php if ($preview !== null) : ?>
        <form action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form class="form-fields">
            <?php $fields('apply_import'); ?>
            <input type="hidden" name="preview_id" value="<?= $escape($preview['preview_id']) ?>">
            <?php if ($preview['candidates'] === []) : ?>
                <p>Nenhum endereço da Web UI a importar.</p>
            <?php else : ?>
                <ul>
                    <?php foreach ($preview['candidates'] as $candidate) : ?>
                        <li><?= $escape($candidate['alias'] . ' · ' . $candidate['origin']) ?></li>
                    <?php endforeach; ?>
                </ul>
            <?php endif; ?>
            <?php foreach ($preview['warnings'] as $warning) : ?><p><?= $escape($warning['message']) ?></p><?php endforeach; ?>
            <?php if ($preview['changed']) : ?>
                <label><input type="checkbox" name="confirm" value="1" required> Confirmei os endereços da prévia</label>
                <footer class="form-footer"><button class="primary-button" type="submit">Importar hosts</button></footer>
            <?php endif; ?>
        </form>
    <?php endif;
});
