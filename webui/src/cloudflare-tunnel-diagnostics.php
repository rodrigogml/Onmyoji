<?php

declare(strict_types=1);

$diagnostics = $tunnelDetails['diagnostics'];
$replicas = $diagnostics['replicas'];
$replicasAvailable = isset($diagnostics['connection_count']);
$ingress = $diagnostics['ingress'];
$dns = $diagnostics['dns'];
$privateRoutes = $diagnostics['private_routes'];
$tunnelStateLabel = match ($tunnelDetails['status'] ?? '') {
    'healthy' => 'Operacional', 'degraded' => 'Degradado', 'down' => 'Desconectado', 'inactive' => 'Inativo',
    default => 'Sem estado informado',
};
$sourceLabel = match ($tunnelDetails['config_src'] ?? '') {
    'cloudflare' => 'Gerenciada na Cloudflare', 'local' => 'Gerenciada no servidor de origem',
    default => 'Não informada',
};
?>
<section class="cloudflare-tunnel-diagnostics" aria-label="Diagnóstico do túnel">
    <dl class="detail-list">
        <div class="detail-row"><dt>ID do túnel</dt><dd><code><?= $escape($tunnelDetails['tunnel_id']) ?></code></dd></div>
        <div class="detail-row"><dt>Estado na Cloudflare</dt><dd><?= $escape($tunnelStateLabel) ?></dd></div>
        <div class="detail-row"><dt>Origem da configuração</dt><dd><?= $escape($sourceLabel) ?></dd></div>
        <div class="detail-row"><dt>Réplicas com conexões</dt><dd><?= $replicasAvailable ? (int) $tunnelDetails['connector_count'] : 'Indisponível' ?></dd></div>
        <div class="detail-row"><dt>Conexões registradas</dt><dd><?= $replicasAvailable ? (int) $diagnostics['connection_count'] : 'Indisponível' ?></dd></div>
    </dl>
    <p>O túnel está no inventário da Cloudflare, sem vínculo com o catálogo desta instância.</p>

    <?php if ($replicas !== []) : ?>
        <h3>Réplicas do cloudflared</h3>
        <?php foreach ($replicas as $replica) : ?>
            <dl class="detail-list">
                <div class="detail-row"><dt>ID do conector</dt><dd><code><?= $escape($replica['id'] ?? 'Não informado') ?></code></dd></div>
                <div class="detail-row"><dt>Versão</dt><dd><?= $escape($replica['version'] ?: 'Não informada') ?></dd></div>
                <div class="detail-row"><dt>Plataforma</dt><dd><?= $escape($replica['architecture'] ?: 'Não informada') ?></dd></div>
                <div class="detail-row"><dt>IP de saída</dt><dd><?= $escape(implode(', ', $replica['origin_ips']) ?: 'Não informado') ?></dd></div>
                <div class="detail-row"><dt>Conexões desta réplica</dt><dd><?= $escape((string) $replica['connections']) ?>
                    <?= $replica['colos'] === [] ? '' : ' · ' . $escape(implode(', ', $replica['colos'])) ?></dd></div>
                <?php if ($replica['started_at'] !== '') : ?>
                    <div class="detail-row"><dt>Réplica iniciada (UTC)</dt><dd><time datetime="<?= $escape($replica['started_at']) ?>"><?= $escape(substr($replica['started_at'], 0, 10) . ' ' . substr($replica['started_at'], 11, 8)) ?></time></dd></div>
                <?php endif; ?>
                <?php if ($replica['first_connection_at'] !== '') : ?>
                    <div class="detail-row"><dt>Conexão mais antiga (UTC)</dt><dd><time datetime="<?= $escape($replica['first_connection_at']) ?>"><?= $escape(substr($replica['first_connection_at'], 0, 10) . ' ' . substr($replica['first_connection_at'], 11, 8)) ?></time></dd></div>
                <?php endif; ?>
            </dl>
        <?php endforeach; ?>
        <?php if ($diagnostics['replicas_limited']) : ?>
            <p>A lista exibe as primeiras 50 réplicas registradas.</p>
        <?php endif; ?>
        <?php if (!empty($remoteDeletionDiagnostics)) : ?>
            <p>O IP de saída pode ser compartilhado. Confirme o ID da réplica no servidor antes de parar o processo.</p>
        <?php endif; ?>
    <?php elseif (!$replicasAvailable) : ?>
        <p>A Cloudflare não disponibilizou as réplicas para esta consulta. Atualize os detalhes ou confira a permissão de leitura de túneis da conta.</p>
    <?php endif; ?>

    <h3>Hostnames e destinos</h3>
    <?php if ($ingress['rules'] !== []) : ?>
        <ul>
            <?php foreach ($ingress['rules'] as $rule) : ?>
                <li><code><?= $escape($rule['hostname'] ?: 'Regra padrão') ?></code>
                    → <code><?= $escape($rule['origin'] ?: 'Origem não exibida') ?></code><?= $rule['path_filtered'] ? ' · Com filtro de caminho' : '' ?></li>
            <?php endforeach; ?>
        </ul>
    <?php elseif ($ingress['state'] === 'ok') : ?>
        <p>Sem regras de ingress cadastradas na Cloudflare.</p>
    <?php elseif ($ingress['state'] === 'local') : ?>
        <p>Ingress gerenciado no arquivo de configuração do servidor de origem.</p>
    <?php else : ?>
        <p>A Cloudflare não disponibilizou as regras de ingress para esta consulta.</p>
    <?php endif; ?>
    <?php if ($ingress['state'] === 'partial') : ?><p>A lista exibe as primeiras 50 regras de ingress.</p><?php endif; ?>

    <h3>DNS que aponta para este túnel</h3>
    <?php if ($dns['records'] !== []) : ?>
        <ul>
            <?php foreach ($dns['records'] as $record) : ?>
                <li><code><?= $escape($record['hostname']) ?></code> → <code><?= $escape($record['target']) ?></code>
                    <?= $record['proxied'] ? ' · Com proxy' : ' · Somente DNS' ?>
                    <?php if (array_key_exists('https_status', $record)) : ?>
                        <?= $record['https_status'] === null ? ' · Sondagem HTTPS inconclusiva' : ' · Raiz HTTPS HTTP ' . (int) $record['https_status'] ?>
                    <?php endif; ?></li>
            <?php endforeach; ?>
        </ul>
    <?php elseif ($dns['state'] === 'ok') : ?>
        <p>Nenhum CNAME correspondente nas zonas visíveis à credencial.</p>
    <?php endif; ?>
    <?php if ($dns['state'] === 'unavailable') : ?>
        <p>DNS indisponível. Confira a leitura de zonas e DNS nas credenciais da Cloudflare.</p>
    <?php elseif ($dns['state'] === 'partial' || $dns['limited']) : ?>
        <p>Consulta DNS parcial. A credencial, a paginação ou o limite de zonas podem restringir a lista.</p>
    <?php endif; ?>

    <h3>Rotas privadas</h3>
    <?php if ($privateRoutes['networks'] !== []) : ?>
        <p><?= $escape(implode(', ', $privateRoutes['networks'])) ?></p>
    <?php elseif ($privateRoutes['state'] === 'ok') : ?>
        <p>Nenhuma rota privada registrada para este ID.</p>
    <?php endif; ?>
    <?php if ($privateRoutes['state'] === 'unavailable') : ?>
        <p>A Cloudflare não disponibilizou as rotas privadas para esta consulta.</p>
    <?php elseif ($privateRoutes['state'] === 'partial') : ?>
        <p>Lista parcial de rotas privadas.</p>
    <?php endif; ?>

    <?php if ($dns['records'] !== [] || $privateRoutes['networks'] !== []) : ?>
        <?php if ($dns['records'] !== []) : ?>
            <p>A sondagem HTTPS consulta a página inicial. Outros caminhos podem ter respostas diferentes.</p>
        <?php endif; ?>
        <?php if (!empty($remoteDeletionDiagnostics)) : ?>
            <p>Para preservar os acessos acima, migre as publicações e rotas que ainda usa antes de parar o conector.</p>
        <?php endif; ?>
    <?php endif; ?>
</section>
