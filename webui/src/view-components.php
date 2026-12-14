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
    ?callable $renderStatus = null,
    ?string $id = null,
) use ($icon, $escape): void {
    ?>
    <div class="summary-card kpi-card"<?php if ($id !== null) : ?> id="<?= $escape($id) ?>"<?php endif; ?>>
        <dt><?= $icon($iconName) ?><?= $escape($title) ?></dt>
        <dd><?= $escape($value) ?><?php if ($increaseLabel !== null) : ?>
            <span class="kpi-increase" role="img" aria-label="<?= $escape($increaseLabel) ?>"
                  title="<?= $escape($increaseLabel) ?>"><?= $icon('arrow-up') ?></span>
        <?php endif; ?><?php if ($renderStatus !== null) : ?>
            <?php $renderStatus(); ?>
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
    ?string $id = null,
    bool $mobileCards = false,
) use ($escape, $renderDataAttributes): void {
    ?>
    <div class="<?= $escape(trim('data-table-frame ' . $frameClasses)) ?>">
        <table class="<?= $escape(trim('data-table ' . $classes)) ?>"
               <?= $mobileCards ? 'role="table"' : '' ?>
               <?php if ($id !== null) : ?>id="<?= $escape($id) ?>"<?php endif; ?>
               <?php if ($headingId !== null) : ?>aria-labelledby="<?= $escape($headingId) ?>"<?php endif; ?>
               <?php $renderDataAttributes($data); ?>>
            <?php if ($caption !== null) : ?>
                <caption><?= $escape($caption) ?></caption>
            <?php endif; ?>
            <thead<?= $mobileCards ? ' role="rowgroup"' : '' ?>>
                <tr<?= $mobileCards ? ' role="row"' : '' ?>>
                    <?php foreach ($headings as $heading) : ?>
                        <th scope="col"<?= $mobileCards ? ' role="columnheader"' : '' ?>><?= $escape($heading) ?></th>
                    <?php endforeach; ?>
                </tr>
            </thead>
            <tbody<?= $mobileCards ? ' role="rowgroup"' : '' ?>>
                <?php $renderRows(); ?>
            </tbody>
        </table>
    </div>
    <?php
};

/**
 * Renderiza os identificadores e seus detalhes com colunas opcionais de status e ações.
 *
 * @param list<array{id: string, label: string, details?: list<string>}> $rows
 */
$renderCatalogTable = static function (
    string $headingId,
    string $identifierTitle,
    array $rows,
    ?callable $renderActions = null,
    ?string $tableId = null,
    ?callable $renderStatus = null,
    bool $mobileCards = false,
) use ($escape, $renderDataTable): void {
    if ($rows === []) {
        return;
    }
    $headings = [$identifierTitle];
    if ($renderStatus !== null) {
        $headings[] = 'Status';
    }
    if ($renderActions !== null) {
        $headings[] = 'Ações';
    }
    $renderDataTable(
        $headings,
        static function () use ($rows, $renderActions, $renderStatus, $escape, $mobileCards): void { ?>
            <?php foreach ($rows as $row) : ?>
                <tr id="<?= $escape($row['id']) ?>"<?= $mobileCards ? ' role="row"' : '' ?>>
                    <th scope="row"<?= $mobileCards ? ' role="rowheader"' : '' ?>>
                        <?= $escape($row['label']) ?>
                        <?php foreach ($row['details'] ?? [] as $detail) : ?>
                            <small class="catalog-row-detail"><?= $escape($detail) ?></small>
                        <?php endforeach; ?>
                    </th>
                    <?php if ($renderStatus !== null) : ?>
                        <td<?= $mobileCards ? ' role="cell"' : '' ?>><?php $renderStatus($row); ?></td>
                    <?php endif; ?>
                    <?php if ($renderActions !== null) : ?>
                        <td<?= $mobileCards ? ' role="cell"' : '' ?>><div class="catalog-row-actions"><?php $renderActions($row); ?></div></td>
                    <?php endif; ?>
                </tr>
            <?php endforeach; ?>
        <?php },
        headingId: $headingId,
        classes: 'catalog-table',
        frameClasses: 'catalog-table-frame',
        id: $tableId,
        mobileCards: $mobileCards,
    );
};
