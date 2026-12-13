<?php

declare(strict_types=1);

$profiles = $mcpCloudflareState['profiles'] ?? [];
$vaults = $mcpCloudflareState['vaults'] ?? [];
$url = $sectionUrl('mcp-cloudflare');
$fields = static function (string $action, ?string $name = null) use ($csrf, $mcpCloudflareState, $escape): void { ?>
    <input type="hidden" name="action" value="mcp-cloudflare:<?= $escape($action) ?>">
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($mcpCloudflareState['revision']) ?>">
    <?php if ($name !== null) : ?><input type="hidden" name="name" value="<?= $escape($name) ?>"><?php endif; ?>
<?php };

$iconButton = static function (string $symbol, string $label, ?string $dialog = null) use ($icon, $escape): void { ?>
    <button class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            type="<?= $dialog === null ? 'submit' : 'button' ?>" aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?php if ($dialog === null) : ?>data-portal-busy-button<?php else : ?>
                data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"
            <?php endif; ?>>
        <span><?= $icon($symbol) ?></span>
        <?php if ($dialog === null) : ?><span data-portal-busy-label aria-hidden="true"></span><?php endif; ?>
    </button>
<?php };

$dialog = static function (string $id, string $title, callable $body, bool $removing = false) use ($escape, $url): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>">
        <header class="panel-header"><h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2></header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($url) ?>" autocomplete="off"
                  data-portal-form data-portal-refresh-dialog<?= $removing ? '' : ' data-portal-guard-unsaved' ?>
                  data-portal-pending="<?= $removing ? 'Removendo perfil…' : 'Processando perfil Cloudflare…' ?>">
                <div class="form-fields"><?php $body(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" class="primary-button<?= $removing ? ' danger-button' : '' ?>" form="<?= $escape($id . '-form') ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $removing ? 'Confirmar remoção' : 'Salvar perfil' ?></button>
            <?php if (!$removing) : ?>
                <button type="submit" name="intent" value="check_credential" class="primary-button secondary-button"
                        form="<?= $escape($id . '-form') ?>" data-portal-omit-secrets data-portal-busy-button="keep-label"
                        data-portal-pending="Verificando KeePass…">Verificar KeePass</button>
                <button type="submit" name="intent" value="test_draft" class="primary-button secondary-button"
                        form="<?= $escape($id . '-form') ?>" data-portal-retain-secret data-portal-busy-button="keep-label"
                        data-portal-pending="Testando conexão…">Testar conexão</button>
            <?php endif; ?>
        </footer>
    </dialog>
<?php };

$editor = static function (?array $profile = null) use ($mcpCloudflareState, $vaults, $dialog, $fields, $escape): void {
    $creating = $profile === null;
    $name = $profile['name'] ?? $mcpCloudflareState['default_name'];
    $id = $creating ? 'mcp-cloudflare-add' : 'mcp-cloudflare-edit-' . $name;
    $prefix = $mcpCloudflareState['entry_prefix'];
    $suffix = ':ApiToken';
    $defaultEntry = $name === '' ? '' : $prefix . $name . $suffix;
    $entry = $profile['credential_entry_path'] ?? $defaultEntry;
    $custom = $entry !== $defaultEntry;
    $vault = $profile['credential_profile'] ?? '';
    $dialog($id, $creating ? 'Adicionar perfil' : 'Editar perfil · ' . $name, static function () use (
        $creating, $name, $profile, $fields, $escape, $id, $prefix, $suffix, $entry, $custom, $vault, $vaults
    ): void {
        $fields($creating ? 'create' : 'edit', $creating ? null : $name);
        ?>
        <?php if ($creating) : ?>
            <label class="form-field"><span>Nome interno</span>
                <input name="name" value="<?= $escape($name) ?>" maxlength="64" pattern="[A-Za-z0-9_\-]+"
                       autocapitalize="none" spellcheck="false" data-keepass-entry-profile required>
            </label>
        <?php endif; ?>
        <label class="form-field"><span>Quando usar este perfil</span>
            <input name="description" value="<?= $escape($profile['description'] ?? '') ?>" maxlength="240" required>
        </label>
        <label class="form-field"><span>Zone ID padrão (opcional)</span>
            <input name="zone_id" value="<?= $escape($profile['zone_id'] ?? '') ?>" autocapitalize="none" spellcheck="false">
        </label>
        <label class="form-field"><span>Perfil KeePass</span>
            <select name="credential_profile" required>
                <option value="" disabled<?= $vault === '' ? ' selected' : '' ?>>Selecione o perfil KeePass</option>
                <?php if ($vault !== '' && !in_array($vault, $vaults, true)) : ?>
                    <option value="<?= $escape($vault) ?>" selected><?= $escape($vault) ?> (indisponível)</option>
                <?php endif; ?>
                <?php foreach ($vaults as $item) : ?>
                    <option value="<?= $escape($item) ?>"<?= $item === $vault ? ' selected' : '' ?>><?= $escape($item) ?></option>
                <?php endforeach; ?>
            </select>
        </label>
        <label class="switch-field">
            <span>Personalizar entrada KeePass</span>
            <input type="checkbox" name="customize_credential_entry_path" value="1" data-keepass-entry-customize
                   aria-controls="<?= $escape($id . '-entry') ?>"<?= $custom ? ' checked' : '' ?>>
        </label>
        <label class="form-field"><span>Entrada KeePass do token</span>
            <input id="<?= $escape($id . '-entry') ?>" name="credential_entry_path" value="<?= $escape($entry) ?>" maxlength="512"
                   data-keepass-entry-prefix="<?= $escape($prefix) ?>" data-keepass-entry-suffix="<?= $escape($suffix) ?>"
                   data-keepass-entry-require-profile autocapitalize="none" spellcheck="false" required<?= $custom ? '' : ' disabled' ?>>
        </label>
        <?php if (($profile['credential_field'] ?? '') === 'notes') : ?>
            <p class="form-field-hint">Este perfil usa Notas. Ao informar um novo token, o perfil passa a usar Senha.</p>
        <?php endif; ?>
        <label class="form-field"><span>Novo API Token (opcional)</span>
            <input type="password" name="token" data-portal-secret="token" autocomplete="new-password" maxlength="2048" spellcheck="false"
                   aria-describedby="<?= $escape($id . '-token-hint') ?>">
            <small id="<?= $escape($id . '-token-hint') ?>" class="form-field-hint">Deixe em branco para usar a credencial salva.</small>
        </label>
        <label class="switch-field">
            <span>Permitir substituir o token em Senha. A troca afeta todos os usos da mesma entrada.</span>
            <input type="checkbox" name="replace_token" value="1">
        </label>
        <?php if ($creating) : ?>
            <label class="switch-field"><span>Salvar desabilitado</span><input type="checkbox" name="start_disabled" value="1"></label>
        <?php endif; ?>
    <?php });
};

