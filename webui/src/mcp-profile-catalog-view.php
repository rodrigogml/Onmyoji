<?php

declare(strict_types=1);

$catalogUrl = $sectionUrl($section);
$catalogLabel = $sections[$section]['label'];
$catalogIcon = $sections[$section]['icon'];
$profiles = $mcpProfileState['profiles'] ?? [];
$vaults = $mcpProfileState['vaults'] ?? [];
$isBis = in_array($section, MCP_BIS_SECTIONS, true);
$usesOAuth = in_array($section, MCP_OAUTH_SECTIONS, true);
$needsInstallation = $isBis && empty($mcpProfileState['installations']);
$catalogRevision = $mcpProfileState['revision'] ?? '';
$catalogFallback = $section . ($vaults === [] ? '-configure-vault' : '-add-button');
require __DIR__ . '/mcp-profile-controls.php';

$editor = static function (?array $profile = null) use ($dialog, $fields, $renderRoots, $escape, $section, $vaults, $mcpProfileState, $isBis, $usesOAuth): void {
    $name = $profile['name'] ?? null;
    $id = $section . ($name === null ? '-add' : '-editor-' . $name);
    $shownName = $name ?? $mcpProfileState['suggested_name'];
    if ($isBis) {
        require __DIR__ . '/mcp-bis-editor.php';
        return;
    }
    $entryId = $id . '-entry';
    $prefix = $mcpProfileState['entry_prefix'];
    $suffix = $mcpProfileState['entry_suffix'];
    $defaultEntry = $shownName === '' ? '' : $prefix . $shownName . $suffix;
    $entry = $profile['credential_entry_path'] ?? $defaultEntry;
    $custom = $entry !== $defaultEntry;
    $vault = $profile['credential_profile'] ?? '';
    $vaultMissing = $vault !== '' && !in_array($vault, $vaults, true);
    $credentialFields = $mcpProfileState['credential_fields'];
    $fieldLabels = ['password' => 'Senha', 'username' => 'Usuário', 'url' => 'URL', 'notes' => 'Notas'];
    $dialog($id, $name === null ? 'Adicionar perfil' : 'Editar perfil · ' . $name,
        $name === null ? 'Salvar como inativo' : 'Salvar alterações', 'Salvando perfil…',
        static function () use ($fields, $renderRoots, $escape, $section, $vaults, $name, $shownName, $profile, $id,
            $entryId, $prefix, $suffix, $entry, $custom, $vault, $vaultMissing, $credentialFields, $fieldLabels, $usesOAuth): void {
            $fields($name === null ? 'create' : 'edit'); ?>
            <?php if ($usesOAuth) : ?>
                <small class="form-field-hint"><?= ($profile['enabled'] ?? false)
                    ? 'Para trocar as credenciais ou a conta de um perfil ativo, desative-o primeiro.'
                    : 'Depois de salvar, use Autorizar, teste a conexão e ative o perfil.' ?></small>
            <?php endif; ?>
            <div class="mcp-profile-editor-grid">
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
            <?php if ($section === 'mcp-google') : ?>
                <div class="mcp-profile-editor-grid">
                    <label class="form-field"><span>Usuário do Gmail</span>
                        <input type="text" name="user_id" maxlength="254" value="<?= $escape($profile['user_id'] ?? 'me') ?>"
                               autocapitalize="none" spellcheck="false" required>
                        <small class="form-field-hint">Use <code>me</code> para a conta autorizada.</small>
                    </label>
                    <label class="form-field"><span>Identificador OAuth</span>
                        <input type="text" name="oauth_profile" maxlength="2048" value="<?= $escape($profile['oauth_profile'] ?? '') ?>"
                               autocapitalize="none" spellcheck="false" placeholder="Nome do perfil"<?= $name !== null ? ' required' : '' ?>>
                        <small class="form-field-hint">Identifica o token nas notas da entrada KeePass.</small>
                    </label>
                </div>
                <details class="mcp-profile-section">
                    <summary>Pastas autorizadas</summary>
                    <div class="mcp-profile-section-fields">
                        <?php
                        $renderRoots('readable_roots', 'Pastas de leitura', $profile['readable_roots'] ?? [],
                            'Informe uma pasta por linha. Deixe vazio para bloquear a leitura de arquivos locais.');
                        $renderRoots('writable_roots', 'Pastas de escrita', $profile['writable_roots'] ?? [],
                            'Informe uma pasta por linha. Deixe vazio para bloquear a gravação de arquivos locais.');
                        ?>
                    </div>
                </details>
            <?php elseif ($section === 'mcp-spotify') : ?>
                <label class="form-field"><span>Porta de retorno local</span>
                    <input type="number" name="callback_port" inputmode="numeric" min="1024" max="65535"
                           value="<?= $escape($profile['callback_port'] ?? 8888) ?>" required>
                    <small class="form-field-hint">Porta local preservada para instalações anteriores. A autorização na Web usa o host de Callbacks.</small>
                </label>
            <?php elseif ($section === 'mcp-forward-email') : ?>
                <label class="form-field"><span>Domínio padrão (opcional)</span>
                    <input type="text" name="domain" maxlength="253" value="<?= $escape($profile['domain'] ?? '') ?>"
                           autocapitalize="none" spellcheck="false" placeholder="Ex. exemplo.com">
                </label>
            <?php elseif ($section === 'mcp-notion') :
                $renderRoots('readable_roots', 'Pastas autorizadas para upload', $profile['readable_roots'] ?? [],
                    'Informe uma pasta por linha. Deixe vazio para desabilitar uploads locais.');
            elseif ($section === 'mcp-mysql') : ?>
                <div class="mcp-profile-editor-grid">
                    <label class="form-field"><span>Servidor MySQL</span>
                        <input type="text" name="host" maxlength="253" value="<?= $escape($profile['host'] ?? '127.0.0.1') ?>"
                               autocapitalize="none" spellcheck="false" required>
                    </label>
                    <label class="form-field"><span>Banco padrão (opcional)</span>
                        <input type="text" name="database" maxlength="2048" value="<?= $escape($profile['database'] ?? '') ?>"
                               autocapitalize="none" spellcheck="false">
                    </label>
                </div>
                <label class="form-field"><span>Socket local (opcional)</span>
                    <input type="text" name="socket" maxlength="2048" value="<?= $escape($profile['socket'] ?? '') ?>"
                           autocapitalize="none" spellcheck="false">
                    <small class="form-field-hint">Use localhost como servidor para conectar pelo socket.</small>
                </label>
                <?php $renderRoots('readable_roots', 'Pastas autorizadas para scripts SQL', $profile['readable_roots'] ?? [],
                    'Informe uma pasta por linha. Deixe vazio para desabilitar a leitura de scripts locais.'); ?>
                <label class="switch-field"><span>Permitir comandos livres do cliente MySQL</span>
                    <input type="checkbox" name="allow_client_commands" value="1"<?= ($profile['allow_client_commands'] ?? false) ? ' checked' : '' ?>>
                </label>
            <?php elseif ($section === 'mcp-aws') :
                $cliPath = $profile['cli_path'] ?? 'aws'; ?>
                <div class="mcp-profile-editor-grid">
                    <label class="form-field"><span>Região padrão (opcional)</span>
                        <input type="text" name="region" maxlength="2048" value="<?= $escape($profile['region'] ?? '') ?>"
                               autocapitalize="none" spellcheck="false" placeholder="Ex. sa-east-1">
                        <small class="form-field-hint">Sem região padrão, o teste usa us-east-1 e as chamadas MCP precisam informar a região.</small>
                    </label>
                    <label class="form-field"><span>ID da conta esperada (opcional)</span>
                        <input type="text" name="expected_account_id" inputmode="numeric" pattern="[0-9]{12}" maxlength="12"
                               value="<?= $escape($profile['expected_account_id'] ?? '') ?>">
                        <small class="form-field-hint">Use os 12 dígitos da conta. As alterações no IAM exigem esse ID.</small>
                    </label>
                </div>
                <label class="form-field"><span>Executável AWS CLI</span>
                    <select name="cli_path">
                        <option value="aws"<?= $cliPath === 'aws' ? ' selected' : '' ?>>aws (do PATH da instância)</option>
                        <?php if ($cliPath !== 'aws') : ?>
                            <option value="<?= $escape($cliPath) ?>" selected><?= $escape($cliPath) ?></option>
                        <?php endif; ?>
                    </select>
                    <small class="form-field-hint">O painel usa o AWS CLI do PATH da instância e preserva caminhos personalizados já instalados.</small>
                </label>
                <?php
                $renderRoots('readable_roots', 'Pastas autorizadas para leitura', $profile['readable_roots'] ?? [],
                    'Informe uma pasta por linha. Deixe vazio para desabilitar a leitura de arquivos locais.');
                $renderRoots('writable_roots', 'Pastas autorizadas para escrita', $profile['writable_roots'] ?? [],
                    'Informe uma pasta por linha. Deixe vazio para desabilitar a gravação de arquivos locais.');
                ?>
            <?php endif; ?>
            <label class="switch-field"><span>Personalizar entrada KeePass</span>
                <input type="checkbox" name="customize_credential_entry_path" value="1" data-keepass-entry-customize
                       aria-controls="<?= $escape($entryId) ?>"<?= $custom ? ' checked' : '' ?>>
            </label>
            <label class="form-field"><span>Entrada KeePass</span>
                <input id="<?= $escape($entryId) ?>" type="text" name="credential_entry_path" maxlength="1024"
                       value="<?= $escape($entry) ?>" data-keepass-entry-prefix="<?= $escape($prefix) ?>"
                       data-keepass-entry-suffix="<?= $escape($suffix) ?>" data-keepass-entry-require-profile
                       autocapitalize="none" spellcheck="false" required<?= $custom ? '' : ' disabled' ?>>
            </label>
            <?php if ($usesOAuth) : ?><div class="mcp-profile-editor-grid"><?php endif; ?>
            <?php foreach ($credentialFields as $credential) :
                $setting = $credential['setting'];
                $field = $profile[$setting] ?? $credential['default'];
                $caption = $setting === 'credential_field' ? 'Campo KeePass do token' : 'Campo KeePass · ' . $credential['label']; ?>
                <label class="form-field"><span><?= $escape($caption) ?></span>
                    <select name="<?= $escape($setting) ?>" data-mcp-profile-field="<?= $escape($credential['name']) ?>" required
                            data-mcp-profile-writable="<?= $escape(implode(' ', $credential['writable'])) ?>">
                        <?php if (!in_array($field, $credential['options'], true)) : ?>
                            <option value="" selected disabled>Substitua o campo <?= $escape($fieldLabels[$field] ?? $field) ?></option>
                        <?php endif; ?>
                        <?php foreach ($credential['options'] as $option) :
                            $hint = in_array($option, $credential['writable'], true) ? '' : ' (reutilizar valor existente)'; ?>
                            <option value="<?= $escape($option) ?>"<?= $field === $option ? ' selected' : '' ?>>
                                <?= $escape($fieldLabels[$option] . $hint) ?>
                            </option>
                        <?php endforeach; ?>
                    </select>
                </label>
            <?php endforeach; ?>
            <?php if ($section === 'mcp-spotify') : ?>
                <label class="form-field"><span>Campo KeePass · Refresh token</span>
                    <select name="refresh_token_field" data-mcp-profile-field>
                        <?php foreach ($fieldLabels as $value => $label) : ?>
                            <option value="<?= $value ?>"<?= ($profile['refresh_token_field'] ?? 'password') === $value ? ' selected' : '' ?>>
                                <?= $label ?>
                            </option>
                        <?php endforeach; ?>
                    </select>
                </label>
            <?php endif; ?>
            <?php if ($usesOAuth) : ?>
                </div>
                <small class="form-field-hint"><?= $section === 'mcp-spotify'
                    ? 'Use uma entrada exclusiva. A autorização substituirá o valor do campo escolhido para o refresh token.'
                    : 'Use uma entrada dedicada ao Google. O campo Notas fica reservado aos tokens OAuth.' ?></small>
            <?php endif; ?>
            <div class="mcp-profile-entry-check">
                <button type="button" class="primary-button secondary-button" data-mcp-profile-inspect
                        aria-controls="<?= $escape($id . '-entry-status') ?>">Verificar entrada</button>
                <small id="<?= $escape($id . '-entry-status') ?>" class="form-field-hint" role="status" data-mcp-profile-status></small>
            </div>
            <input type="hidden" name="credential_ticket" value="">
            <?php foreach ($credentialFields as $credential) :
                $field = $profile[$credential['setting']] ?? $credential['default'];
                $writable = in_array($field, $credential['writable'], true);
                $secretName = $credential['name']; ?>
                <label class="form-field" data-mcp-profile-secret="<?= $escape($secretName) ?>"<?= $writable ? '' : ' hidden' ?>>
                    <span><?= $escape($credential['label']) ?></span>
                    <input type="password" name="<?= $escape($secretName) ?>" data-portal-secret="<?= $escape($secretName) ?>"
                           maxlength="1024" autocomplete="new-password" spellcheck="false"<?= $writable ? '' : ' disabled' ?>>
                    <small class="form-field-hint">Deixe vazio para reutilizar o valor salvo nesta entrada.</small>
                </label>
            <?php endforeach; ?>
            <label class="switch-field" data-mcp-profile-replace hidden><span>Confirmar substituição dos valores salvos</span>
                <input type="checkbox" name="replace_credentials" value="1" disabled>
            </label>
        <?php });
};

