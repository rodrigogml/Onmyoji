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
$aliasField = static function (string $id, string $name, string $value = '') use ($aliasFormat, $escape): void { ?>
    <div class="form-field">
        <label for="<?= $escape($id) ?>">Alias</label>
        <input id="<?= $escape($id) ?>" type="text" name="<?= $escape($name) ?>" value="<?= $escape($value) ?>"
               pattern="[a-z0-9][a-z0-9_\-]{0,63}" required autofocus autocomplete="off" autocapitalize="none"
               spellcheck="false" aria-describedby="<?= $escape('hint-' . $id) ?>" title="<?= $escape($aliasFormat) ?>"
               data-portal-pattern-message="<?= $escape($aliasFormat) ?>" data-portal-pattern-max-length="64">
        <small class="form-field-hint" id="<?= $escape('hint-' . $id) ?>">Até 64 caracteres. Um exemplo válido é akuma-web.</small>
    </div>
<?php };

$renderContentPanel('hosts-catalog', 'globe', 'Endereços cadastrados', static function () use (
    $hosts, $renderCatalogTable, $escape, $icon
): void {
    $rows = array_map(static fn (array $host): array => [
        'id' => 'host-' . $host['alias'],
        'label' => $host['alias'],
        'details' => [$host['origin'], $host['access']['type'] === 'tunnel' ? 'Túnel · ' . $host['access']['tunnel_alias'] : 'Acesso direto'],
        'canEdit' => $host['access']['type'] === 'direct',
    ], $hosts);
    if ($rows === []) : ?>
        <div class="form-fields"><p>Nenhum endereço cadastrado.</p></div>
    <?php endif;
    $renderCatalogTable('hosts-catalog-title', 'Host', $rows, static function (array $row) use ($escape, $icon): void {
        $alias = $row['label'];
        $delete = 'hosts-delete-' . $alias;
        ?>
        <?php if ($row['canEdit']) :
            $edit = 'hosts-edit-' . $alias;
            ?>
            <button class="primary-button secondary-button catalog-icon-button" type="button" id="<?= $escape('hosts-open-edit-' . $alias) ?>"
                    data-portal-show-dialog="<?= $escape($edit) ?>" aria-haspopup="dialog" aria-controls="<?= $escape($edit) ?>"
                    title="Editar host" aria-label="<?= $escape('Editar host ' . $alias) ?>"><?= $icon('edit') ?></button>
        <?php endif; ?>
        <button class="primary-button danger-button catalog-icon-button" type="button" id="<?= $escape('hosts-open-delete-' . $alias) ?>"
                data-portal-show-dialog="<?= $escape($delete) ?>" aria-haspopup="dialog" aria-controls="<?= $escape($delete) ?>"
                title="Excluir host" aria-label="<?= $escape('Excluir host ' . $alias) ?>"><?= $icon('delete') ?></button>
    <?php }); ?>
    <footer class="form-footer catalog-footer">
        <button id="hosts-open-tunnel" class="primary-button secondary-button" type="button"
                data-portal-show-dialog="hosts-tunnel-dialog" aria-haspopup="dialog" aria-controls="hosts-tunnel-dialog">Vincular túnel</button>
        <button id="hosts-open-direct" class="primary-button" type="button"
                data-portal-show-dialog="hosts-direct-dialog" aria-haspopup="dialog" aria-controls="hosts-direct-dialog">Cadastrar host</button>
    </footer>
<?php }, classes: 'catalog-panel'); ?>

<dialog id="hosts-direct-dialog" data-portal-dialog data-portal-fit-viewport aria-labelledby="hosts-direct-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="hosts-direct-title">Cadastrar host</h2>
    </header>
    <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
          data-portal-refresh-dialog data-portal-pending="Cadastrando host…">
        <?php $fields('save'); ?>
        <div class="portal-dialog-body form-fields">
            <?php $aliasField('hosts-direct-alias', 'alias'); ?>
            <div class="form-field">
                <label for="hosts-direct-origin">Endereço HTTPS</label>
                <input id="hosts-direct-origin" type="url" name="origin" placeholder="https://painel.example.com" required
                       autocomplete="url" aria-describedby="hosts-direct-origin-hint">
                <small class="form-field-hint" id="hosts-direct-origin-hint">Informe a URL HTTPS que já abre a interface web desta instância.</small>
            </div>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
            <button class="primary-button" type="submit">Cadastrar host</button>
        </footer>
    </form>
</dialog>

<?php foreach ($hosts as $host) :
    $alias = $host['alias'];
    $delete = 'hosts-delete-' . $alias;
    ?>
    <?php if ($host['access']['type'] === 'direct') :
        $edit = 'hosts-edit-' . $alias;
        ?>
        <dialog id="<?= $escape($edit) ?>" data-portal-dialog data-portal-fit-viewport data-portal-fallback-focus="hosts-open-direct"
                aria-labelledby="<?= $escape('title-' . $edit) ?>">
            <header class="panel-header">
                <?= $icon('edit') ?>
                <h2 id="<?= $escape('title-' . $edit) ?>">Editar host</h2>
            </header>
            <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="Salvando host…">
                <?php $fields('rename'); ?>
                <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                <div class="portal-dialog-body form-fields">
                    <?php $aliasField('hosts-new-alias-' . $alias, 'new_alias', $alias); ?>
                    <div class="form-field">
                        <label for="<?= $escape('hosts-origin-' . $alias) ?>">Endereço HTTPS</label>
                        <input id="<?= $escape('hosts-origin-' . $alias) ?>" type="url" value="<?= $escape($host['origin']) ?>" disabled>
                    </div>
                </div>
                <footer class="form-footer">
                    <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
                    <button class="primary-button" type="submit">Salvar</button>
                </footer>
            </form>
        </dialog>
    <?php endif; ?>

    <dialog id="<?= $escape($delete) ?>" data-portal-dialog data-portal-fallback-focus="hosts-open-direct"
            aria-labelledby="<?= $escape('title-' . $delete) ?>">
        <header class="panel-header">
            <?= $icon('delete') ?>
            <h2 id="<?= $escape('title-' . $delete) ?>">Excluir host</h2>
        </header>
        <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
              data-portal-refresh-dialog data-portal-pending="Excluindo host…">
            <?php $fields('delete'); ?>
            <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
            <div class="portal-dialog-body form-fields">
                <p>Excluir <strong><?= $escape($alias) ?></strong> do catálogo de hosts?</p>
                <?php if ($host['access']['type'] === 'tunnel') : ?>
                    <p>O túnel e a rota continuam gerenciados em <strong>Túneis</strong>.</p>
                <?php endif; ?>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
                <button class="primary-button danger-button" type="submit">Excluir host</button>
            </footer>
        </form>
    </dialog>
<?php endforeach; ?>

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
