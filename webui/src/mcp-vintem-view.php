<?php

declare(strict_types=1);

$vintemUrl = $sectionUrl('mcp-vintem');
$profiles = $mcpVintemState['profiles'] ?? [];
$vaults = $mcpVintemState['vaults'] ?? [];
$tokenEditor = $mcpVintemTokenEditor ?? null;
$modeLabels = ['read' => 'Consulta', 'write' => 'Consulta e operação'];
$fields = static function (string $action, string $name, ?string $revision = null) use ($csrf, $mcpVintemState, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($revision ?? $mcpVintemState['revision']) ?>">
    <input type="hidden" name="action" value="mcp-vintem:<?= $escape($action) ?>">
    <?php if ($name !== '') : ?>
        <input type="hidden" name="name" value="<?= $escape($name) ?>">
    <?php endif; ?>
<?php };

$iconButton = static function (string $symbol, string $label, ?string $dialog = null, ?string $id = null) use ($icon, $escape): void { ?>
    <button class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            type="<?= $dialog === null ? 'submit' : 'button' ?>" aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?= $id === null ? '' : 'id="' . $escape($id) . '"' ?>
            <?php if ($dialog !== null) : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"<?php else : ?>data-portal-busy-button<?php endif; ?>>
        <span><?= $icon($symbol) ?></span>
        <?php if ($dialog === null) : ?><span data-portal-busy-label aria-hidden="true"></span><?php endif; ?>
    </button>
<?php };

$dialog = static function (string $id, string $title, string $submit, string $pending, callable $contents, bool $remove = false,
    string $close = 'Cancelar', ?string $openOnRefresh = null) use ($escape, $vintemUrl): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>"
            <?php if ($openOnRefresh !== null) : ?>data-portal-open-on-refresh="<?= $escape($openOnRefresh) ?>"<?php endif; ?>>
        <header class="panel-header">
            <h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" action="<?= $escape($vintemUrl) ?>" method="post" autocomplete="off"
                  data-portal-form data-portal-refresh-dialog data-portal-pending="<?= $escape($pending) ?>"<?= !$remove && $openOnRefresh === null ? ' data-portal-guard-unsaved' : '' ?>>
                <div class="form-fields"><?php $contents(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog><?= $escape($close) ?></button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $remove ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$editor = static function (?array $profile = null) use ($fields, $dialog, $escape, $vaults, $modeLabels, $mcpVintemState): void {
    $name = $profile['name'] ?? '';
    $creating = $name === '';
    $dialogId = $creating ? 'mcp-vintem-add' : 'mcp-vintem-edit-' . $name;
    $rootsId = $dialogId . '-roots';
    $entryId = $dialogId . '-entry';
    $dialog($dialogId,
        $creating ? 'Adicionar perfil' : 'Editar perfil · ' . $name, $creating ? 'Salvar como inativo' : 'Salvar alterações',
        'Salvando perfil…', static function () use ($fields, $escape, $vaults, $modeLabels, $mcpVintemState, $profile, $name, $creating, $rootsId, $entryId): void {
            $fields($creating ? 'create' : 'edit', $name);
            $vault = $profile['credential_profile'] ?? '';
            $entryPrefix = $mcpVintemState['entry_prefix'];
            $defaultEntry = $entryPrefix . $name;
            $entry = $profile['credential_entry_path'] ?? $defaultEntry;
            $custom = $entry !== $defaultEntry;
            ?>
            <?php if ($creating) : ?>
                <label class="form-field"><span>Nome interno</span>
                    <input type="text" name="name" maxlength="64" pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,63}"
                           placeholder="Ex. pessoal" autocapitalize="none" spellcheck="false" data-vintem-profile-name required>
                </label>
            <?php endif; ?>
            <label class="form-field"><span>Quando usar este perfil</span>
                <input type="text" name="description" value="<?= $escape($profile['description'] ?? '') ?>" maxlength="240"
                       placeholder="Ex. Finanças pessoais" required>
            </label>
            <label class="form-field"><span>Origem HTTPS</span>
                <input type="url" name="origin" value="<?= $escape($profile['origin'] ?? $mcpVintemState['default_origin']) ?>" maxlength="300" required>
            </label>
            <label class="form-field"><span>Acesso do agente</span>
                <select name="mode">
                    <?php foreach ($modeLabels as $mode => $label) : ?>
                        <option value="<?= $escape($mode) ?>"<?= $mode === ($profile['mode'] ?? 'read') ? ' selected' : '' ?>><?= $escape($label) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="form-field"><span>Perfil KeePass</span>
                <select name="credential_profile" required>
                    <option value=""<?= in_array($vault, $vaults, true) ? '' : ' selected' ?> disabled>Selecione o perfil KeePass</option>
                    <?php foreach ($vaults as $item) : ?>
                        <option value="<?= $escape($item) ?>"<?= $item === $vault ? ' selected' : '' ?>><?= $escape($item) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="switch-field">
                <span>Personalizar entrada KeePass</span>
                <input type="checkbox" name="customize_credential_entry_path" value="1" data-vintem-customize-path
                       aria-controls="<?= $escape($entryId) ?>"<?= $custom ? ' checked' : '' ?>>
            </label>
            <label class="form-field"><span>Entrada KeePass do token</span>
                <input id="<?= $escape($entryId) ?>" type="text" name="credential_entry_path" value="<?= $escape($entry) ?>" maxlength="512"
                       data-vintem-entry-prefix="<?= $escape($entryPrefix) ?>" autocapitalize="none" spellcheck="false" required<?= $custom ? '' : ' readonly' ?>>
            </label>
            <label class="form-field"><span>Campo KeePass do token</span>
                <input type="text" name="credential_field" value="<?= $escape($profile['credential_field'] ?? 'password') ?>" maxlength="128"
                       autocapitalize="none" spellcheck="false" required>
            </label>
            <div class="form-field">
                <label for="<?= $escape($rootsId) ?>">Diretórios para importar CSV</label>
                <textarea id="<?= $escape($rootsId) ?>" name="readable_roots" rows="3" maxlength="41000" autocapitalize="none" spellcheck="false"
                          placeholder="Um caminho absoluto do Work por linha" aria-describedby="<?= $escape($rootsId . '-hint') ?>"><?= $escape(implode("\n", $profile['readable_roots'] ?? [])) ?></textarea>
                <small id="<?= $escape($rootsId . '-hint') ?>" class="form-field-hint">Deixe vazio para desabilitar a importação.</small>
            </div>
        <?php });
};