$renderContentPanel('mcp-cloudflare-profiles', 'cloudflare', 'Perfis DNS', static function () use (
    $profiles, $vaults, $url, $mcpCloudflareError, $renderCatalogTable, $fields, $iconButton, $dialog, $editor, $escape, $sectionUrl
): void {
    if ($mcpCloudflareError !== null) { ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpCloudflareError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($url) ?>">Tentar novamente</a></footer>
        <?php return;
    }
    if ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil para o agente consultar zonas e operar registros DNS na Cloudflare.</p></div>
    <?php else :
        $rows = array_map(static fn (array $profile): array => [
            'id' => 'mcp-cloudflare-profile-' . $profile['name'], 'label' => $profile['name'], 'profile' => $profile,
            'details' => $profile['zone_id'] === '' ? [$profile['description']] : [$profile['description'], 'Zone ID ' . $profile['zone_id']],
        ], $profiles);
        $renderCatalogTable('mcp-cloudflare-profiles-title', 'Perfil', $rows, static function (array $row) use ($url, $fields, $iconButton, $escape): void {
            $profile = $row['profile'];
            $name = $profile['name'];
            $enabled = $profile['enabled'];
            $iconButton('edit', 'Editar · ' . $name, 'mcp-cloudflare-edit-' . $name); ?>
            <form method="post" action="<?= $escape($url) ?>" data-portal-form data-portal-pending="Testando conexão…">
                <?php $fields('test', $name); $iconButton('test', 'Testar conexão · ' . $name); ?>
            </form>
            <form method="post" action="<?= $escape($url) ?>" data-portal-form data-portal-pending="Atualizando perfil…">
                <?php $fields($enabled ? 'disable' : 'enable', $name); ?>
                <button class="primary-button secondary-button catalog-icon-button activation-switch"
                        type="submit" role="switch" aria-checked="<?= $enabled ? 'true' : 'false' ?>"
                        aria-label="<?= $escape('Habilitação do perfil ' . $name) ?>"
                        title="<?= $enabled ? 'Desabilitar perfil' : 'Habilitar perfil' ?>" data-portal-busy-button>
                    <span class="activation-switch-icon" aria-hidden="true"></span>
                    <span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php $iconButton('delete', 'Remover · ' . $name, 'mcp-cloudflare-remove-' . $name);
        }, renderStatus: static function (array $row): void {
            $profile = $row['profile'];
            echo $profile['enabled'] ? 'Habilitado' : 'Desabilitado';
            if ($profile['vault_missing']) : ?><small class="catalog-row-detail">Perfil KeePass indisponível</small><?php endif;
        });
    endif; ?>
    <footer class="form-footer catalog-footer">
        <?php if ($vaults === []) : ?>
            <a class="primary-button secondary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a>
        <?php else : ?>
            <button type="button" class="primary-button" data-portal-show-dialog="mcp-cloudflare-add" aria-haspopup="dialog">Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php if ($vaults !== []) { $editor(); } ?>
    <?php foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        $dialog('mcp-cloudflare-remove-' . $name, 'Remover perfil · ' . $name, static function () use ($name, $fields): void {
            $fields('remove', $name); ?>
            <input type="hidden" name="confirm" value="1">
            <p>A entrada do token continuará no cofre KeePass.</p>
        <?php }, true);
    }
}, classes: 'catalog-panel mcp-cloudflare-catalog');
