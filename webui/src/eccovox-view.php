<?php

declare(strict_types=1);

$eccovoxUrl = static fn (string $tab, ?string $channel = null): string =>
    $sectionUrl('eccovox') . '&tab=' . $tab . '&channel=' . ($channel ?? $eccovoxChannel);
$eccovoxTabs = [
    'integracao' => ['Integração', 'plug'],
    'gateway' => ['Gateway', 'globe'],
    'mcp' => ['MCP', 'microphone'],
];
$channels = ['web' => 'Web', 'telegram' => 'Telegram'];
$profiles = $eccovoxState['profiles'] ?? [];
$links = $eccovoxState['links'] ?? [];
$formTokens = static function (string $operation, string $revision, ?string $name = null) use ($escape, $csrf): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="action" value="<?= $escape('eccovox:' . $operation) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
    <?php if ($name !== null) : ?><input type="hidden" name="name" value="<?= $escape($name) ?>"><?php endif; ?>
<?php };
$capabilityField = static function (string $name, string $label, string $key, string $value, string $inherit) use ($escape): void { ?>
    <label class="form-field"><span><?= $escape($label) ?></span>
        <select name="<?= $escape($name) ?>" data-eccovox-choice="<?= $escape($key) ?>" data-eccovox-inherit="<?= $escape($inherit) ?>">
            <option value=""><?= $escape($inherit) ?></option>
            <?php if ($value !== '') : ?><option value="<?= $escape($value) ?>" selected><?= $escape($value) ?></option><?php endif; ?>
        </select>
    </label>
<?php };
$capabilityCheck = static function (): void { ?>
    <div class="mcp-profile-entry-check">
        <button type="button" class="primary-button secondary-button" data-eccovox-capabilities>Consultar capacidades</button>
        <small class="form-field-hint" role="status" data-eccovox-capability-status></small>
    </div>
<?php };
?>
<div class="cloudflare-tabs eccovox-tabs" data-portal-tabs>
    <div class="cloudflare-tablist" role="tablist" aria-label="Configurações do EccoVox">
        <?php foreach ($eccovoxTabs as $tab => [$label, $symbol]) : ?>
            <a class="cloudflare-tab" id="eccovox-tab-<?= $escape($tab) ?>"
               href="<?= $escape($eccovoxUrl($tab, $eccovoxChannel)) ?>" role="tab" data-portal-tab="<?= $escape($tab) ?>"
               aria-controls="eccovox-panel-<?= $escape($tab) ?>" aria-selected="<?= $tab === $eccovoxTab ? 'true' : 'false' ?>"
               tabindex="<?= $tab === $eccovoxTab ? '0' : '-1' ?>"><?= $icon($symbol) ?><span><?= $escape($label) ?></span></a>
        <?php endforeach; ?>
    </div>
    <?php foreach ($eccovoxTabs as $tab => $_) : ?>
        <div id="eccovox-panel-<?= $escape($tab) ?>" role="tabpanel" tabindex="0" data-portal-panel="<?= $escape($tab) ?>"
             aria-labelledby="eccovox-tab-<?= $escape($tab) ?>"<?= $tab === $eccovoxTab ? '' : ' hidden' ?>>
            <div class="workspace-panels">
                <?php if ($eccovoxError !== null) :
                    renderPortalMessage('error', $eccovoxError, 'eccovox-configuration', fallback: $tab === $eccovoxTab);
                elseif ($tab === 'gateway') :
                    require __DIR__ . '/eccovox-gateway-view.php';
                elseif ($tab === 'mcp') :
                    require __DIR__ . '/eccovox-mcp-view.php';
                else :
                    $renderContentPanel('eccovox-integration', 'plug', 'Vínculos do EccoVox', static function () use (
                        $profiles, $links, $channels, $escape, $eccovoxUrl
                    ): void {
                        $active = array_column(array_filter($profiles, static fn (array $profile): bool => $profile['enabled']), 'name');
                        ?>
                        <dl class="detail-list detail-list-plain">
                            <div class="detail-row"><dt>Perfis ativos</dt><dd><?= $escape(implode(', ', $active) ?: 'Nenhum') ?></dd></div>
                            <?php foreach ($channels as $channel => $label) :
                                $name = $links[$channel] ?? ''; ?>
                                <div class="detail-row"><dt><?= $escape($label) ?></dt><dd><?= $escape($name === ''
                                    ? 'Sem perfil' : $name . (in_array($name, $active, true) ? '' : ' (indisponível)')) ?></dd></div>
                            <?php endforeach; ?>
                        </dl>
                        <footer class="form-footer">
                            <a class="primary-button secondary-button" href="<?= $escape($eccovoxUrl('mcp')) ?>">Gerenciar perfis</a>
                        </footer>
                    <?php });
                    $renderContentPanel('eccovox-limits', 'sliders', 'Limites de processamento', static function () use (
                        $eccovoxState, $formTokens, $escape, $eccovoxUrl
                    ): void { ?>
                        <form method="post" action="<?= $escape($eccovoxUrl('integracao')) ?>" data-portal-form
                              data-portal-pending="Salvando limites…" aria-labelledby="eccovox-limits-title">
                            <?php $formTokens('defaults', $eccovoxState['revision']); ?>
                            <div class="form-fields">
                                <p>Estes limites são compartilhados pelas ferramentas MCP e pelos canais vinculados.</p>
                                <div class="eccovox-form-grid">
                                    <?php foreach ($eccovoxState['limits'] as $limit) : ?>
                                        <label class="form-field"><span><?= $escape($limit['label']) ?></span>
                                            <input type="number" name="<?= $escape($limit['name']) ?>" value="<?= $escape($limit['value']) ?>"
                                                   min="1" max="<?= $escape($limit['max']) ?>" step="1" required>
                                            <?php if ($limit['name'] === 'max_audio_bytes') : ?>
                                                <small class="form-field-hint"><?= $escape($limit['value'] / 1048576) ?> MiB no valor salvo.</small>
                                            <?php endif; ?>
                                        </label>
                                    <?php endforeach; ?>
                                </div>
                            </div>
                            <footer class="form-footer"><button class="primary-button" type="submit">Salvar limites</button></footer>
                        </form>
                    <?php });
                endif; ?>
            </div>
        </div>
    <?php endforeach; ?>
</div>
