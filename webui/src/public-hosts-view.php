<?php

declare(strict_types=1);

if ($publicHostsError !== null) {
    renderPortalMessage('error', $publicHostsError, 'hosts-catalog', fallback: true);
    return;
}

$hostsUrl = $sectionUrl('hosts');
$hosts = $publicHostsState['hosts'] ?? [];
$routes = $publicHostsState['tunnel_routes'] ?? [];
$tunnelIssue = $publicHostsState['tunnel_issue'] ?? null;
$revision = (string) ($publicHostsState['revision'] ?? '');
$aliasFormat = 'Comece o alias com uma letra minúscula (a–z) ou um número (0–9). Use apenas esses caracteres, hífens (-) e sublinhados (_). Um exemplo válido é akuma-web.';
$fields = static function (string $action) use ($csrf, $revision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <input type="hidden" name="action" value="<?= $escape('hosts:' . $action) ?>">
<?php };

$renderContentPanel('hosts-catalog', 'globe', 'Endereços cadastrados', static function () use (
    $hosts, $renderCatalogTable
): void {
    $rows = array_map(static fn (array $host): array => [
        'id' => 'host-' . $host['alias'],
        'label' => $host['alias'],
        'details' => [$host['origin'], $host['access']['type'] === 'tunnel' ? 'Túnel · ' . $host['access']['tunnel_alias'] : 'Acesso direto'],
    ], $hosts);
    if ($rows === []) : ?>
        <div class="form-fields"><p>Nenhum endereço cadastrado.</p></div>
    <?php endif;
    $renderCatalogTable('hosts-catalog-title', 'Host', $rows); ?>
    <footer class="form-footer catalog-footer">
        <button id="hosts-open-tunnel" class="primary-button secondary-button" type="button"
                data-portal-show-dialog="hosts-tunnel-dialog" aria-haspopup="dialog" aria-controls="hosts-tunnel-dialog">Vincular túnel</button>
        <button id="hosts-open-direct" class="primary-button" type="button"
                data-portal-show-dialog="hosts-direct-dialog" aria-haspopup="dialog" aria-controls="hosts-direct-dialog">Cadastrar host direto</button>
    </footer>
<?php }, classes: 'catalog-panel'); ?>

<dialog id="hosts-direct-dialog" data-portal-dialog aria-labelledby="hosts-direct-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="hosts-direct-title">Cadastrar host direto</h2>
    </header>
    <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
          data-portal-refresh-dialog data-portal-pending="Cadastrando host…">
        <?php $fields('save'); ?>
        <div class="portal-dialog-body form-fields">
            <label class="form-field">
                <span>Alias</span>
                <input name="alias" pattern="[a-z0-9][a-z0-9_\-]{0,63}" required autofocus
                       autocomplete="off" autocapitalize="none" spellcheck="false" aria-describedby="hosts-direct-alias-hint"
                       title="<?= $escape($aliasFormat) ?>" data-portal-pattern-message="<?= $escape($aliasFormat) ?>"
                       data-portal-pattern-max-length="64">
            </label>
            <small id="hosts-direct-alias-hint">Até 64 caracteres. Um exemplo válido é akuma-web.</small>
            <label class="form-field">
                <span>Endereço HTTPS</span>
                <input type="url" name="origin" placeholder="https://painel.example.com" required
                       aria-describedby="hosts-direct-origin-hint">
            </label>
            <small id="hosts-direct-origin-hint">Informe a URL HTTPS que já abre a interface web desta instância.</small>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
            <button class="primary-button" type="submit">Cadastrar host</button>
        </footer>
    </form>
</dialog>

<dialog id="hosts-tunnel-dialog" data-portal-dialog aria-labelledby="hosts-tunnel-title">
    <header class="panel-header">
        <?= $icon('server') ?>
        <h2 id="hosts-tunnel-title">Vincular túnel</h2>
    </header>
    <?php if ($routes === []) : ?>
        <div class="portal-dialog-body">
            <p><?= $escape($tunnelIssue ?? 'Cadastre em Túneis uma rota para a interface web desta instância.') ?></p>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Fechar</button>
        </footer>
    <?php else : ?>
        <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
              data-portal-refresh-dialog data-portal-pending="Vinculando túnel…">
            <?php $fields('link_tunnel'); ?>
            <div class="portal-dialog-body form-fields">
                <label class="form-field">
                    <span>Rota do túnel</span>
                    <select name="tunnel_route" required autofocus>
                        <option value="">Selecione uma rota</option>
                        <?php foreach ($routes as $route) : ?>
                            <option value="<?= $escape($route['tunnel_alias'] . '|' . $route['hostname']) ?>">
                                <?= $escape($route['hostname'] . ' · ' . $route['tunnel_alias']) ?>
                            </option>
                        <?php endforeach; ?>
                    </select>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
                <button class="primary-button" type="submit">Vincular túnel</button>
            </footer>
        </form>
    <?php endif; ?>
</dialog>
