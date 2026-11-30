<?php

declare(strict_types=1);

$cloudflareTabs = [
    'executavel' => ['label' => 'Executável', 'icon' => 'terminal', 'view' => 'cloudflare-executable.php'],
    'contas' => ['label' => 'Contas, zonas e hostnames', 'icon' => 'vault', 'view' => 'cloudflare-accounts.php'],
    'tuneis' => ['label' => 'Túneis e rotas', 'icon' => 'globe', 'view' => 'cloudflare-routes.php'],
];
$cloudflareTab ??= 'executavel';
$cloudflareResults ??= [];
$cloudflareFragments = isset($portalResponse) && !($portalResponse['navigation'] ?? false)
    ? $portalResponse['fragments']
    : null;
$cloudflareRevision = $cloudflareState['revision'] ?? '';
$cloudflareError = $cloudflareState['error'] ?? $cloudflareState['configuration_issue']['message'] ?? '';
$cloudflareUrl = static fn (string $tab): string => $sectionUrl('cloudflare') . '&tab=' . rawurlencode($tab);

$cloudflareForm = static function (string $action, string $revision) use ($csrf, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <input type="hidden" name="action" value="cloudflare:<?= $escape($action) ?>">
<?php };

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
    <dl class="detail-list">
        <?php foreach ($rows as $label => $value) : ?>
            <div class="detail-row">
                <dt><?= $escape($label) ?></dt>
                <dd><?= $escape($value) ?></dd>
            </div>
        <?php endforeach; ?>
    </dl>
<?php };

$cloudflareStateLabel = static fn (string $state): string => match ($state) {
    'queued', 'pending' => 'Aguardando',
    'running' => 'Em andamento',
    'ok', 'ready', 'passed', 'success', 'succeeded', 'completed' => 'Concluído',
    'failed', 'error' => 'Falhou',
    'warning', 'warn' => 'Atenção',
    'blocked', 'missing', 'unavailable' => 'Pendente',
    'interrupted' => 'Interrompido',
    'cancelled', 'canceled' => 'Cancelado',
    default => $state,
};

$cloudflareOperations = static function (string $tab, array $titles) use (
    $cloudflareResults, $cloudflareRevision, $cloudflareForm, $cloudflareStateLabel, $cloudflareUrl, $escape, $icon
): void {
    $operations = array_filter(
        array_intersect_key($cloudflareResults, $titles),
        static fn (array $result): bool => isset($result['operation_id'], $result['state']),
    );
    if ($operations === []) {
        return;
    }
    ?>
    <section class="panel cloudflare-panel" aria-labelledby="cloudflare-<?= $escape($tab) ?>-operations-title">
        <header class="panel-header">
            <?= $icon('clock') ?>
            <h2 id="cloudflare-<?= $escape($tab) ?>-operations-title">Operações recentes</h2>
        </header>
        <?php foreach (array_reverse($operations, true) as $action => $operation) : ?>
            <div class="cloudflare-block">
                <h3><?= $escape($titles[$action]) ?></h3>
                <p class="cloudflare-help" role="<?= !empty($operation['error']) ? 'alert' : 'status' ?>">
                    <?= $escape($cloudflareStateLabel($operation['state'])) ?>
                    <?php if (!empty($operation['error'])) : ?>
                        · <?= $escape($operation['error']) ?>
                    <?php elseif (!empty($operation['progress']) && $operation['state'] !== 'succeeded') : ?>
                        · <?= $escape($operation['progress']) ?>
                    <?php endif; ?>
                </p>
                <?php if (in_array($operation['state'], ['queued', 'running'], true)) : ?>
                    <form method="post" action="<?= $escape($cloudflareUrl($tab)) ?>" data-portal-form data-portal-poll>
                        <?php $cloudflareForm('operation_status', $cloudflareRevision); ?>
                        <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
                        <button class="primary-button cloudflare-secondary-button" type="submit" aria-label="Atualizar estado de <?= $escape($titles[$action]) ?>">Atualizar estado</button>
                    </form>
                <?php endif; ?>
            </div>
        <?php endforeach; ?>
    </section>
<?php }; ?>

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
    <div id="cloudflare-notice" data-portal-fragment="cloudflare-notice">
        <?php if ($cloudflareError !== '') : ?>
            <div class="notice notice-error cloudflare-notice" role="alert">
                <?= $icon('alert') ?>
                <span class="notice-text"><?= $escape($cloudflareError) ?></span>
            </div>
        <?php endif; ?>
    </div>
    <?php foreach ($cloudflareTabs as $tab => $definition) : ?>
        <?php if ($cloudflareFragments !== null && !in_array('cloudflare-' . $tab, $cloudflareFragments, true)
                  && ($tab !== 'executavel' || !array_filter($cloudflareFragments, static fn (string $id): bool => str_starts_with($id, 'cloudflare-executable-')))) { continue; } ?>
        <div id="cloudflare-panel-<?= $escape($tab) ?>" role="tabpanel" aria-labelledby="cloudflare-tab-<?= $escape($tab) ?>"
             data-portal-panel="<?= $escape($tab) ?>" tabindex="0"<?= $cloudflareTab === $tab ? '' : ' hidden' ?>>
            <div class="cloudflare-tab-content" id="cloudflare-<?= $escape($tab) ?>" data-portal-fragment="cloudflare-<?= $escape($tab) ?>">
                <?php require __DIR__ . '/' . $definition['view']; ?>
            </div>
        </div>
    <?php endforeach; ?>
</div>
