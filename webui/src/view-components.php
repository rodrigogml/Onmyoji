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

$renderKpiCard = static function (
    string $iconName,
    string $title,
    string $value,
    ?string $increaseLabel = null,
) use ($icon, $escape): void {
    ?>
    <div class="summary-card kpi-card">
        <dt><?= $icon($iconName) ?><?= $escape($title) ?></dt>
        <dd><?= $escape($value) ?><?php if ($increaseLabel !== null) : ?>
            <span class="kpi-increase" role="img" aria-label="<?= $escape($increaseLabel) ?>"
                  title="<?= $escape($increaseLabel) ?>"><?= $icon('arrow-up') ?></span>
        <?php endif; ?></dd>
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

/** @param array<string, string|null> $data Nomes de atributos sem o prefixo data-. */
$renderDataAttributes = static function (array $data) use ($escape): void {
    foreach ($data as $name => $value) {
        if (!preg_match('/\A[a-z][a-z0-9-]*\z/', (string) $name)) {
            continue;
        }
        echo ' data-' . $name;
        if ($value !== null) {
            echo '="' . $escape($value) . '"';
        }
    }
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
    array $data = [],
) use ($escape, $renderPanelHeading, $renderDataAttributes): void {
    $headingId ??= $id . '-title';
    $classes = trim('panel content-panel ' . $classes);
    if ($fragment) {
        $data = ['portal-fragment' => $id] + $data;
    }
    ?>
    <section class="<?= $escape($classes) ?>" id="<?= $escape($id) ?>" aria-labelledby="<?= $escape($headingId) ?>"
             <?php $renderDataAttributes($data); ?>>
        <?php $renderPanelHeading($headingId, $iconName, $title, $shortcut); ?>
        <?php $renderBody(); ?>
    </section>
    <?php
};

/**
 * Renderiza o cabeçalho compartilhado e delega as linhas à tela.
 *
 * @param list<string> $headings
 * @param array<string, ?string> $data
 */
$renderDataTable = static function (
    array $headings,
    callable $renderRows,
    ?string $caption = null,
    ?string $headingId = null,
    string $classes = '',
    string $frameClasses = '',
    array $data = [],
) use ($escape, $renderDataAttributes): void {
    ?>
    <div class="<?= $escape(trim('data-table-frame ' . $frameClasses)) ?>">
        <table class="<?= $escape(trim('data-table ' . $classes)) ?>"
               <?php if ($headingId !== null) : ?>aria-labelledby="<?= $escape($headingId) ?>"<?php endif; ?>
               <?php $renderDataAttributes($data); ?>>
            <?php if ($caption !== null) : ?>
                <caption><?= $escape($caption) ?></caption>
            <?php endif; ?>
            <thead>
                <tr>
                    <?php foreach ($headings as $heading) : ?>
                        <th scope="col"><?= $escape($heading) ?></th>
                    <?php endforeach; ?>
                </tr>
            </thead>
            <tbody>
                <?php $renderRows(); ?>
            </tbody>
        </table>
    </div>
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
) use ($escape, $renderDataTable): void {
    if ($rows === []) {
        return;
    }
    $renderDataTable(
        [$identifierTitle, 'Ações'],
        static function () use ($rows, $renderActions, $escape): void { ?>
            <?php foreach ($rows as $row) : ?>
                <tr id="<?= $escape($row['id']) ?>">
                    <th scope="row"><?= $escape($row['label']) ?></th>
                    <td><div class="catalog-row-actions"><?php $renderActions($row); ?></div></td>
                </tr>
            <?php endforeach; ?>
        <?php },
        headingId: $headingId,
        classes: 'catalog-table',
        frameClasses: 'catalog-table-frame',
    );
};
