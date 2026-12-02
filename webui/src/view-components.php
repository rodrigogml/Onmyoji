<?php

declare(strict_types=1);

$renderPageHeader = static function (string $iconName, string $title) use ($icon, $escape): void {
    ?>
    <header class="workspace-header page-header">
        <?= $icon($iconName) ?>
        <h1><?= $escape($title) ?></h1>
    </header>
    <?php
};

$renderKpiCard = static function (string $iconName, string $title, string $value) use ($icon, $escape): void {
    ?>
    <div class="summary-card kpi-card">
        <dt><?= $icon($iconName) ?><?= $escape($title) ?></dt>
        <dd><?= $escape($value) ?></dd>
    </div>
    <?php
};

/**
 * O corpo é renderizado pela tela. O atalho opcional informa a seção e seu nome acessível.
 *
 * @param array{section: string, label: string}|null $shortcut
 */
$renderContentPanel = static function (
    string $id,
    string $iconName,
    string $title,
    callable $renderBody,
    ?array $shortcut = null,
) use ($icon, $escape, $sectionUrl): void {
    $headingId = $escape($id . '-title');
    ?>
    <section class="panel content-panel" id="<?= $escape($id) ?>" aria-labelledby="<?= $headingId ?>">
        <header class="panel-header">
            <?= $icon($iconName) ?>
            <h2 id="<?= $headingId ?>" tabindex="-1"><?= $escape($title) ?></h2>
            <?php if ($shortcut !== null) : ?>
                <a class="panel-shortcut" href="<?= $escape($sectionUrl($shortcut['section'])) ?>"
                   aria-label="<?= $escape($shortcut['label']) ?>" title="<?= $escape($shortcut['label']) ?>">
                    <?= $icon('arrow-right') ?>
                </a>
            <?php endif; ?>
        </header>
        <?php $renderBody(); ?>
    </section>
    <?php
};
