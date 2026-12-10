<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$zones = $management['zones'] ?? [];
$manageRemoteTunnels = $section === 'tuneis';
$remoteTunnelsUrl = $cloudflareUrl('tuneis');
$remoteTunnels = $cloudflareResults['list_tunnels']['result'] ?? null;
$remoteTunnelsRequest = $cloudflareResults['list_tunnels']['request'] ?? $remoteTunnels ?? [];
$localTunnelAliases = array_change_key_case(array_column($management['tunnels'] ?? [], 'alias', 'tunnel_id'));
$localLinksVerified = ($remoteTunnels['local_links_verified'] ?? false) === true;
$managedTunnelsUrl = $sectionUrl('tuneis');
$remoteDetails = $cloudflareResults['inspect_remote_tunnel'] ?? [];
$remoteDetailsRequest = $remoteDetails['request'] ?? [];
$remoteDetailsTarget = $remoteDetails['result'] ?? [];
$remoteDetailsState = $remoteDetails['state'] ?? '';
$remoteDetailsReady = $remoteDetailsState === 'succeeded' && isset($remoteDetailsTarget['diagnostics'])
    && ($remoteDetailsTarget['account'] ?? null) === ($remoteDetailsRequest['account'] ?? '')
    && ($remoteDetailsTarget['tunnel_id'] ?? null) === ($remoteDetailsRequest['tunnel_id'] ?? '');
$remoteDetailsFailed = in_array($remoteDetailsState, ['failed', 'interrupted', 'cancelled'], true);
$remoteDeleteStep = $cloudflareResults['_remote_tunnel_delete_step'] ?? 'prepare_remote_tunnel_delete';
$remoteDelete = $cloudflareResults[$remoteDeleteStep] ?? [];
$remoteDeleteRequest = $remoteDelete['request'] ?? [];
$remoteDeleteAccount = $remoteDeleteRequest['account'] ?? '';
$remoteDeleteId = $remoteDeleteRequest['tunnel_id'] ?? '';
$remoteDeleteInventoryTunnel = $remoteDeleteAccount === ($remoteTunnels['account'] ?? null)
    ? (array_column($remoteTunnels['tunnels'] ?? [], null, 'tunnel_id')[$remoteDeleteId] ?? null) : null;
$remoteDeleteTarget = $remoteDelete['result'] ?? [];
$remoteDeleteState = $remoteDelete['state'] ?? '';
$remoteDeleteMatches = $remoteDeleteState === 'succeeded'
    && ($remoteDeleteTarget['account'] ?? null) === $remoteDeleteAccount
    && ($remoteDeleteTarget['tunnel_id'] ?? null) === $remoteDeleteId;
$remoteDeletePending = in_array($remoteDeleteState, ['queued', 'running'], true);
$remoteDeleteDone = $remoteDeleteStep === 'delete_remote_tunnel' && $remoteDeleteMatches
    && ($remoteDeleteTarget['deleted'] ?? false) === true;
$remoteDeleteReady = $remoteDeleteInventoryTunnel !== null && $remoteDeleteMatches && !empty($remoteDeleteTarget['delete_ticket']);
$remoteDeleteBlocker = $remoteDeleteMatches ? ($remoteDeleteTarget['blocked_reason'] ?? '') : '';
$remoteDeleteCanCleanup = $remoteDeleteInventoryTunnel !== null && $remoteDeleteBlocker !== '' && !empty($remoteDeleteTarget['cleanup_ticket']);
$remoteDeleteCanRecheck = $remoteDeleteInventoryTunnel !== null && !$remoteDeletePending && !$remoteDeleteReady && !$remoteDeleteDone;
$remoteDeleteProgressLabels = [
    'prepare_remote_tunnel_delete' => 'Verificando se o túnel pode ser excluído…',
    'cleanup_remote_tunnel_connections' => 'Desconectando conectores na Cloudflare…',
    'delete_remote_tunnel' => 'Excluindo túnel na Cloudflare…',
];
$remoteDns = $cloudflareResults['list_dns_records']['result'] ?? null;
$remoteDnsRequest = $cloudflareResults['list_dns_records']['request'] ?? $remoteDns ?? [];
?>

