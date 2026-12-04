<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$remoteTunnelsUrl = $cloudflareUrl('tuneis');
$remoteTunnels = $cloudflareResults['list_tunnels']['result'] ?? null;
?>

<?php $renderContentPanel('cloudflare-remote-tunnels', 'globe', 'Túneis na Cloudflare', static function () use (
    $cloudflareOperations, $remoteTunnelsUrl, $escape, $cloudflareForm,
    $catalogRevision, $remoteTunnels, $accounts, $daemonRunning, $renderDataTable
): void { ?>
    <?php $cloudflareOperations('tuneis', ['list_tunnels' => 'Consultando túneis na Cloudflare…']); ?>
    <?php if ($accounts === []) : ?>
        <?php if ($catalogRevision !== '') : ?>
            <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta em Contas e Zonas para consultar os túneis.</p></div>
        <?php endif; ?>
        <?php return; ?>
    <?php endif; ?>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form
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
            <?php $renderDataTable(
                ['Nome', 'ID do túnel', 'Configuração'],
                static function () use ($remoteTunnels, $escape): void { ?>
                    <?php foreach ($remoteTunnels['tunnels'] as $remoteTunnel) : ?>
                        <tr>
                            <th scope="row"><?= $escape($remoteTunnel['name']) ?></th>
                            <td><?= $escape($remoteTunnel['tunnel_id']) ?></td>
                            <td>
                                <?= match ($remoteTunnel['config_src'] ?? '') {
                                    'cloudflare' => 'Gerenciado na Cloudflare',
                                    'local' => 'Configuração local',
                                    default => 'Origem da configuração indisponível',
                                } ?>
                                <?php if (!empty($remoteTunnel['reserved'])) : ?>
                                    <small class="catalog-row-detail">Reservado para Mini Apps</small>
                                <?php endif; ?>
                            </td>
                        </tr>
                    <?php endforeach; ?>
                <?php },
                caption: 'Túneis na conta ' . $remoteTunnels['account'],
            ); ?>
        </div>
    <?php endif; ?>
<?php }, classes: 'cloudflare-panel cloudflare-tunnels-panel'); ?>
