<?php

declare(strict_types=1);

if ($dataTablesError !== null) {
    renderPortalMessage('error', $dataTablesError, 'mcp-data-tables-configuration');
    return;
}

$catalogUrl = $sectionUrl($section);
$catalogRevision = $dataTablesState['revision'];
$catalogFallback = 'mcp-data-tables-tab-schemas';
require __DIR__ . '/mcp-profile-controls.php';

$schemaFields = static function (string $operation, array $schema) use ($fields, $escape): void {
    $fields($operation); ?>
    <input type="hidden" name="schema" value="<?= $escape($schema['id']) ?>">
    <input type="hidden" name="plan_revision" value="<?= $escape($schema['plan_revision']) ?>">
<?php };

$switchButton = static function (string $id, string $label, string $title, bool $checked, bool $disabled = false) use ($escape): void { ?>
    <button id="<?= $escape($id) ?>" type="submit" class="primary-button secondary-button catalog-icon-button activation-switch"
            aria-label="<?= $escape($label) ?>" title="<?= $escape($title) ?>" role="switch" aria-checked="<?= $checked ? 'true' : 'false' ?>"
            data-portal-busy-button<?= $disabled ? ' disabled' : '' ?>><span class="activation-switch-icon" aria-hidden="true"></span></button>
<?php };

$migrationList = static function (array $schema, bool $pendingOnly = false) use ($escape): void {
    foreach ($schema['migrations'] as $migration) :
        if ($pendingOnly && $migration['installed']) {
            continue;
        } ?>
        <div class="mcp-profile-section">
            <strong><?= $escape($migration['filename']) ?></strong>
            <?php if (!$pendingOnly && $schema['error'] === '') : ?>
                <small class="catalog-row-detail"><?= $migration['installed'] ? 'Aplicada' : 'Pendente' ?></small>
            <?php endif; ?>
            <ul>
                <?php foreach ($migration['operations'] as $operation) : ?><li><?= $escape($operation) ?></li><?php endforeach; ?>
            </ul>
        </div>
    <?php endforeach;
};

$schemaRow = static function (array $schema): array {
    $versions = static fn (array $values): string => $values === [] ? 'nenhuma'
        : implode(', ', array_map(static fn (int $version): string => sprintf('%04d', $version), $values));
    $details = [$schema['id'] . ($schema['skill'] === '' ? '' : ' · ' . $schema['skill'])];
    if ($schema['description'] !== '') {
        $details[] = $schema['description'];
    }
    if ($schema['error'] !== '') {
        $details[] = $schema['error'];
    } else {
        $details[] = 'Aplicadas · ' . $versions($schema['installed']) . ' | Pendentes · ' . $versions($schema['pending']);
    }
    if ($schema['enabled'] && ($schema['error'] !== '' || $schema['pending'] !== [])) {
        $details[] = $schema['error'] !== '' ? 'Uso suspenso até corrigir o problema.' : 'Uso suspenso até atualizar o schema.';
    }
    return [
        'id' => 'mcp-data-tables-schema-' . $schema['id'], 'label' => $schema['title'] ?: $schema['id'],
        'details' => $details, 'schema' => $schema,
        'canApply' => $schema['error'] === '' && $schema['pending'] !== [],
        'applyLabel' => $schema['installed'] === [] ? 'Instalar' : 'Atualizar',
    ];
};

$schemaActions = static function (array $row) use ($catalogUrl, $schemaFields, $iconButton, $switchButton, $escape): void {
    $schema = $row['schema'];
    $id = $schema['id'];
    $iconButton('eye', 'Detalhes · ' . $id, 'mcp-data-tables-details-' . $id, 'mcp-data-tables-info-' . $id);
    if ($row['canApply']) {
        $iconButton($schema['installed'] === [] ? 'install' : 'update', $row['applyLabel'] . ' · ' . $id,
            'mcp-data-tables-apply-' . $id, 'mcp-data-tables-review-' . $id);
    } ?>
    <form method="post" action="<?= $escape($catalogUrl) ?>" data-portal-form data-portal-pending="Validando integridade…">
        <?php $schemaFields('validate', $schema);
        $iconButton('test', 'Validar integridade · ' . $id, 'mcp-data-tables-validate-' . $id); ?>
    </form>
    <form method="post" action="<?= $escape($catalogUrl) ?>" data-portal-form data-portal-pending="Atualizando schema…">
        <?php $schemaFields($schema['enabled'] ? 'disable' : 'enable', $schema);
        $blocked = !$schema['enabled'] && ($schema['error'] !== '' || $schema['pending'] !== [] || $schema['installed'] === []);
        $title = $blocked ? 'Resolva as pendências antes de ativar' : ($schema['enabled'] ? 'Inativar schema' : 'Ativar schema');
        $switchButton('mcp-data-tables-active-' . $id, 'Ativação do schema ' . $id, $title, $schema['enabled'], $blocked); ?>
    </form>
<?php };

