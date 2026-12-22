<?php

declare(strict_types=1);

if ($publicHostsError !== null) {
    renderPortalMessage('error', $publicHostsError, 'hosts-catalog', fallback: true);
    return;
}

$hostsUrl = $sectionUrl('hosts');
$tunnelsUrl = $sectionUrl('cloudflare') . '&tab=tuneis';
$hosts = $publicHostsState['hosts'] ?? [];
$publishedHostApps ??= [];
$revision = (string) ($publicHostsState['revision'] ?? '');
$fields = static function (?string $action = null) use ($csrf, $revision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <?php if ($action !== null) : ?>
        <input type="hidden" name="action" value="<?= $escape('hosts:' . $action) ?>">
    <?php endif; ?>
<?php };
$aliasField = static function (string $id, string $name, string $value = '') use ($escape): void { ?>
    <div class="form-field">
        <label for="<?= $escape($id) ?>">Alias</label>
        <input id="<?= $escape($id) ?>" type="text" name="<?= $escape($name) ?>" value="<?= $escape($value) ?>"
               pattern="[a-z0-9][a-z0-9_\-]{0,63}" required autofocus autocomplete="off" autocapitalize="none"
               spellcheck="false" aria-describedby="<?= $escape('hint-' . $id) ?>"
               data-portal-pattern-message="Comece o alias com uma letra minúscula ou um número. Use letras minúsculas, números, hífens ou sublinhados."
               data-portal-pattern-max-length="64">
        <small class="form-field-hint" id="<?= $escape('hint-' . $id) ?>">Até 64 caracteres. Um exemplo válido é akuma-web.</small>
    </div>
<?php };

foreach ([false, true] as $forApps) :
    if ($forApps) {
        require __DIR__ . '/public-hosts-oauth.php';
    }
    $panelId = $forApps ? 'hosts-mini-apps' : 'hosts-catalog';
    $panelTitle = $forApps ? 'Hosts das Mini Apps' : 'Hosts da Web UI';
    $panelIcon = $forApps ? 'code' : 'globe';
    $openId = $forApps ? 'hosts-open-mini-app' : 'hosts-open-direct';
    $dialogId = $forApps ? 'hosts-mini-app-dialog' : 'hosts-direct-dialog';
    $button = $forApps ? 'Vincular host ao Mini App' : 'Vincular host';
    $panelHosts = array_filter($hosts, static fn (array $host): bool => isset($host['mini_app']) === $forApps);
    $renderContentPanel($panelId, $panelIcon, $panelTitle, static function () use (
        $panelId, $panelHosts, $forApps, $openId, $dialogId, $button, $renderCatalogTable, $tunnelsUrl, $publishedHostApps, $escape, $icon
    ): void {
        $rows = [];
        foreach ($panelHosts as $host) {
            $alias = $host['alias'];
            $tunnel = $host['access']['type'] === 'tunnel';
            $details = [$host['origin']];
            if ($forApps) {
                $details[] = $publishedHostApps[$host['mini_app']] ?? $host['mini_app'];
            }
            if ($tunnel) {
                $details[] = 'Túnel · ' . ($host['name'] ?? $alias);
                $details[] = empty($host['enabled']) ? 'Desativado' : (empty($host['provisioned']) ? 'Aguardando provisionamento' : 'Ativo');
            } else {
                $details[] = 'Acesso direto';
            }
            $rows[] = ['id' => 'host-' . ($tunnel ? 'tunnel-' : '') . $alias, 'label' => $alias, 'details' => $details, 'tunnel' => $tunnel];
        }
        if ($rows === []) : ?>
            <div class="form-fields"><p>Nenhum endereço cadastrado.</p></div>
        <?php endif;
        $renderCatalogTable($panelId . '-title', 'Host', $rows, static function (array $row) use ($tunnelsUrl, $escape, $icon): void {
            $alias = $row['label'];
            if ($row['tunnel']) : ?>
                <a class="primary-button secondary-button catalog-icon-button"
                   href="<?= $escape($tunnelsUrl . '#cloudflare-tunnel-record-' . rawurlencode($alias)) ?>"
                   title="Gerenciar em Túneis" aria-label="<?= $escape('Gerenciar o túnel ' . $alias) ?>"><?= $icon('tunnel') ?></a>
            <?php else :
                foreach (['edit' => ['Editar host', 'secondary'], 'delete' => ['Excluir host', 'danger']] as $action => [$label, $variant]) :
                    $dialog = 'hosts-' . $action . '-' . $alias; ?>
                    <button class="primary-button <?= $escape($variant) ?>-button catalog-icon-button" type="button"
                            id="<?= $escape('hosts-open-' . $action . '-' . $alias) ?>"
                            data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog" aria-controls="<?= $escape($dialog) ?>"
                            title="<?= $escape($label) ?>" aria-label="<?= $escape($label . ' ' . $alias) ?>"><?= $icon($action) ?></button>
                <?php endforeach;
            endif;
        }); ?>
        <footer class="form-footer catalog-footer">
            <button id="<?= $escape($openId) ?>" class="primary-button" type="button"
                    data-portal-show-dialog="<?= $escape($dialogId) ?>" aria-haspopup="dialog"
                    aria-controls="<?= $escape($dialogId) ?>"><?= $escape($button) ?></button>
        </footer>
    <?php }, classes: 'catalog-panel'); ?>

    <dialog id="<?= $escape($dialogId) ?>" data-portal-dialog data-portal-fit-viewport aria-labelledby="<?= $escape($dialogId) ?>-title">
        <header class="panel-header">
            <?= $icon($panelIcon) ?>
            <h2 id="<?= $escape($dialogId) ?>-title"><?= $escape($button) ?></h2>
        </header>
        <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
              data-portal-refresh-dialog data-portal-pending="Vinculando host…">
            <?php $fields($forApps ? 'save_mini_app' : 'save'); ?>
            <div class="portal-dialog-body form-fields">
                <?php $aliasField($forApps ? 'hosts-mini-app-alias' : 'hosts-direct-alias', 'alias'); ?>
                <label class="form-field">
                    <span>Endereço HTTPS</span>
                    <input id="<?= $forApps ? 'hosts-mini-app-origin' : 'hosts-direct-origin' ?>" type="url" name="origin"
                           placeholder="<?= $forApps ? 'https://app.example.com' : 'https://painel.example.com' ?>" required autocomplete="url">
                </label>
                <?php if ($forApps) : ?>
                    <label class="form-field">
                        <span>Mini App publicada</span>
                        <select name="mini_app" required>
                            <option value=""><?= $publishedHostApps === [] ? 'Nenhuma Mini App publicada' : 'Selecione uma Mini App' ?></option>
                            <?php foreach ($publishedHostApps as $slug => $title) : ?>
                                <option value="<?= $escape($slug) ?>"><?= $escape($title) ?></option>
                            <?php endforeach; ?>
                        </select>
                        <small class="form-field-hint">O acesso segue a autenticação definida pela Mini App.</small>
                    </label>
                <?php endif; ?>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
                <button class="primary-button" type="submit"<?= $forApps && $publishedHostApps === [] ? ' disabled' : '' ?>><?= $escape($button) ?></button>
            </footer>
        </form>
    </dialog>
