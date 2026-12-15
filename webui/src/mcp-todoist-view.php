<?php

declare(strict_types=1);

$todoistUrl = $sectionUrl('mcp-todoist');
$profiles = $mcpTodoistState['profiles'] ?? [];
$vaults = $mcpTodoistState['vaults'] ?? [];
$fields = static function (string $action, ?string $name = null) use ($escape, $csrf, $mcpTodoistState): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="action" value="mcp-todoist:<?= $escape($action) ?>">
    <input type="hidden" name="revision" value="<?= $escape($mcpTodoistState['revision']) ?>">
    <?php if ($name !== null) : ?><input type="hidden" name="name" value="<?= $escape($name) ?>"><?php endif; ?>
<?php };

$iconButton = static function (string $symbol, string $label, string $id, ?string $dialog = null) use ($escape, $icon): void { ?>
    <button class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            id="<?= $escape($id) ?>" type="<?= $dialog === null ? 'submit' : 'button' ?>"
            aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?php if ($dialog !== null) : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"
            <?php else : ?>data-portal-busy-button<?php endif; ?>><?= $icon($symbol) ?></button>
<?php };

$dialog = static function (string $id, string $title, string $submit, string $pending, callable $renderFields,
    bool $remove = false) use ($escape, $todoistUrl, $vaults): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog data-portal-fit-viewport aria-labelledby="<?= $escape($id . '-title') ?>"
            data-portal-fallback-focus="<?= $vaults === [] ? 'mcp-todoist-configure-vault' : 'mcp-todoist-add-button' ?>">
        <header class="panel-header"><h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2></header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($todoistUrl) ?>" autocomplete="off"
                  data-portal-form data-portal-refresh-dialog data-portal-pending="<?= $escape($pending) ?>"
                  <?= $remove ? '' : 'data-portal-guard-unsaved data-mcp-todoist-editor' ?>>
                <div class="form-fields"><?php $renderFields(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $remove ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$editor = static function (?array $profile = null) use ($dialog, $fields, $escape, $vaults, $mcpTodoistState): void {
    $name = $profile['name'] ?? null;
    $id = $name === null ? 'mcp-todoist-add' : 'mcp-todoist-editor-' . $name;
    $entryId = $id . '-entry';
    $prefix = $mcpTodoistState['entry_prefix'];
    $suffix = $mcpTodoistState['entry_suffix'];
    $shownName = $name ?? $mcpTodoistState['suggested_name'];
    $defaultEntry = $shownName === '' ? '' : $prefix . $shownName . $suffix;
    $entry = $profile['credential_entry_path'] ?? $defaultEntry;
    $custom = $entry !== $defaultEntry;
    $vault = $profile['credential_profile'] ?? '';
    $vaultMissing = $vault !== '' && !in_array($vault, $vaults, true);
    $field = $profile['credential_field'] ?? 'password';
    $dialog($id, $name === null ? 'Adicionar perfil' : 'Editar perfil · ' . $name,
        $name === null ? 'Salvar como inativo' : 'Salvar alterações', 'Salvando perfil…',
        static function () use ($fields, $escape, $vaults, $name, $shownName, $profile, $id, $entryId, $prefix,
            $suffix, $entry, $custom, $vault, $vaultMissing, $field): void {
            $fields($name === null ? 'create' : 'edit'); ?>
            <div class="mcp-todoist-editor-grid">
                <label class="form-field"><span>Nome do perfil</span>
                    <input type="text" name="name" value="<?= $escape($shownName) ?>" autocomplete="off" autocapitalize="none"
                           spellcheck="false" <?= $name === null ? 'maxlength="64" pattern="[A-Za-z0-9_\-]+" data-keepass-entry-profile required' : 'readonly' ?>>
                </label>
                <label class="form-field"><span>Perfil KeePass</span>
                    <select name="credential_profile" required>
                        <option value=""<?= $vault === '' ? ' selected' : '' ?> disabled>Selecione o perfil KeePass</option>
                        <?php if ($vaultMissing) : ?><option value="<?= $escape($vault) ?>" selected><?= $escape($vault) ?> (indisponível)</option><?php endif; ?>
                        <?php foreach ($vaults as $item) : ?>
                            <option value="<?= $escape($item) ?>"<?= $item === $vault ? ' selected' : '' ?>><?= $escape($item) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
            </div>
            <label class="form-field"><span>Quando usar este perfil</span>
                <input type="text" name="description" maxlength="240" value="<?= $escape($profile['description'] ?? '') ?>" required>
            </label>
            <label class="switch-field"><span>Personalizar entrada KeePass</span>
                <input type="checkbox" name="customize_credential_entry_path" value="1" data-keepass-entry-customize
                       aria-controls="<?= $escape($entryId) ?>"<?= $custom ? ' checked' : '' ?>>
            </label>
            <label class="form-field"><span>Entrada KeePass do token</span>
                <input id="<?= $escape($entryId) ?>" type="text" name="credential_entry_path" maxlength="1024"
                       value="<?= $escape($entry) ?>" data-keepass-entry-prefix="<?= $escape($prefix) ?>"
                       data-keepass-entry-suffix="<?= $escape($suffix) ?>" data-keepass-entry-require-profile
                       autocapitalize="none" spellcheck="false" required<?= $custom ? '' : ' disabled' ?>>
            </label>
            <label class="form-field"><span>Campo KeePass</span>
                <select name="credential_field">
                    <option value="password"<?= $field === 'password' ? ' selected' : '' ?>>Senha</option>
                    <option value="notes"<?= $field === 'notes' ? ' selected' : '' ?>>Notas (reutilizar token existente)</option>
                </select>
            </label>
            <div class="mcp-todoist-entry-check">
                <button type="button" class="primary-button secondary-button" data-mcp-todoist-inspect
                        aria-controls="<?= $escape($id . '-entry-status') ?>">Verificar entrada</button>
                <small id="<?= $escape($id . '-entry-status') ?>" class="form-field-hint" role="status" data-mcp-todoist-status></small>
            </div>
            <input type="hidden" name="token_ticket" value="">
            <label class="form-field" data-mcp-todoist-token<?= $field === 'notes' ? ' hidden' : '' ?>><span>Token de API</span>
                <input type="password" name="token" data-portal-secret="token" maxlength="1024"
                       autocomplete="new-password" spellcheck="false"<?= $field === 'notes' ? ' disabled' : '' ?>>
                <small class="form-field-hint">Deixe vazio para reutilizar o token salvo nesta entrada.</small>
            </label>
            <label class="switch-field" data-mcp-todoist-replace hidden><span>Substituir o token salvo nesta entrada</span>
                <input type="checkbox" name="replace_token" value="1" disabled>
            </label>
        <?php });
};

$renderContentPanel('mcp-todoist-profiles', 'schedule', 'Perfis Todoist', static function () use (
    $profiles, $vaults, $todoistUrl, $mcpTodoistError, $renderCatalogTable, $fields, $iconButton, $dialog, $editor, $escape, $sectionUrl
): void {
    if ($mcpTodoistError !== null) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpTodoistError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($todoistUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    endif;
    if ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil para vincular uma conta Todoist ao MCP.</p></div>
    <?php else :
        $rows = array_map(static fn (array $profile): array => [
            'id' => 'mcp-todoist-profile-' . $profile['name'], 'label' => $profile['name'], 'profile' => $profile,
            'details' => [$profile['description'], ($profile['vault_missing'] ? 'Perfil KeePass indisponível · ' : 'KeePass · ')
                . $profile['credential_profile']],
        ], $profiles);
        $renderCatalogTable('mcp-todoist-profiles-title', 'Perfil', $rows, static function (array $row) use ($todoistUrl, $fields, $iconButton, $escape): void {
            $name = $row['label'];
            $enabled = $row['profile']['enabled'];
            $iconButton('edit', 'Editar · ' . $name, 'mcp-todoist-edit-' . $name, 'mcp-todoist-editor-' . $name); ?>
            <form method="post" action="<?= $escape($todoistUrl) ?>" data-portal-form data-portal-pending="Testando conexão…">
                <?php $fields('test', $name); $iconButton('test', 'Testar conexão · ' . $name, 'mcp-todoist-test-' . $name); ?>
            </form>
            <form method="post" action="<?= $escape($todoistUrl) ?>" data-portal-form data-portal-pending="Atualizando perfil…">
                <?php $fields($enabled ? 'disable' : 'enable', $name); ?>
                <button id="<?= $escape('mcp-todoist-active-' . $name) ?>" class="primary-button secondary-button catalog-icon-button activation-switch"
                        type="submit" role="switch" aria-checked="<?= $enabled ? 'true' : 'false' ?>"
                        aria-label="<?= $escape('Ativação do perfil ' . $name) ?>" title="<?= $enabled ? 'Inativar perfil' : 'Ativar perfil' ?>"
                        data-portal-busy-button><span class="activation-switch-icon" aria-hidden="true"></span></button>
            </form>
            <?php $iconButton('delete', 'Remover · ' . $name, 'mcp-todoist-remove-' . $name, 'mcp-todoist-delete-' . $name);
        }, mobileCards: true);
    endif; ?>
    <footer class="form-footer catalog-footer">
        <?php if ($vaults === []) : ?>
            <a id="mcp-todoist-configure-vault" class="primary-button secondary-button"
               href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a>
        <?php else : ?>
            <button type="button" id="mcp-todoist-add-button" class="primary-button"
                    data-portal-show-dialog="mcp-todoist-add" aria-haspopup="dialog">Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php if ($vaults !== []) { $editor(); }
    foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        $dialog('mcp-todoist-delete-' . $name, 'Remover perfil · ' . $name, 'Confirmar remoção', 'Removendo perfil…',
            static function () use ($fields, $name): void {
                $fields('remove', $name); ?>
                <input type="hidden" name="confirm" value="1">
                <p>A entrada KeePass e os dados da conta Todoist serão preservados.</p>
            <?php }, remove: true);
    }
}, classes: 'catalog-panel mcp-todoist-catalog');