$schemaDialogs = static function (array $row) use ($escape, $migrationList, $dialog, $schemaFields, $catalogRevision): void {
    $schema = $row['schema'];
    $id = $schema['id']; ?>
    <dialog id="mcp-data-tables-info-<?= $escape($id) ?>" data-portal-dialog data-portal-fit-viewport
            aria-labelledby="mcp-data-tables-info-title-<?= $escape($id) ?>">
        <header class="panel-header"><h2 id="mcp-data-tables-info-title-<?= $escape($id) ?>"><?= $escape($row['label']) ?></h2></header>
        <div class="portal-dialog-body">
            <div class="form-fields">
                <strong><?= $escape($row['details'][0]) ?></strong>
                <?php if ($schema['description'] !== '') : ?><p><?= $escape($schema['description']) ?></p><?php endif; ?>
                <?php if ($schema['error'] !== '') : ?><p role="alert"><?= $escape($schema['error']) ?></p><?php endif; ?>
                <?php if ($schema['tables'] !== []) : ?>
                    <p><strong>Tabelas declaradas</strong><br><?= $escape(implode(', ', $schema['tables'])) ?></p>
                <?php endif;
                $migrationList($schema); ?>
            </div>
        </div>
        <footer class="form-footer"><button class="primary-button secondary-button" type="button" data-portal-close-dialog>Fechar</button></footer>
    </dialog>
    <?php if ($row['canApply']) {
        // Uma revisão nova deve receber uma confirmação nova, mesmo quando o portal preserva campos alterados.
        $confirmationId = 'mcp-data-tables-confirm-' . $id . '-' . $schema['plan_revision'] . '-' . $catalogRevision;
        $dialog('mcp-data-tables-review-' . $id, $row['applyLabel'] . ' · ' . $id, 'Aplicar migrações', 'Aplicando migrações…',
            static function () use ($schemaFields, $schema, $migrationList, $confirmationId, $escape): void {
                $schemaFields('apply', $schema); ?>
                <p>Confira as migrações pendentes antes de alterar o banco de dados da instância.</p>
                <?php $migrationList($schema, true); ?>
                <label class="form-field"><span>Digite APLICAR para confirmar</span>
                    <input id="<?= $escape($confirmationId) ?>" type="text" name="confirm" pattern="APLICAR" autocomplete="off" spellcheck="false" required>
                    <?php if (!$schema['enabled']) : ?>
                        <small class="form-field-hint">O schema continuará inativo até você ativá-lo no catálogo.</small>
                    <?php endif; ?>
                </label>
            <?php }, mode: 'apply');
    }
};

$tabs = ['schemas' => ['Schemas', 'data-tables'], 'autoria' => ['Autoria', 'edit']];
?>
<div class="cloudflare-tabs mcp-data-tables-tabs" data-portal-tabs>
    <div class="cloudflare-tablist" role="tablist" aria-label="Configurações de Tabelas de dados">
        <?php foreach ($tabs as $tab => [$label, $symbol]) : ?>
            <a class="cloudflare-tab" id="mcp-data-tables-tab-<?= $tab ?>" role="tab" data-portal-tab="<?= $tab ?>"
               href="<?= $escape($catalogUrl . '&tab=' . $tab) ?>" aria-controls="mcp-data-tables-panel-<?= $tab ?>"
               aria-selected="<?= $tab === $dataTablesTab ? 'true' : 'false' ?>"
               tabindex="<?= $tab === $dataTablesTab ? '0' : '-1' ?>"><?= $icon($symbol) ?><span><?= $label ?></span></a>
        <?php endforeach; ?>
    </div>
    <div id="mcp-data-tables-panel-schemas" role="tabpanel" data-portal-panel="schemas" aria-labelledby="mcp-data-tables-tab-schemas"
         tabindex="0"<?= $dataTablesTab === 'schemas' ? '' : ' hidden' ?>>
        <div class="workspace-panels">
            <?php $renderContentPanel('mcp-data-tables-schemas', 'data-tables', 'Schemas', static function () use (
                $dataTablesState, $renderCatalogTable, $schemaRow, $schemaActions, $schemaDialogs
            ): void {
                if ($dataTablesState['schemas'] === []) : ?>
                    <div class="form-fields">
                        <p>Nenhum schema encontrado nas skills do Shikigami.</p>
                        <p class="form-field-hint">O catálogo procura definições em <code>shikigami-skills/*/schemas/*/schema.toml</code>.</p>
                    </div>
                    <?php return;
                endif;
                $rows = array_map($schemaRow, $dataTablesState['schemas']);
                $renderCatalogTable('mcp-data-tables-schemas-title', 'Schema', $rows, $schemaActions, mobileCards: true);
                foreach ($rows as $row) {
                    $schemaDialogs($row);
                }
            }, classes: 'catalog-panel mcp-profile-catalog'); ?>
        </div>
    </div>
    <div id="mcp-data-tables-panel-autoria" role="tabpanel" data-portal-panel="autoria" aria-labelledby="mcp-data-tables-tab-autoria"
         tabindex="0"<?= $dataTablesTab === 'autoria' ? '' : ' hidden' ?>>
        <div class="workspace-panels">
            <?php $renderContentPanel('mcp-data-tables-authoring-settings', 'edit', 'Autoria de schemas', static function () use (
                $dataTablesState, $catalogUrl, $fields, $switchButton, $escape
            ): void {
                $active = $dataTablesState['schema_authoring_enabled']; ?>
                <form id="mcp-data-tables-authoring-form" method="post" action="<?= $escape($catalogUrl . '&tab=autoria') ?>"
                      data-portal-form data-portal-pending="Atualizando autoria…">
                    <?php $fields('authoring'); ?>
                    <input type="hidden" name="enabled" value="<?= $active ? '0' : '1' ?>">
                    <div class="form-fields">
                        <div class="mcp-schema-authoring">
                            <strong>Permitir autoria de schemas</strong>
                            <?php $switchButton('mcp-data-tables-authoring', 'Permitir autoria de schemas',
                                $active ? 'Desabilitar autoria' : 'Habilitar autoria', $active); ?>
                        </div>
                        <p>Esta opção publica o workflow <code>data-tables-schema-authoring</code> para orientar o agente
                            quando você solicitar a criação ou a evolução de um schema nas skills do Shikigami.</p>
                        <p class="form-field-hint">Ativar a autoria não cria schemas nem altera bancos de dados.
                            A instalação e a atualização continuam sob seu controle na aba Schemas.</p>
                    </div>
                </form>
            <?php }); ?>
        </div>
    </div>
</div>