<?php endforeach;

if (!empty($publicHostsState['tunnel_issue'])) {
    renderPortalMessage('warning', $publicHostsState['tunnel_issue'], 'hosts-tunnels');
}

foreach ($hosts as $host) :
    if ($host['access']['type'] !== 'direct') {
        continue;
    }
    $alias = $host['alias'];
    $fallbackFocus = isset($host['mini_app']) ? 'hosts-open-mini-app' : 'hosts-open-direct';
    foreach (['edit' => 'Editar host', 'delete' => 'Excluir host'] as $action => $label) :
        $editing = $action === 'edit';
        $dialog = 'hosts-' . $action . '-' . $alias; ?>
        <dialog id="<?= $escape($dialog) ?>" data-portal-dialog data-portal-fit-viewport
                data-portal-fallback-focus="<?= $escape($fallbackFocus) ?>" aria-labelledby="<?= $escape('title-' . $dialog) ?>">
            <header class="panel-header">
                <?= $icon($action) ?>
                <h2 id="<?= $escape('title-' . $dialog) ?>"><?= $escape($label) ?></h2>
            </header>
            <form class="portal-dialog-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="<?= $editing ? 'Salvando host…' : 'Excluindo host…' ?>">
                <?php $fields($editing ? 'rename' : 'delete'); ?>
                <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                <div class="portal-dialog-body form-fields">
                    <?php if ($editing) :
                        $aliasField('hosts-new-alias-' . $alias, 'new_alias', $alias); ?>
                        <label class="form-field">
                            <span>Endereço HTTPS</span>
                            <input id="<?= $escape('hosts-origin-' . $alias) ?>" type="url" value="<?= $escape($host['origin']) ?>" disabled>
                        </label>
                    <?php else : ?>
                        <p>Excluir <strong><?= $escape($alias) ?></strong> do catálogo de hosts?</p>
                    <?php endif; ?>
                </div>
                <footer class="form-footer">
                    <button class="primary-button secondary-button" type="button" data-portal-close-dialog<?= $editing ? '' : ' autofocus' ?>>Cancelar</button>
                    <button class="primary-button <?= $editing ? '' : 'danger-button' ?>" type="submit"><?= $editing ? 'Salvar' : 'Excluir' ?></button>
                </footer>
            </form>
        </dialog>
    <?php endforeach;
endforeach;
