<?php

declare(strict_types=1);

$cloudflareTabs = [
    'executavel' => ['label' => 'Executável', 'icon' => 'terminal', 'view' => 'cloudflare-executable.php'],
    'contas' => ['label' => 'Contas e Zonas', 'icon' => 'vault', 'view' => 'cloudflare-accounts.php'],
    'tuneis' => ['label' => 'Túneis e rotas', 'icon' => 'globe', 'view' => 'cloudflare-routes.php'],
];
$cloudflareTab ??= 'executavel';
$cloudflareFragments = isset($portalResponse) && !($portalResponse['navigation'] ?? false)
    ? $portalResponse['fragments']
    : null;
$cloudflareUrl = static fn (string $tab): string => $sectionUrl('cloudflare') . '&tab=' . rawurlencode($tab);
require __DIR__ . '/cloudflare-view-components.php';
$vaultProfiles = $cloudflareState['vault_profiles'] ?? [];

$cloudflareHostnameForm = static function (string $tab, string $revision, array $zones) use ($cloudflareUrl, $cloudflareForm, $escape): void { ?>
    <form class="cloudflare-action-form" id="cloudflare-hostname-form-<?= $escape($tab) ?>" method="post" action="<?= $escape($cloudflareUrl($tab)) ?>" data-portal-form>
        <?php $cloudflareForm('save_hostname', $revision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="cloudflare-field"><span>Hostname</span><input name="hostname" placeholder="painel.exemplo.com.br" required maxlength="253" autocomplete="off" spellcheck="false"></label>
            <label class="cloudflare-field">
                <span>Zona</span>
                <select name="zone" required>
                    <option value="" selected disabled>Selecione uma zona</option>
                    <?php foreach ($zones as $zone) : ?>
                        <option value="<?= $escape($zone['alias']) ?>"><?= $escape($zone['domain']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        </div>
        <footer class="form-footer"><button class="primary-button" type="submit">Cadastrar hostname</button></footer>
    </form>
<?php };

$cloudflareDetails = static function (array $rows) use ($escape): void { ?>
    <dl class="detail-list detail-list-plain">
        <?php foreach ($rows as $label => $value) : ?>
            <div class="detail-row">
                <dt><?= $escape($label) ?></dt>
                <dd><?= $escape($value) ?></dd>
            </div>
        <?php endforeach; ?>
    </dl>
<?php };

?>
<div class="cloudflare-tabs" data-portal-tabs>
    <div class="cloudflare-tablist" role="tablist" aria-label="Opções de Cloudflare">
        <?php foreach ($cloudflareTabs as $tab => $definition) : ?>
            <a class="cloudflare-tab" id="cloudflare-tab-<?= $escape($tab) ?>" href="<?= $escape($cloudflareUrl($tab)) ?>"
               role="tab" aria-selected="<?= $cloudflareTab === $tab ? 'true' : 'false' ?>"
               aria-controls="cloudflare-panel-<?= $escape($tab) ?>" data-portal-tab="<?= $escape($tab) ?>">
                <?= $icon($definition['icon']) ?>
                <span><?= $escape($definition['label']) ?></span>
            </a>
        <?php endforeach; ?>
    </div>
    <div id="cloudflare-notice" data-portal-fragment="cloudflare-notice" hidden>
        <?php renderPortalMessage('error', $cloudflareError, 'cloudflare-configuration'); ?>
    </div>
    <?php foreach ($cloudflareTabs as $tab => $definition) : ?>
        <?php if ($cloudflareFragments !== null && !in_array('cloudflare-' . $tab, $cloudflareFragments, true)
                  && ($tab !== 'executavel' || !array_filter($cloudflareFragments, static fn (string $id): bool => str_starts_with($id, 'cloudflare-executable-')))) { continue; } ?>
        <?php $isCurrentTab = $cloudflareTab === $tab; ?>
        <div id="cloudflare-panel-<?= $escape($tab) ?>" role="tabpanel" aria-labelledby="cloudflare-tab-<?= $escape($tab) ?>"
             data-portal-panel="<?= $escape($tab) ?>" tabindex="0"<?= $isCurrentTab ? '' : ' hidden' ?>>
            <div class="workspace-panels" id="cloudflare-<?= $escape($tab) ?>" data-portal-fragment="cloudflare-<?= $escape($tab) ?>">
                <?php
                if ($tab === 'contas' || $tab === 'tuneis') {
                    if (!empty($management['error']) || $catalogRevision === '') {
                        renderPortalMessage('error', ($management['error'] ?? '') ?: 'O catálogo Cloudflare está indisponível.', 'cloudflare-catalog', fallback: $isCurrentTab);
                    } elseif ($tab === 'contas' && $vaultProfiles === []) {
                        renderPortalMessage('warning', 'Cadastre um perfil na seção Cofres KeePass para vincular as credenciais.', 'cloudflare-vault-required', fallback: $isCurrentTab);
                    } elseif (!$daemonRunning) {
                        renderPortalMessage('warning', 'Inicie o daemon para executar operações Cloudflare.', 'cloudflare-daemon', fallback: $isCurrentTab);
                    }
                }
                require __DIR__ . '/' . $definition['view'];
                ?>
            </div>
        </div>
    <?php endforeach; ?>
</div>
