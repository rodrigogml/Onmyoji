<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$zones = $management['zones'] ?? [];
$remoteTunnelsUrl = $cloudflareUrl('tuneis');
$remoteTunnels = $cloudflareResults['list_tunnels']['result'] ?? null;
$remoteTunnelsRequest = $cloudflareResults['list_tunnels']['request'] ?? $remoteTunnels ?? [];
$remoteDns = $cloudflareResults['list_dns_records']['result'] ?? null;
$remoteDnsRequest = $cloudflareResults['list_dns_records']['request'] ?? $remoteDns ?? [];
?>

<?php $renderContentPanel('cloudflare-remote-tunnels', 'globe', 'Túneis na Cloudflare', static function () use (
    $cloudflareOperations, $remoteTunnelsUrl, $escape, $cloudflareForm, $icon,
    $catalogRevision, $remoteTunnels, $remoteTunnelsRequest, $accounts, $renderDataTable
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'list_tunnels' => 'Consultando túneis na Cloudflare…',
        'delete_remote_tunnel' => 'Excluindo túnel na Cloudflare…',
    ]); ?>
    <div class="cloudflare-block">
        <p class="cloudflare-help">Cada item é um túnel da conta selecionada e pode atender vários hostnames. A coluna Configuração indica onde ficam as regras, na Cloudflare ou no servidor do conector.</p>
    </div>
    <?php if ($accounts === []) : ?>
        <?php if ($catalogRevision !== '') : ?>
            <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta em Contas e Zonas para consultar os túneis.</p></div>
        <?php endif; ?>
        <?php return; ?>
    <?php endif; ?>
    <form class="cloudflare-action-form" id="cloudflare-remote-tunnels-search" method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form
          data-portal-pending="Consultando túneis na Cloudflare…">
        <?php $cloudflareForm('list_tunnels', $catalogRevision); ?>
        <div class="form-fields">
            <label class="cloudflare-field">
                <span>Conta</span>
                <select name="account" required>
                    <option value="" disabled<?= empty($remoteTunnelsRequest['account']) ? ' selected' : '' ?>>Selecione uma conta</option>
                    <?php foreach ($accounts as $account) : ?>
                        <option value="<?= $escape($account['alias']) ?>"<?= ($remoteTunnelsRequest['account'] ?? '') === $account['alias'] ? ' selected' : '' ?>><?= $escape($account['alias']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="submit">Consultar túneis remotos</button>
        </footer>
    </form>
    <?php if ($remoteTunnels !== null && empty($remoteTunnels['tunnels'])) : ?>
        <?php renderPortalMessage('info', 'Nenhum túnel encontrado na conta ' . ($remoteTunnels['account'] ?? 'consultada') . '.',
                               'cloudflare-remote-tunnels-empty', 'cloudflare:list_tunnels'); ?>
    <?php elseif ($remoteTunnels !== null) : ?>
        <div class="cloudflare-block">
            <?php $renderDataTable(
                ['Nome', 'Estado', 'Configuração', 'Ações'],
                static function () use ($remoteTunnels, $escape, $icon): void { ?>
                    <?php foreach ($remoteTunnels['tunnels'] as $remoteTunnel) : ?>
                        <?php $key = $escape(rawurlencode($remoteTunnel['tunnel_id'])); ?>
                        <tr>
                            <th scope="row">
                                <?= $escape($remoteTunnel['name']) ?>
                                <small class="catalog-row-detail"><?= $escape($remoteTunnel['tunnel_id']) ?></small>
                            </th>
                            <td><?= match ($remoteTunnel['status'] ?? '') {
                                'healthy' => 'Operacional',
                                'degraded' => 'Degradado',
                                'down' => 'Desconectado',
                                'inactive' => 'Inativo',
                                default => 'Indisponível',
                            } ?></td>
                            <td>
                                <?= match ($remoteTunnel['config_src'] ?? '') {
                                    'cloudflare' => 'Gerenciado na Cloudflare',
                                    'local' => 'Configuração local',
                                    default => 'Origem da configuração indisponível',
                                } ?>
                                <?php if (!empty($remoteTunnel['local_alias'])) : ?>
                                    <small class="catalog-row-detail">Associado a <?= $escape($remoteTunnel['local_alias']) ?> no Onmyōji</small>
                                <?php endif; ?>
                                <?php if (!empty($remoteTunnel['reserved']) && empty($remoteTunnel['delete_blocker'])) : ?>
                                    <small class="catalog-row-detail">Reservado para Mini Apps</small>
                                <?php endif; ?>
                                <?php if (!empty($remoteTunnel['delete_blocker'])) : ?>
                                    <small class="catalog-row-detail"><?= $escape($remoteTunnel['delete_blocker']) ?></small>
                                <?php endif; ?>
                            </td>
                            <td>
                                <?php if (!empty($remoteTunnel['delete_ticket'])) : ?>
                                    <div class="catalog-row-actions">
                                        <button class="primary-button catalog-icon-button danger-button" type="button"
                                                id="cloudflare-delete-remote-tunnel-<?= $key ?>" aria-haspopup="dialog"
                                                aria-controls="cloudflare-delete-remote-tunnel-dialog-<?= $key ?>"
                                                data-portal-show-dialog="cloudflare-delete-remote-tunnel-dialog-<?= $key ?>"
                                                title="Excluir túnel na Cloudflare"
                                                aria-label="<?= $escape('Excluir túnel ' . $remoteTunnel['name'] . ' na Cloudflare') ?>"><?= $icon('delete') ?></button>
                                    </div>
                                <?php else : ?>
                                    —
                                <?php endif; ?>
                            </td>
                        </tr>
                    <?php endforeach; ?>
                <?php },
                caption: 'Túneis na conta ' . $remoteTunnels['account'],
                classes: 'catalog-table',
                frameClasses: 'catalog-table-frame',
            ); ?>
        </div>
    <?php endif; ?>

    <?php foreach ($remoteTunnels['tunnels'] ?? [] as $remoteTunnel) : ?>
        <?php if (empty($remoteTunnel['delete_ticket'])) { continue; } ?>
        <?php $key = $escape(rawurlencode($remoteTunnel['tunnel_id'])); ?>
        <dialog class="cloudflare-dialog" id="cloudflare-delete-remote-tunnel-dialog-<?= $key ?>" data-portal-dialog
                aria-labelledby="cloudflare-delete-remote-tunnel-title-<?= $key ?>"
                aria-describedby="cloudflare-delete-remote-tunnel-description-<?= $key ?>">
            <header class="panel-header">
                <?= $icon('delete') ?>
                <h2 id="cloudflare-delete-remote-tunnel-title-<?= $key ?>">Excluir túnel na Cloudflare</h2>
            </header>
            <div class="portal-dialog-body">
                <form class="form-fields cloudflare-fields" id="cloudflare-delete-remote-tunnel-form-<?= $key ?>" method="post"
                      action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form data-portal-refresh-dialog>
                    <?php $cloudflareForm('delete_remote_tunnel', $catalogRevision); ?>
                    <input type="hidden" name="account" value="<?= $escape($remoteTunnels['account']) ?>">
                    <input type="hidden" name="tunnel_id" value="<?= $escape($remoteTunnel['tunnel_id']) ?>">
                    <input type="hidden" name="delete_ticket" value="<?= $escape($remoteTunnel['delete_ticket']) ?>">
                    <input type="hidden" name="confirm" value="1">
                    <div class="cloudflare-help" id="cloudflare-delete-remote-tunnel-description-<?= $key ?>">
                        <p>Excluir o túnel <strong><?= $escape($remoteTunnel['name']) ?></strong> da conta <strong><?= $escape($remoteTunnels['account']) ?></strong>?</p>
                        <p>Os hostnames que apontam para esse túnel podem deixar de responder. Os registros DNS permanecem na Cloudflare.</p>
                    </div>
                </form>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
                <button class="primary-button danger-button" type="submit" form="cloudflare-delete-remote-tunnel-form-<?= $key ?>"
                        data-portal-pending="Excluindo túnel na Cloudflare…">Excluir túnel</button>
            </footer>
        </dialog>
    <?php endforeach; ?>
<?php }, classes: 'cloudflare-panel cloudflare-tunnels-panel', fragment: true); ?>

