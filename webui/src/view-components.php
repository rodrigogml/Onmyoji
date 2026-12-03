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
 * A seção informa o identificador do título e o destino opcional do atalho.
 *
 * @param array{section: string, label: string}|null $shortcut
 */
$renderPanelHeading = static function (
    string $headingId,
    string $iconName,
    string $title,
    ?array $shortcut = null,
) use ($icon, $escape, $sectionUrl): void {
    ?>
    <header class="panel-header">
        <?= $icon($iconName) ?>
        <h2 id="<?= $escape($headingId) ?>" tabindex="-1"><?= $escape($title) ?></h2>
        <?php if ($shortcut !== null) : ?>
            <a class="panel-shortcut" href="<?= $escape($sectionUrl($shortcut['section'])) ?>"
               aria-label="<?= $escape($shortcut['label']) ?>" title="<?= $escape($shortcut['label']) ?>">
                <?= $icon('arrow-right') ?>
            </a>
        <?php endif; ?>
    </header>
    <?php
};

/** O corpo do painel é renderizado pela tela. Um fragmento usa o próprio ID do painel. */
$renderContentPanel = static function (
    string $id,
    string $iconName,
    string $title,
    callable $renderBody,
    ?array $shortcut = null,
    string $classes = '',
    ?string $headingId = null,
    bool $fragment = false,
) use ($escape, $renderPanelHeading): void {
    $headingId ??= $id . '-title';
    $classes = trim('panel content-panel ' . $classes);
    ?>
    <section class="<?= $escape($classes) ?>" id="<?= $escape($id) ?>" aria-labelledby="<?= $escape($headingId) ?>"
             <?php if ($fragment) : ?>data-portal-fragment="<?= $escape($id) ?>"<?php endif; ?>>
        <?php $renderPanelHeading($headingId, $iconName, $title, $shortcut); ?>
        <?php $renderBody(); ?>
    </section>
    <?php
};

/**
 * Renderiza os identificadores e reserva a segunda coluna às ações da linha.
 *
 * @param list<array{id: string, label: string}> $rows
 */
$renderCatalogTable = static function (
    string $headingId,
    string $identifierTitle,
    array $rows,
    callable $renderActions,
) use ($escape): void {
    if ($rows === []) {
        return;
    }
    ?>
    <div class="catalog-table-frame">
        <table class="catalog-table" aria-labelledby="<?= $escape($headingId) ?>">
            <thead>
                <tr><th scope="col"><?= $escape($identifierTitle) ?></th><th scope="col">Ações</th></tr>
            </thead>
            <tbody>
                <?php foreach ($rows as $row) : ?>
                    <tr id="<?= $escape($row['id']) ?>">
                        <th scope="row"><?= $escape($row['label']) ?></th>
                        <td><div class="catalog-row-actions"><?php $renderActions($row); ?></div></td>
                    </tr>
                <?php endforeach; ?>
            </tbody>
        </table>
    </div>
    <?php
};
