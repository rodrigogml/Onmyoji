<?php

declare(strict_types=1);

$mcpUrl = $eccovoxUrl('mcp');
$catalogRevision = $eccovoxState['revision'];
$work = $eccovoxState['work'];
$openDialog = static function (string $id, string $title) use ($escape): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog data-portal-fit-viewport
            data-portal-fallback-focus="eccovox-add-button" aria-labelledby="<?= $escape($id . '-title') ?>">
        <header class="panel-header"><h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2></header>
<?php };
$closeDialog = static function (string $id, string $submit, bool $danger = false) use ($escape): void { ?>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $danger ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };
$renderProfileEditor = static function (?array $profile = null) use (
    $eccovoxState, $work, $mcpUrl, $catalogRevision, $escape, $formTokens, $capabilityField, $capabilityCheck, $openDialog, $closeDialog
): void {
    $name = $profile['name'] ?? null;
    $id = $name === null ? 'eccovox-add' : 'eccovox-editor-' . $name;
    $openDialog($id, $name === null ? 'Adicionar perfil EccoVox' : 'Editar perfil · ' . $name); ?>
    <div class="portal-dialog-body">
        <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($mcpUrl) ?>" data-portal-form
              data-portal-refresh-dialog data-portal-guard-unsaved data-eccovox-editor="mcp" data-portal-pending="Salvando perfil…">
            <?php $formTokens($name === null ? 'create' : 'edit', $catalogRevision, $name); ?>
            <div class="form-fields">
                <?php if ($name === null) : ?>
                    <label class="form-field"><span>Nome do perfil</span>
                        <input type="text" name="name" maxlength="64" pattern="[A-Za-z0-9_\-]+" autocomplete="off"
                               autocapitalize="none" spellcheck="false" required>
                    </label>
                <?php endif; ?>
                <label class="form-field"><span>Quando usar este perfil</span>
                    <input type="text" name="description" maxlength="240" value="<?= $escape($profile['description'] ?? '') ?>" required>
                </label>
                <label class="form-field"><span>Endpoint HTTP</span>
                    <input type="url" name="base_url" maxlength="2048" value="<?= $escape($profile['base_url'] ?? $eccovoxState['endpoint']) ?>"
                           autocomplete="off" spellcheck="false" required>
                </label>
                <label class="switch-field"><span>Permitir IP de rede privada confiável</span>
                    <input type="checkbox" role="switch" name="allow_private_network" value="1"
                           <?= ($profile['allow_private_network'] ?? false) ? ' checked' : '' ?>>
                </label>
                <div class="eccovox-form-grid">
                    <?php
                    $capabilityField('voice', 'Voz padrão', 'voices', $profile['voice'] ?? '', 'Herdar do runtime');
                    $capabilityField('language', 'Idioma padrão', 'languages', $profile['language'] ?? '', 'Herdar do runtime');
                    ?>
                </div>
                <?php $capabilityCheck(); ?>
                <div class="eccovox-form-grid">
                    <?php foreach (['readable_roots' => 'Pastas de leitura', 'writable_roots' => 'Pastas de escrita'] as $field => $label) : ?>
                        <label class="form-field"><span><?= $escape($label) ?></span>
                            <textarea name="<?= $escape($field) ?>" rows="3" maxlength="4096"><?= $escape(implode("\n", $profile[$field] ?? [$work])) ?></textarea>
                        </label>
                    <?php endforeach; ?>
                </div>
                <small class="form-field-hint">Informe uma pasta do Work por linha.</small>
                <label class="form-field"><span>Pasta de saída padrão (opcional)</span>
                    <input type="text" name="default_output_directory" maxlength="2048"
                           value="<?= $escape($profile['default_output_directory'] ?? '') ?>" spellcheck="false">
                    <small class="form-field-hint">Se estiver vazia, o EccoVox usa a pasta automática de saída em uma raiz de escrita.</small>
                </label>
            </div>
        </form>
    </div>
    <?php $closeDialog($id, $name === null ? 'Salvar como inativo' : 'Salvar alterações');
};
$catalogAction = static function (string $symbol, string $label, ?string $dialog = null) use ($escape, $icon): void { ?>
    <button type="<?= $dialog === null ? 'submit' : 'button' ?>" class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?php if ($dialog === null) : ?>data-portal-busy-button<?php else : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"<?php endif; ?>>
        <?= $icon($symbol) ?>
    </button>
<?php };
$renderContentPanel('eccovox-profiles', 'microphone', 'Perfis EccoVox', static function () use (
    $profiles, $channels, $links, $work, $catalogRevision, $renderCatalogTable, $escape, $mcpUrl, $formTokens,
    $catalogAction, $openDialog, $closeDialog, $renderProfileEditor
): void {
    $rows = [];
    foreach ($profiles as $profile) {
        $name = $profile['name'];
        $bound = array_keys($links, $name, true);
        $details = [$profile['description'], $profile['base_url']];
        if ($bound !== []) {
            $details[] = 'Gateway · ' . implode(', ', array_intersect_key($channels, array_fill_keys($bound, true)));
        }
        $rows[] = ['id' => 'eccovox-profile-' . $name, 'label' => $name, 'details' => $details, 'enabled' => $profile['enabled']];
    }
    if ($rows === []) : ?><div class="form-fields"><p>Nenhum perfil EccoVox cadastrado.</p></div><?php endif;
    $renderCatalogTable('eccovox-profiles-title', 'Perfil', $rows, static function (array $row) use (
        $catalogAction, $formTokens, $catalogRevision, $mcpUrl, $escape
    ): void {
        $name = $row['label'];
        $enabled = $row['enabled'];
        $catalogAction('edit', 'Editar · ' . $name, 'eccovox-editor-' . $name); ?>
        <form method="post" action="<?= $escape($mcpUrl) ?>" data-portal-form data-portal-pending="Testando o runtime…">
            <?php $formTokens('test', $catalogRevision, $name); $catalogAction('test', 'Testar conexão · ' . $name); ?>
        </form>
        <form method="post" action="<?= $escape($mcpUrl) ?>" data-portal-form data-portal-pending="Atualizando perfil…">
            <?php $formTokens($enabled ? 'disable' : 'enable', $catalogRevision, $name); ?>
            <button id="<?= $escape('eccovox-active-' . $name) ?>" class="primary-button secondary-button catalog-icon-button activation-switch"
                    type="submit" role="switch" aria-checked="<?= $enabled ? 'true' : 'false' ?>"
                    aria-label="<?= $escape('Ativação do perfil ' . $name) ?>" title="<?= $enabled ? 'Inativar perfil' : 'Ativar perfil' ?>"
                    data-portal-busy-button><span class="activation-switch-icon" aria-hidden="true"></span></button>
        </form>
        <?php $catalogAction('delete', 'Remover · ' . $name, 'eccovox-delete-' . $name);
    }, mobileCards: true);
    ?>
    <footer class="form-footer">
        <?php if ($work === '') : ?>
            <p>Configure o Work da instância para criar um perfil.</p>
        <?php else : ?>
            <button type="button" id="eccovox-add-button" class="primary-button" data-portal-show-dialog="eccovox-add"
                    aria-haspopup="dialog">Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php
    if ($work !== '') { $renderProfileEditor(); }
    foreach ($profiles as $profile) {
        $renderProfileEditor($profile);
        $name = $profile['name'];
        $id = 'eccovox-delete-' . $name;
        $openDialog($id, 'Remover perfil · ' . $name); ?>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($mcpUrl) ?>" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="Removendo perfil…">
                <?php $formTokens('remove', $catalogRevision, $name); ?>
                <input type="hidden" name="confirm" value="1">
                <div class="form-fields"><p>Remover a configuração de <?= $escape($name) ?> do catálogo?</p></div>
            </form>
        </div>
        <?php $closeDialog($id, 'Remover perfil', true);
    }
}, classes: 'catalog-panel mcp-profile-catalog');