<?php $renderContentPanel('cloudflare-remote-dns', 'globe', 'Registros DNS na Cloudflare', static function () use (
    $cloudflareOperations, $remoteTunnelsUrl, $escape, $cloudflareForm, $catalogRevision,
    $remoteDns, $remoteDnsRequest, $zones, $renderDataTable
): void { ?>
    <?php $cloudflareOperations('tuneis', ['list_dns_records' => 'Consultando registros DNS…']); ?>
    <div class="cloudflare-block">
        <p class="cloudflare-help">A e AAAA apontam para endereços IP. CNAME aponta para outro nome, como <code>&lt;ID do túnel&gt;.cfargotunnel.com</code>.</p>
    </div>
    <?php if ($zones === []) : ?>
        <?php if ($catalogRevision !== '') : ?>
            <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma zona em Contas e Zonas para consultar seus registros DNS.</p></div>
        <?php endif; ?>
        <?php return; ?>
    <?php endif; ?>
    <?php $recordTypes = ['A', 'AAAA', 'CNAME', 'MX', 'TXT', 'CAA', 'CERT', 'DNSKEY', 'DS', 'HTTPS',
        'LOC', 'NAPTR', 'NS', 'OPENPGPKEY', 'PTR', 'SMIMEA', 'SRV', 'SSHFP', 'SVCB', 'TLSA', 'URI']; ?>
    <form class="cloudflare-action-form" id="cloudflare-dns-search" method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form
          data-portal-pending="Consultando registros DNS…">
        <?php $cloudflareForm('list_dns_records', $catalogRevision); ?>
        <input type="hidden" name="page" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="cloudflare-field">
                <span>Zona</span>
                <select name="zone" required>
                    <option value="" disabled<?= empty($remoteDnsRequest['zone']) ? ' selected' : '' ?>>Selecione uma zona</option>
                    <?php foreach ($zones as $zone) : ?>
                        <option value="<?= $escape($zone['alias']) ?>"<?= ($remoteDnsRequest['zone'] ?? '') === $zone['alias'] ? ' selected' : '' ?>><?= $escape($zone['domain']) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="cloudflare-field">
                <span>Nome do registro</span>
                <input type="search" name="query" value="<?= $escape($remoteDnsRequest['query'] ?? '') ?>" maxlength="253" autocomplete="off">
            </label>
            <label class="cloudflare-field">
                <span>Tipo</span>
                <select name="record_type">
                    <option value="">Todos os tipos</option>
                    <?php foreach ($recordTypes as $recordType) : ?>
                        <option value="<?= $escape($recordType) ?>"<?= ($remoteDnsRequest['record_type'] ?? '') === $recordType ? ' selected' : '' ?>><?= $escape($recordType) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="submit">Consultar registros DNS</button>
        </footer>
    </form>
    <?php if ($remoteDns === null) { return; } ?>
    <?php if (empty($remoteDns['records'])) : ?>
        <?php renderPortalMessage('info', 'Nenhum registro DNS encontrado nesta página para os filtros selecionados.',
            'cloudflare-remote-dns-empty', 'cloudflare:list_dns_records'); ?>
    <?php else : ?>
        <div class="cloudflare-block">
            <?php $renderDataTable(
                ['Hostname', 'Tipo', 'Conteúdo', 'Proxy', 'TTL'],
                static function () use ($remoteDns, $escape): void { ?>
                    <?php foreach ($remoteDns['records'] as $record) : ?>
                        <tr>
                            <th scope="row"><?= $escape($record['name']) ?></th>
                            <td><?= $escape($record['type']) ?></td>
                            <td>
                                <?= $escape(($record['content'] ?? '') === '' ? '—' : $record['content']) ?>
                                <?php if (isset($record['priority'])) : ?>
                                    <small class="catalog-row-detail">Prioridade <?= $escape((string) $record['priority']) ?></small>
                                <?php endif; ?>
                            </td>
                            <td><?= match ($record['proxied'] ?? null) {
                                true => 'Ativo',
                                false => 'DNS apenas',
                                default => '—',
                            } ?></td>
                            <td><?= ($record['ttl'] ?? null) === 1 ? 'Automático' : $escape(isset($record['ttl']) ? $record['ttl'] . ' s' : '—') ?></td>
                        </tr>
                    <?php endforeach; ?>
                <?php },
                caption: 'Registros de ' . $remoteDns['domain'],
            ); ?>
        </div>
    <?php endif; ?>
    <?php $page = (int) $remoteDns['page']; ?>
    <?php if ($page > 1 || !empty($remoteDns['has_next'])) : ?>
        <form class="cloudflare-action-form" id="cloudflare-dns-pagination" method="post" action="<?= $escape($remoteTunnelsUrl) ?>"
              data-portal-form data-portal-pending="Consultando registros DNS…">
            <?php $cloudflareForm('list_dns_records', $catalogRevision); ?>
            <input type="hidden" name="zone" value="<?= $escape($remoteDns['zone']) ?>">
            <input type="hidden" name="query" value="<?= $escape($remoteDns['query'] ?? '') ?>">
            <input type="hidden" name="record_type" value="<?= $escape($remoteDns['record_type'] ?? '') ?>">
            <footer class="form-footer">
                <span class="cloudflare-help">Página <?= $page ?></span>
                <?php if ($page > 1) : ?>
                    <button class="primary-button secondary-button" type="submit" id="cloudflare-dns-page-previous"
                            name="page" value="<?= $page - 1 ?>">Anterior</button>
                <?php endif; ?>
                <?php if (!empty($remoteDns['has_next'])) : ?>
                    <button class="primary-button secondary-button" type="submit" id="cloudflare-dns-page-next"
                            name="page" value="<?= $page + 1 ?>">Próxima</button>
                <?php endif; ?>
            </footer>
        </form>
    <?php endif; ?>
<?php }, classes: 'cloudflare-panel cloudflare-tunnels-panel', fragment: true); ?>
