<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$selectedAccounts = $management['mcp']['accounts'] ?? [];
$selectedZones = $management['mcp']['zones'] ?? [];
$zonesByAccount = [];
foreach ($management['zones'] ?? [] as $zone) {
    $zonesByAccount[$zone['account']][] = $zone;
}

$renderContentPanel('cloudflare-mcp-scope', 'cloudflare', 'Exposição ao MCP', static function () use (
    $accounts, $selectedAccounts, $selectedZones, $zonesByAccount, $catalogRevision, $cloudflareForm, $cloudflareUrl, $escape
): void { ?>
    <div class="cloudflare-block">
        <?php if ($catalogRevision === '') : ?>
            <p class="cloudflare-help">O catálogo precisa estar disponível para configurar o MCP.</p>
        <?php elseif ($accounts === []) : ?>
            <p class="cloudflare-help">Cadastre uma conta em <a href="<?= $escape($cloudflareUrl('contas')) ?>" data-portal-nav>Contas e Zonas</a> para selecionar o que o MCP pode acessar.</p>
        <?php else : ?>
            <p class="cloudflare-help">Selecione as contas para consulta de túneis e as zonas para operações DNS.</p>
            <form method="post" action="<?= $escape($cloudflareUrl('mcp')) ?>" data-portal-form class="cloudflare-mcp-form">
                <?php $cloudflareForm('save_mcp_scope', $catalogRevision); ?>
                <?php foreach ($accounts as $account) : ?>
                    <?php $key = $account['alias']; ?>
                    <fieldset data-cloudflare-mcp-account>
                        <legend><?= $escape($key) ?></legend>
                        <label>
                            <input type="checkbox" name="accounts[]" value="<?= $escape($key) ?>"<?= in_array($key, $selectedAccounts, true) ? ' checked' : '' ?>>
                            Consultar túneis da conta
                        </label>
                        <?php foreach ($zonesByAccount[$key] ?? [] as $zone) : ?>
                            <label>
                                <input type="checkbox" name="zones[]" value="<?= $escape($zone['alias']) ?>"<?= in_array($zone['alias'], $selectedZones, true) ? ' checked' : '' ?>>
                                <?= $escape($zone['domain']) ?>
                            </label>
                        <?php endforeach; ?>
                    </fieldset>
                <?php endforeach; ?>
                <button type="submit" name="confirm" value="1" class="primary-button" data-portal-pending="Salvando exposição MCP…">Salvar</button>
            </form>
        <?php endif; ?>
    </div>
<?php }, classes: 'catalog-panel'); ?>
