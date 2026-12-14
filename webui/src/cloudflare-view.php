<?php

declare(strict_types=1);

$cloudflareTabs = [
    'executavel' => ['label' => 'Executável', 'icon' => 'terminal', 'view' => 'cloudflare-executable.php'],
    'contas' => ['label' => 'Contas e Zonas', 'icon' => 'vault', 'view' => 'cloudflare-accounts.php'],
    'tuneis' => ['label' => 'Túneis', 'icon' => 'tunnel', 'view' => 'tuneis-view.php'],
    'consultas' => ['label' => 'Consultas', 'icon' => 'search', 'view' => 'cloudflare-routes.php'],
    'mcp' => ['label' => 'MCP', 'icon' => 'cloudflare', 'view' => 'cloudflare-mcp.php'],
];
$cloudflareTabFragments = [
    'executavel' => ['cloudflare-executable-current', 'cloudflare-executable-selection',
                     'cloudflare-executable-install', 'cloudflare-executable-diagnostic'],
    'tuneis' => ['cloudflare-tunnels', 'cloudflare-tunnel-editors', 'cloudflare-registered-tunnel-diagnostic'],
    'consultas' => ['cloudflare-remote-tunnels', 'cloudflare-remote-dns', 'cloudflare-remote-delete-confirmation',
                    'cloudflare-remote-tunnel-details'],
];
$cloudflareTab ??= 'executavel';
$cloudflareFragments = isset($portalResponse) && !($portalResponse['navigation'] ?? false)
    ? $portalResponse['fragments']
    : null;
$cloudflareUrl = static fn (string $tab): string => $sectionUrl('cloudflare') . '&tab=' . rawurlencode($tab);
require __DIR__ . '/cloudflare-view-components.php';
$vaultProfiles = $cloudflareState['vault_profiles'] ?? [];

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
        <?php if ($cloudflareFragments !== null && !array_intersect(
            ['cloudflare-' . $tab, ...($cloudflareTabFragments[$tab] ?? [])], $cloudflareFragments
        )) { continue; } ?>
        <?php $isCurrentTab = $cloudflareTab === $tab; ?>
        <div id="cloudflare-panel-<?= $escape($tab) ?>" role="tabpanel" aria-labelledby="cloudflare-tab-<?= $escape($tab) ?>"
             data-portal-panel="<?= $escape($tab) ?>" tabindex="0"<?= $isCurrentTab ? '' : ' hidden' ?>>
            <div class="workspace-panels" id="cloudflare-<?= $escape($tab) ?>" data-portal-fragment="cloudflare-<?= $escape($tab) ?>">
                <?php
                if ($tab === 'executavel' && $cloudflareError === '') {
                    renderPortalMessage('error', $cloudflareState['configuration_issue']['message'] ?? '', 'cloudflare-executable-configuration', fallback: $isCurrentTab);
                }
                if ($tab !== 'executavel') {
                    if (!empty($management['error']) || $catalogRevision === '') {
                        renderPortalMessage('error', ($management['error'] ?? '') ?: 'O catálogo Cloudflare está indisponível.', 'cloudflare-catalog', fallback: $isCurrentTab);
                    } elseif ($tab === 'contas' && $vaultProfiles === []) {
                        renderPortalMessage('warning', 'Cadastre um perfil na seção Cofres KeePass para vincular as credenciais.', 'cloudflare-vault-required', fallback: $isCurrentTab);
                    } elseif ($tab !== 'mcp' && !$daemonRunning) {
                        renderPortalMessage('warning', 'Inicie o daemon para executar operações Cloudflare.', 'cloudflare-daemon', fallback: $isCurrentTab);
                    }
                }
                require __DIR__ . '/' . $definition['view'];
                ?>
            </div>
        </div>
    <?php endforeach; ?>
</div>