$profileDetails = static function (array $profile) use ($section, $isBis): array {
    $details = [$profile['description']];
    if ($isBis) {
        $host = $profile['host'];
        if (str_contains($host, ':') && !str_starts_with($host, '[')) {
            $host = '[' . $host . ']';
        }
        $details[] = $host . ':' . $profile['port'] . ($section === 'mcp-bis10cmd' ? ' · ' . $profile['locale'] : '');
    }
    if ($section === 'mcp-bis10cmd') {
        $details[] = 'JNDI · ' . $profile['jndi_credential_profile'] . ($profile['jndi_vault_missing'] ? ' (indisponível)' : '')
            . ' · BIS10 · ' . $profile['bis_credential_profile'] . ($profile['bis_vault_missing'] ? ' (indisponível)' : '');
    } else {
        $details[] = ($profile['vault_missing'] ? 'Perfil KeePass indisponível · ' : 'KeePass · ') . $profile['credential_profile'];
    }
    return $details;
};

$renderContentPanel($section . '-profiles', $catalogIcon, 'Perfis ' . $catalogLabel, static function () use (
    $profiles, $vaults, $catalogUrl, $catalogLabel, $section, $mcpProfileError, $renderCatalogTable, $fields, $iconButton, $activationSwitch, $dialog,
    $editor, $escape, $sectionUrl, $profileDetails, $isBis, $needsInstallation
): void {
    if ($mcpProfileError !== null) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpProfileError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($catalogUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    endif;
    if ($needsInstallation) : ?>
        <div class="form-fields"><p>Antes de adicionar perfis, autorize o cliente Java em <strong>Instalações para a WebUI</strong>.
            Na pasta da instância, use <code>python -B onmyoji-daemon/setupMcp.py --action install-<?= $section === 'mcp-bis10cmd' ? 'bis10cmd' : 'bis2cmd' ?></code>.</p></div>
    <?php elseif ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil para vincular <?= $escape($catalogLabel) ?> ao MCP.</p></div>
    <?php else :
        $rows = array_map(static fn (array $profile): array => [
            'id' => $section . '-profile-' . $profile['name'], 'label' => $profile['name'], 'profile' => $profile,
            'details' => $profileDetails($profile),
        ], $profiles);
        $renderCatalogTable($section . '-profiles-title', 'Perfil', $rows, static function (array $row) use ($catalogUrl, $fields, $iconButton, $activationSwitch, $escape, $section): void {
            $name = $row['label'];
            $enabled = $row['profile']['enabled'];
            $iconButton('edit', 'Editar · ' . $name, $section . '-edit-' . $name, $section . '-editor-' . $name);
            if (in_array($section, MCP_OAUTH_SECTIONS, true)) {
                $iconButton('key', 'Autorizar · ' . $name, $section . '-authorize-' . $name, $section . '-oauth-' . $name);
            }
            if ($section === 'mcp-bis2cmd') {
                $iconButton('rename', 'Renomear · ' . $name, $section . '-rename-' . $name, $section . '-renaming-' . $name);
            } ?>
            <form method="post" action="<?= $escape($catalogUrl) ?>" data-portal-form data-portal-pending="Testando conexão…">
                <?php $fields('test', $name); $iconButton('test', 'Testar conexão · ' . $name, $section . '-test-' . $name); ?>
            </form>
            <?php $activationSwitch($name, $enabled); ?>
            <?php $iconButton('delete', 'Remover · ' . $name, $section . '-remove-' . $name, $section . '-delete-' . $name);
        }, mobileCards: true);
    endif; ?>
    <footer class="form-footer catalog-footer">
        <?php if ($vaults === []) : ?>
            <a id="<?= $escape($section . '-configure-vault') ?>" class="primary-button secondary-button"
               href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a>
        <?php else : ?>
            <button type="button" id="<?= $escape($section . '-add-button') ?>" class="primary-button"
                    <?= $needsInstallation ? 'disabled' : 'data-portal-show-dialog="' . $escape($section . '-add') . '" aria-haspopup="dialog"' ?>>Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php if ($vaults !== [] && !$needsInstallation) { $editor(); }
    foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        if ($section === 'mcp-bis2cmd') {
            $dialog($section . '-renaming-' . $name, 'Renomear perfil · ' . $name, 'Renomear perfil', 'Renomeando perfil…',
                static function () use ($fields, $name, $escape): void {
                    $fields('rename', $name); ?>
                    <input type="hidden" name="confirm" value="1">
                    <label class="form-field"><span>Novo nome do perfil</span>
                        <input type="text" name="new_name" value="<?= $escape($name) ?>" maxlength="64" pattern="[A-Za-z0-9_\-]+"
                               autocomplete="off" autocapitalize="none" spellcheck="false" required>
                        <small class="form-field-hint">O caminho da entrada KeePass será mantido.</small>
                    </label>
                <?php }, mode: 'rename');
        }
        $dialog($section . '-delete-' . $name, 'Remover perfil · ' . $name, 'Confirmar remoção', 'Removendo perfil…',
            static function () use ($fields, $name, $isBis, $section): void {
                $fields('remove', $name);
                if ($isBis) : ?>
                    <label class="form-field"><span>Digite REMOVER para confirmar</span>
                        <input type="text" name="confirm" pattern="REMOVER" autocomplete="off" spellcheck="false" required>
                        <small class="form-field-hint"><?= $section === 'mcp-bis10cmd'
                            ? 'As duas entradas KeePass serão preservadas.' : 'A entrada KeePass será preservada.' ?></small>
                    </label>
                <?php else : ?>
                    <input type="hidden" name="confirm" value="1">
                    <p>A entrada KeePass e os dados da conta serão preservados.</p>
                <?php endif;
            }, mode: 'remove');
    }
}, classes: 'catalog-panel mcp-profile-catalog');

if ($usesOAuth && $mcpProfileError === null) {
    require __DIR__ . '/mcp-profile-oauth.php';
}
