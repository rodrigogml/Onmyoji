<?php

declare(strict_types=1);

$catalogUrl = $sectionUrl($section);
$catalogLabel = $current['label'];
$catalogIcon = $current['icon'];
$catalogRevision = $documentState['revision'] ?? '';
$catalogFallback = $section . '-add-button';
$profiles = $documentState['profiles'] ?? [];
$documentUrl = static fn (string $tab): string => $catalogUrl . '&tab=' . $tab;
$documentTabs = [
    'perfis' => ['Perfis', $catalogIcon],
    'limites' => ['Limites e retenção', 'sliders'],
    'diagnostico' => ['Diagnóstico', 'test'],
];
require __DIR__ . '/mcp-profile-controls.php';
if (($portalResponse['fragments'] ?? null) === [$section . '-diagnostics']) {
    require __DIR__ . '/mcp-documents-diagnostics.php';
    return;
}
?>
<div class="cloudflare-tabs mcp-document-tabs" data-portal-tabs>
    <div class="cloudflare-tablist" role="tablist" aria-label="<?= $escape('Configurações de ' . $catalogLabel) ?>">
        <?php foreach ($documentTabs as $tab => [$label, $symbol]) : ?>
            <a class="cloudflare-tab" id="<?= $escape($section . '-tab-' . $tab) ?>" role="tab"
               href="<?= $escape($documentUrl($tab)) ?>" data-portal-tab="<?= $escape($tab) ?>"
               aria-controls="<?= $escape($section . '-panel-' . $tab) ?>" aria-selected="<?= $tab === $documentTab ? 'true' : 'false' ?>"
               tabindex="<?= $tab === $documentTab ? '0' : '-1' ?>"><?= $icon($symbol) ?><span><?= $escape($label) ?></span></a>
        <?php endforeach; ?>
    </div>
    <?php foreach ($documentTabs as $tab => $_) : ?>
        <div id="<?= $escape($section . '-panel-' . $tab) ?>" role="tabpanel" data-portal-panel="<?= $escape($tab) ?>"
             aria-labelledby="<?= $escape($section . '-tab-' . $tab) ?>" tabindex="0"<?= $tab === $documentTab ? '' : ' hidden' ?>>
            <div class="workspace-panels">
                <?php if ($documentError !== null) :
                    renderPortalMessage('error', $documentError, $section . '-configuration', fallback: $tab === $documentTab);
                elseif ($tab === 'perfis') :
                    require __DIR__ . '/mcp-documents-profiles.php';
                elseif ($tab === 'diagnostico') :
                    require __DIR__ . '/mcp-documents-diagnostics.php';
                else :
                    $renderContentPanel($section . '-limits', 'sliders', 'Limites e retenção', static function () use (
                        $section, $catalogLabel, $documentUrl, $escape, $fields, $documentState
                    ): void { ?>
                        <form id="<?= $escape($section . '-limits-form') ?>" method="post" action="<?= $escape($documentUrl('limites')) ?>"
                              data-portal-form data-portal-pending="Salvando limites…">
                            <?php $fields('limits'); ?>
                            <div class="form-fields">
                                <p>Estes limites valem para todos os perfis de <?= $escape($catalogLabel) ?>.</p>
                                <div class="mcp-profile-editor-grid">
                                    <?php foreach (mcpDocumentLimits($section) as $key => $label) :
                                        $maximum = $documentState['maximums'][$key]; ?>
                                        <label class="form-field"><span><?= $escape($label) ?></span>
                                            <input type="number" name="<?= $escape($key) ?>" min="1" step="1" required
                                                   max="<?= $escape($maximum) ?>" value="<?= $escape($documentState['defaults'][$key]) ?>">
                                            <small class="form-field-hint">De 1 a <?= number_format($maximum, 0, ',', '.') ?></small>
                                        </label>
                                    <?php endforeach; ?>
                                </div>
                            </div>
                            <footer class="form-footer">
                                <button type="submit" class="primary-button" data-portal-busy-button>Salvar limites</button>
                            </footer>
                        </form>
                    <?php }, classes: 'mcp-profile-catalog');
                endif; ?>
            </div>
        </div>
    <?php endforeach; ?>
</div>