$renderContentPanel('mcp-vintem-profiles', 'vintem', 'Perfis Vintém', static function () use (
    $profiles, $vaults, $modeLabels, $vintemUrl, $mcpVintemError, $renderCatalogTable, $fields, $iconButton, $dialog, $editor, $escape, $sectionUrl, $tokenEditor
): void {
    if ($mcpVintemError !== null) { ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpVintemError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($vintemUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    }
    if ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil para conectar uma conta do Vintém com um token do KeePass.</p></div>
    <?php else :
        $rows = array_map(static fn (array $profile): array => [
            'id' => 'mcp-vintem-profile-' . $profile['name'], 'label' => $profile['name'], 'profile' => $profile,
            'details' => [$profile['description'], $profile['origin'], $modeLabels[$profile['mode']]],
        ], $profiles);
        $renderCatalogTable('mcp-vintem-profiles-title', 'Perfil', $rows, static function (array $row) use ($vintemUrl, $fields, $iconButton, $escape): void {
            $profile = $row['profile'];
            $name = $profile['name'];
            $enabled = $profile['enabled'];
            $iconButton('edit', 'Editar · ' . $name, 'mcp-vintem-edit-' . $name); ?>
            <form method="post" action="<?= $escape($vintemUrl) ?>" data-portal-form data-portal-pending="Consultando entrada KeePass…">
                <?php $fields('token_check', $name); $iconButton('key', 'Gerenciar token · ' . $name, id: 'mcp-vintem-token-button-' . $name); ?>
            </form>
            <form method="post" action="<?= $escape($vintemUrl) ?>" data-portal-form data-portal-pending="Testando conexão…">
                <?php $fields('test', $name); $iconButton('test', 'Testar conexão · ' . $name); ?>
            </form>
            <form method="post" action="<?= $escape($vintemUrl) ?>" data-portal-form data-portal-pending="Verificando perfil…">
                <?php $fields($enabled ? 'disable' : 'enable', $name); ?>
                <button class="primary-button secondary-button catalog-icon-button activation-switch"
                        id="mcp-vintem-active-<?= $escape($name) ?>" type="submit" role="switch"
                        aria-checked="<?= $enabled ? 'true' : 'false' ?>" aria-label="<?= $escape('Ativação do perfil ' . $name) ?>"
                        title="<?= $enabled ? 'Inativar perfil' : 'Ativar perfil' ?>" data-portal-busy-button>
                    <span class="activation-switch-icon" aria-hidden="true"></span>
                    <span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php $iconButton('delete', 'Remover · ' . $name, 'mcp-vintem-remove-' . $name); ?>
        <?php }, renderStatus: static function (array $row): void {
            echo $row['profile']['enabled'] ? 'Ativo' : 'Inativo';
            if ($row['profile']['vault_missing']) : ?><small class="catalog-row-detail">Perfil KeePass indisponível</small><?php endif;
        });
    endif; ?>
    <footer class="form-footer catalog-footer">
        <?php if ($vaults === []) : ?>
            <a class="primary-button secondary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a>
        <?php else : ?>
            <button class="primary-button" id="mcp-vintem-add-button" type="button" data-portal-show-dialog="mcp-vintem-add" aria-haspopup="dialog">Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php if ($vaults !== []) { $editor(); } ?>
    <?php foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        $dialog('mcp-vintem-remove-' . $name, 'Remover perfil · ' . $name, 'Confirmar remoção', 'Removendo perfil…',
            static function () use ($fields, $name): void {
                $fields('remove', $name); ?>
                <input type="hidden" name="confirm" value="1">
                <p>A entrada do token continuará no cofre KeePass.</p>
            <?php }, true);
    }
    if ($tokenEditor !== null) {
        $state = $tokenEditor['state'];
        $found = in_array($state, ['saved_token', 'saved_value'], true);
        $available = $state !== 'unavailable';
        $message = match ($state) {
            'missing_entry' => 'A entrada ainda não existe. Salve o token para criá-la no KeePass.',
            'empty_field' => 'A entrada existe e o campo está vazio. Salve o token para preenchê-lo.',
            'saved_token' => 'Já existe um token neste campo. Você pode mantê-lo ou informar outro para substituí-lo.',
            'saved_value' => 'O campo está preenchido com um valor em outro formato. Informe um token do Vintém para substituí-lo.',
            default => $tokenEditor['message'],
        };
        $dialog('mcp-vintem-token', 'Token do Vintém · ' . $tokenEditor['name'],
            $available ? ($found ? 'Substituir token' : 'Salvar token no KeePass') : 'Verificar novamente',
            $available ? 'Salvando token no KeePass…' : 'Consultando entrada KeePass…',
            static function () use ($fields, $escape, $tokenEditor, $available, $found, $message): void {
                $fields($available ? 'token_save' : 'token_check', $tokenEditor['name'], $tokenEditor['profile_revision']); ?>
                <div class="form-field">
                    <span>Entrada KeePass</span>
                    <p class="form-field-hint"><?= $escape($tokenEditor['credential_profile'] . ' · ' . $tokenEditor['entry_path'] . ' · ' . $tokenEditor['field']) ?></p>
                    <p class="form-field-hint" id="mcp-vintem-token-status" data-vintem-token-state="<?= $escape($tokenEditor['state']) ?>"><?= $escape($message) ?></p>
                </div>
                <?php if ($available) : ?>
                    <input type="hidden" name="token_ticket" value="<?= $escape($tokenEditor['ticket']) ?>">
                    <?php if ($found) : ?><input type="hidden" name="replace_token" value="1"><?php endif; ?>
                    <label class="form-field"><span><?= $found ? 'Novo token' : 'Token de integração' ?></span>
                        <input type="password" name="token" data-portal-secret="token" autocomplete="new-password" spellcheck="false"
                               pattern="vintem_[0-9a-f]{32}_[0-9a-f]{64}" maxlength="104" aria-describedby="mcp-vintem-token-status" required>
                    </label>
                <?php endif; ?>
            <?php }, close: $state === 'saved_token' ? 'Manter token atual' : 'Fechar',
            openOnRefresh: 'mcp-vintem-token-button-' . $tokenEditor['name']);
    }
}, classes: 'catalog-panel mcp-vintem-catalog');