<?php $renderContentPanel('cloudflare-remote-tunnels', 'globe', 'Túneis na Cloudflare', static function () use (
    $cloudflareOperations, $remoteTunnelsUrl, $escape, $cloudflareForm, $icon,
    $catalogRevision, $remoteTunnels, $remoteTunnelsRequest, $accounts, $renderDataTable,
    $localTunnelAliases, $localLinksVerified, $managedTunnelsUrl, $manageRemoteTunnels
): void { ?>
    <?php $cloudflareOperations('tuneis', [
        'list_tunnels' => 'Consultando túneis na Cloudflare…',
    ]); ?>
    <div class="cloudflare-block">
        <p class="cloudflare-help">Cada túnel pode atender vários hostnames. A coluna Configuração indica onde ficam as regras do conector.</p>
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
                static function () use (
                    $remoteTunnels, $escape, $icon, $remoteTunnelsUrl, $cloudflareForm, $catalogRevision,
                    $localTunnelAliases, $localLinksVerified, $managedTunnelsUrl, $manageRemoteTunnels
                ): void { ?>
                    <?php foreach ($remoteTunnels['tunnels'] as $remoteTunnel) : ?>
                        <?php
                        $tunnelId = $remoteTunnel['tunnel_id'];
                        $key = $escape(rawurlencode($tunnelId));
                        $localAlias = ($localTunnelAliases[strtolower($tunnelId)] ?? '')
                            ?: ($localLinksVerified ? ($remoteTunnel['local_alias'] ?? '') : '');
                        $reserved = !empty($remoteTunnel['reserved']);
                        $blocker = $remoteTunnel['delete_blocker'] ?? '';
                        ?>
                        <tr>
                            <th scope="row">
                                <?= $escape($remoteTunnel['name']) ?>
                                <small class="catalog-row-detail"><?= $escape($tunnelId) ?></small>
                            </th>
                            <td><?= match ($remoteTunnel['status'] ?? '') {
                                'healthy' => 'Operacional',
                                'degraded' => 'Degradado',
                                'down' => 'Desconectado',
                                'inactive' => 'Inativo',
                                default => 'Não informado',
                            } ?></td>
                            <td>
                                <?= match ($remoteTunnel['config_src'] ?? '') {
                                    'cloudflare' => 'Gerenciado na Cloudflare',
                                    'local' => 'Configuração local',
                                    default => 'Origem da configuração indisponível',
                                } ?>
                                <?php if ($reserved) : ?>
                                    <small class="catalog-row-detail">Reservado para Mini Apps</small>
                                <?php elseif ($localAlias !== '') : ?>
                                    <small class="catalog-row-detail">Associado a <?= $escape($localAlias) ?> no Onmyōji</small>
                                <?php elseif ($blocker !== '') : ?>
                                    <small class="catalog-row-detail"><?= $escape($blocker) ?></small>
                                <?php endif; ?>
                            </td>
                            <td>
                                <?php if ($reserved) : ?>
                                    <span class="catalog-row-detail">Protegido</span>
                                <?php elseif ($localAlias !== '') : ?>
                                    <div class="catalog-row-actions">
                                        <a href="<?= $escape($managedTunnelsUrl . '#cloudflare-tunnel-record-' . rawurlencode($localAlias)) ?>" class="primary-button secondary-button catalog-icon-button"
                                           title="Gerenciar em Túneis" aria-label="<?= $escape('Gerenciar o túnel ' . $remoteTunnel['name'] . ' na página Túneis') ?>"><?= $icon('tunnel') ?></a>
                                    </div>
                                <?php else : ?>
                                    <div class="catalog-row-actions">
                                        <form method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                                            <?php $cloudflareForm('inspect_remote_tunnel', $catalogRevision); ?>
                                            <input type="hidden" name="account" value="<?= $escape($remoteTunnels['account']) ?>">
                                            <input type="hidden" name="tunnel_id" value="<?= $escape($tunnelId) ?>">
                                            <button class="primary-button secondary-button" type="submit"
                                                    id="cloudflare-inspect-remote-tunnel-<?= $key ?>" aria-haspopup="dialog"
                                                    aria-controls="cloudflare-remote-tunnel-details-dialog"
                                                    data-portal-open-dialog="cloudflare-remote-tunnel-details-dialog"
                                                    data-portal-pending="Consultando detalhes do túnel…"
                                                    aria-label="<?= $escape('Detalhes do túnel ' . $remoteTunnel['name']) ?>">Detalhes</button>
                                        </form>
                                        <?php if ($manageRemoteTunnels) : ?>
                                        <form method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                                            <?php $cloudflareForm('prepare_remote_tunnel_delete', $catalogRevision); ?>
                                            <input type="hidden" name="account" value="<?= $escape($remoteTunnels['account']) ?>">
                                            <input type="hidden" name="tunnel_id" value="<?= $escape($tunnelId) ?>">
                                            <button class="primary-button catalog-icon-button danger-button" type="submit"
                                                    id="cloudflare-delete-remote-tunnel-<?= $key ?>" aria-haspopup="dialog"
                                                    aria-controls="cloudflare-remote-delete-dialog"
                                                    data-portal-open-dialog="cloudflare-remote-delete-dialog"
                                                    data-portal-pending="Verificando se o túnel pode ser excluído…"
                                                    title="Verificar exclusão do túnel na Cloudflare"
                                                    aria-label="<?= $escape('Verificar exclusão do túnel ' . $remoteTunnel['name'] . ' na Cloudflare') ?>"><?= $icon('delete') ?></button>
                                        </form>
                                        <?php else : ?>
                                            <a href="<?= $escape($managedTunnelsUrl . '#cloudflare-remote-tunnels') ?>"
                                               class="primary-button secondary-button catalog-icon-button" title="Gerenciar em Túneis"
                                               aria-label="Gerenciar túneis remotos"><?= $icon('tunnel') ?></a>
                                        <?php endif; ?>
                                    </div>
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
<?php }, classes: 'cloudflare-panel cloudflare-tunnels-panel', fragment: true); ?>

<dialog class="cloudflare-dialog" id="cloudflare-remote-tunnel-details-dialog" data-portal-dialog data-cloudflare-remote-tunnel-details-dialog
        aria-labelledby="cloudflare-remote-tunnel-details-title">
    <header class="panel-header">
        <?= $icon('search') ?>
        <h2 id="cloudflare-remote-tunnel-details-title">Detalhes do túnel</h2>
    </header>
    <div id="cloudflare-remote-tunnel-details" data-portal-fragment="cloudflare-remote-tunnel-details">
        <div class="portal-dialog-body">
            <?php $cloudflareOperations('tuneis', ['inspect_remote_tunnel' => 'Consultando detalhes do túnel…']); ?>
            <div class="cloudflare-block" data-cloudflare-remote-tunnel-details-result>
                <?php if ($remoteDetailsReady) : ?>
                    <p><strong><?= $escape($remoteDetailsTarget['name']) ?></strong> na conta <strong><?= $escape($remoteDetailsTarget['account']) ?></strong>.</p>
                    <?php $tunnelDetails = $remoteDetailsTarget; require __DIR__ . '/cloudflare-tunnel-diagnostics.php'; ?>
                <?php elseif ($remoteDetailsFailed) : ?>
                    <p role="alert"><?= $escape($remoteDetails['error'] ?? 'A consulta foi interrompida.') ?></p>
                <?php elseif ($remoteDetailsState === 'succeeded') : ?>
                    <p role="alert">A Cloudflare não confirmou os detalhes para este túnel.</p>
                <?php endif; ?>
            </div>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus>Fechar</button>
            <?php if ($remoteDetailsReady || ($remoteDetailsFailed && isset($remoteDetailsRequest['account'], $remoteDetailsRequest['tunnel_id']))) : ?>
                <form method="post" action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                    <?php $cloudflareForm('inspect_remote_tunnel', $catalogRevision); ?>
                    <input type="hidden" name="account" value="<?= $escape($remoteDetailsRequest['account']) ?>">
                    <input type="hidden" name="tunnel_id" value="<?= $escape($remoteDetailsRequest['tunnel_id']) ?>">
                    <button class="primary-button secondary-button" type="submit"
                            data-portal-pending="Consultando detalhes do túnel…">Atualizar detalhes</button>
                </form>
            <?php endif; ?>
        </footer>
    </div>
</dialog>

<?php if ($manageRemoteTunnels) : ?>
<dialog class="cloudflare-dialog" id="cloudflare-remote-delete-dialog" data-portal-dialog data-cloudflare-remote-delete-dialog
        aria-labelledby="cloudflare-remote-delete-title" aria-describedby="cloudflare-remote-delete-confirmation">
    <header class="panel-header">
        <?= $icon('delete') ?>
        <h2 id="cloudflare-remote-delete-title">Excluir túnel na Cloudflare</h2>
    </header>
    <div id="cloudflare-remote-delete-confirmation" data-portal-fragment="cloudflare-remote-delete-confirmation"<?= $remoteDeleteDone ? ' data-cloudflare-remote-delete-completed' : '' ?>>
        <div class="portal-dialog-body">
            <?php $cloudflareOperations('tuneis', array_intersect_key($remoteDeleteProgressLabels, [$remoteDeleteStep => true])); ?>
            <div class="cloudflare-block cloudflare-help" data-cloudflare-remote-delete-result>
                <?php if ($remoteDeleteReady) : ?>
                    <form id="cloudflare-delete-remote-tunnel-form" method="post"
                          action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                        <?php $cloudflareForm('delete_remote_tunnel', $catalogRevision); ?>
                        <input type="hidden" name="account" value="<?= $escape($remoteDeleteAccount) ?>">
                        <input type="hidden" name="tunnel_id" value="<?= $escape($remoteDeleteId) ?>">
                        <input type="hidden" name="delete_ticket" value="<?= $escape($remoteDeleteTarget['delete_ticket']) ?>">
                        <input type="hidden" name="confirm" value="1">
                        <div>
                            <p>Excluir o túnel <strong><?= $escape($remoteDeleteTarget['name']) ?></strong> da conta <strong><?= $escape($remoteDeleteAccount) ?></strong>?</p>
                            <p>Os hostnames que apontam para esse túnel podem deixar de responder. Os registros DNS permanecem na Cloudflare.</p>
                        </div>
                    </form>
                <?php elseif ($remoteDeleteDone) : ?>
                    <p>A Cloudflare confirmou a exclusão do túnel.</p>
                <?php elseif ($remoteDeleteState === '') : ?>
                    <p>Selecione um túnel no inventário para verificar a exclusão.</p>
                <?php else : ?>
                    <?php if ($remoteDeleteInventoryTunnel !== null) : ?>
                        <p>Túnel <strong><?= $escape($remoteDeleteInventoryTunnel['name']) ?></strong> na conta <strong><?= $escape($remoteDeleteAccount) ?></strong>.</p>
                    <?php endif; ?>
                    <?php if ($remoteDeleteBlocker !== '') : ?>
                        <p role="status"><?= $escape($remoteDeleteBlocker) ?></p>
                        <?php if (($remoteDeleteTarget['connector_count'] ?? 0) > 0) : ?>
                            <p>Conectores identificados <strong><?= $escape((string) $remoteDeleteTarget['connector_count']) ?></strong></p>
                        <?php endif; ?>
                        <?php if (!$remoteDeleteCanCleanup) : ?>
                            <p>A Cloudflare precisa identificar os conectores para permitir a desconexão pelo portal.</p>
                        <?php endif; ?>
                    <?php elseif (!$remoteDeletePending && $remoteDeleteState !== '') : ?>
                        <p role="alert"><?= $escape($remoteDelete['error'] ?? 'A Cloudflare não confirmou o estado do túnel. Consulte novamente antes de continuar.') ?></p>
                    <?php endif; ?>
                <?php endif; ?>
                <?php if ($remoteDeleteMatches && isset($remoteDeleteTarget['diagnostics'])) : ?>
                    <?php
                    $tunnelDetails = $remoteDeleteTarget;
                    $remoteDeletionDiagnostics = true;
                    require __DIR__ . '/cloudflare-tunnel-diagnostics.php';
                    ?>
                <?php endif; ?>
                <?php if ($remoteDeleteCanRecheck) : ?>
                    <form id="cloudflare-remote-delete-recheck-form" method="post"
                          action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                        <?php $cloudflareForm('prepare_remote_tunnel_delete', $catalogRevision); ?>
                        <input type="hidden" name="account" value="<?= $escape($remoteDeleteAccount) ?>">
                        <input type="hidden" name="tunnel_id" value="<?= $escape($remoteDeleteId) ?>">
                    </form>
                <?php endif; ?>
                <?php if ($remoteDeleteCanCleanup) : ?>
                    <form id="cloudflare-remote-cleanup-form" method="post"
                          action="<?= $escape($remoteTunnelsUrl) ?>" data-portal-form>
                        <?php $cloudflareForm('cleanup_remote_tunnel_connections', $catalogRevision); ?>
                        <input type="hidden" name="account" value="<?= $escape($remoteDeleteAccount) ?>">
                        <input type="hidden" name="tunnel_id" value="<?= $escape($remoteDeleteId) ?>">
                        <input type="hidden" name="cleanup_ticket" value="<?= $escape($remoteDeleteTarget['cleanup_ticket']) ?>">
                        <div>
                            <p>Desconectar os conectores pela Cloudflare pode interromper os endereços publicados. O <code>cloudflared</code> pode reconectar se continuar rodando no servidor de origem.</p>
                            <label class="cloudflare-confirmation">
                                <input type="checkbox" name="confirm" value="1" required>
                                <span>Confirmo que quero desconectar os conectores deste túnel.</span>
                            </label>
                        </div>
                    </form>
                <?php endif; ?>
            </div>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus><?= $remoteDeleteReady ? 'Cancelar' : 'Fechar' ?></button>
            <?php if ($remoteDeleteCanRecheck) : ?>
                <button class="primary-button secondary-button" id="cloudflare-remote-delete-recheck" type="submit"
                        form="cloudflare-remote-delete-recheck-form" data-cloudflare-remote-delete-result
                        data-portal-pending="Verificando conexões novamente…">Verificar novamente</button>
            <?php endif; ?>
            <?php if ($remoteDeleteCanCleanup) : ?>
                <button class="primary-button danger-button" id="cloudflare-remote-cleanup-submit" type="submit"
                        form="cloudflare-remote-cleanup-form" data-cloudflare-remote-delete-result
                        data-portal-pending="Desconectando conectores na Cloudflare…">Desconectar conectores</button>
            <?php endif; ?>
            <?php if ($remoteDeleteReady) : ?>
                <button class="primary-button danger-button" type="submit" form="cloudflare-delete-remote-tunnel-form"
                        data-cloudflare-remote-delete-result data-portal-pending="Excluindo túnel na Cloudflare…">Excluir túnel</button>
            <?php endif; ?>
        </footer>
    </div>
</dialog>

<?php return; endif; ?>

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
