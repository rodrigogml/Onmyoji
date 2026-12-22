<?php

declare(strict_types=1);

$bis10 = $section === 'mcp-bis10cmd';
$installations = [];
foreach ($mcpProfileState['installations'] as $item) {
    $installations[$item['id']] = $item['jar_path'] . ' · ' . $item['working_dir'] . ($item['available'] ? '' : ' (indisponível)');
}
$selected = $profile['installation_id'] ?? array_key_first($installations);
$renderCredential = static function (string $kind, string $label, string $suffix) use (
    $id, $profile, $vaults, $shownName, $escape, $mcpProfileState
): void {
    $key = $kind === 'wildfly' ? '' : $kind . '_';
    $entryId = $id . '-' . $kind . '-entry';
    $vault = $profile[$key . 'credential_profile'] ?? '';
    $missing = $vault !== '' && !in_array($vault, $vaults, true);
    $prefix = $mcpProfileState['entry_prefix'];
    $default = $shownName === '' ? '' : $prefix . $shownName . $suffix;
    $entry = $profile[$key . 'credential_entry_path'] ?? $default;
    $custom = $entry !== $default;
    $fieldLabels = ['username' => 'Usuário', 'password' => 'Senha', 'url' => 'URL', 'notes' => 'Notas'];
    ?>
    <details class="mcp-profile-section" data-mcp-profile-reference<?= $vault === '' || $missing ? ' open' : '' ?>>
        <summary>KeePass · <?= $escape($label) ?>
            <small class="form-field-hint"><?= $escape(($vault !== '' ? $vault . ' · ' : '') . $entry) ?></small>
        </summary>
        <div class="mcp-profile-section-fields">
            <label class="form-field"><span>Perfil KeePass</span>
                <select name="<?= $key ?>credential_profile" required>
                    <option value="" disabled<?= $vault === '' ? ' selected' : '' ?>>Selecione o perfil KeePass</option>
                    <?php if ($missing) : ?><option value="<?= $escape($vault) ?>" selected><?= $escape($vault) ?> (indisponível)</option><?php endif; ?>
                    <?php foreach ($vaults as $item) : ?>
                        <option value="<?= $escape($item) ?>"<?= $vault === $item ? ' selected' : '' ?>><?= $escape($item) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="switch-field"><span>Personalizar entrada KeePass</span>
                <input type="checkbox" name="<?= $key ?>customize_credential_entry_path" value="1" data-keepass-entry-customize
                       aria-controls="<?= $escape($entryId) ?>"<?= $custom ? ' checked' : '' ?>>
            </label>
            <label class="form-field"><span>Entrada KeePass</span>
                <input type="text" id="<?= $escape($entryId) ?>" name="<?= $key ?>credential_entry_path" value="<?= $escape($entry) ?>"
                       data-keepass-entry-prefix="<?= $escape($prefix) ?>" data-keepass-entry-suffix="<?= $escape($suffix) ?>"
                       data-keepass-entry-require-profile autocapitalize="none" spellcheck="false" maxlength="1024" required<?= $custom ? '' : ' disabled' ?>>
            </label>
            <div class="mcp-profile-editor-grid">
                <?php foreach (['username' => 'Campo de usuário', 'password' => 'Campo de senha'] as $field => $caption) :
                    $setting = $key . $field . '_field'; ?>
                    <label class="form-field"><span><?= $caption ?></span>
                        <select name="<?= $setting ?>" data-mcp-profile-field>
                            <?php foreach ($fieldLabels as $value => $title) : ?>
                                <option value="<?= $value ?>"<?= ($profile[$setting] ?? $field) === $value ? ' selected' : '' ?>><?= $title ?></option>
                            <?php endforeach; ?>
                        </select>
                    </label>
                <?php endforeach; ?>
            </div>
            <div class="mcp-profile-entry-check">
                <button type="button" class="primary-button secondary-button" data-mcp-profile-inspect="<?= $kind ?>"
                        aria-controls="<?= $escape($entryId . '-status') ?>">Verificar entrada</button>
                <small class="form-field-hint" id="<?= $escape($entryId . '-status') ?>" data-mcp-profile-status role="status"></small>
            </div>
        </div>
    </details>
<?php };

$dialog($id, $name === null ? 'Adicionar perfil' : 'Editar perfil · ' . $name,
    $name === null ? 'Salvar como inativo' : 'Salvar alterações', 'Salvando perfil…',
    static function () use ($fields, $renderCredential, $renderRoots, $escape, $name, $shownName, $profile, $bis10, $installations, $selected): void {
        $fields($name === null ? 'create' : 'edit'); ?>
        <div class="mcp-profile-editor-grid">
            <label class="form-field"><span>Nome do perfil</span>
                <input type="text" name="name" value="<?= $escape($shownName) ?>" autocomplete="off" autocapitalize="none"
                       spellcheck="false" <?= $name === null ? 'maxlength="64" pattern="[A-Za-z0-9_\-]+" data-keepass-entry-profile required' : 'readonly' ?>>
            </label>
            <label class="form-field"><span>Quando usar este perfil</span>
                <input type="text" name="description" maxlength="240" value="<?= $escape($profile['description'] ?? '') ?>" required>
            </label>
            <label class="form-field"><span>Host WildFly</span>
                <input type="text" name="host" value="<?= $escape($profile['host'] ?? '127.0.0.1') ?>"
                       maxlength="253" autocapitalize="none" spellcheck="false" required>
            </label>
            <label class="form-field"><span>Porta</span>
                <input type="number" name="port" value="<?= $escape($profile['port'] ?? 8080) ?>" inputmode="numeric" min="1" max="65535" required>
            </label>
        </div>
        <?php if ($bis10) : ?>
            <label class="form-field"><span>Idioma e região</span>
                <input type="text" name="locale" value="<?= $escape($profile['locale'] ?? 'pt-BR') ?>" maxlength="64" autocapitalize="none" spellcheck="false" required>
            </label>
        <?php endif; ?>
        <details class="mcp-profile-section"<?= $name === null && count($installations) > 1 ? ' open' : '' ?>>
            <summary>Cliente Java<small class="form-field-hint"><?= $escape($installations[$selected]) ?></small></summary>
            <div class="mcp-profile-section-fields">
                <label class="form-field"><span>JAR e diretório de trabalho</span>
                    <select name="installation_id" required>
                        <?php foreach ($installations as $installationId => $label) : ?>
                            <option value="<?= $escape($installationId) ?>"<?= $installationId === $selected ? ' selected' : '' ?>><?= $escape($label) ?></option>
                        <?php endforeach; ?>
                    </select>
                    <small class="form-field-hint">Para instalar outro cliente, use <code>python -B onmyoji-daemon/setupMcp.py --action install-<?= $bis10 ? 'bis10cmd' : 'bis2cmd' ?></code> na instância.</small>
                    <?php if ($bis10) : ?><small class="form-field-hint">O diretório deve conter a pasta libs.</small><?php endif; ?>
                </label>
            </div>
        </details>
        <small class="form-field-hint"><?php if ($profile['enabled'] ?? false) : ?>
            As alterações de conexão e de credenciais serão testadas antes de salvar o perfil ativo.
        <?php else : ?>
            Você pode salvar o perfil inativo antes de criar <?= $bis10 ? 'as entradas' : 'a entrada' ?> no KeePass.
            Para testar ou ativar, preencha as credenciais no cofre e confira a instalação do cliente Java.
        <?php endif; ?></small>
        <?php if ($bis10) :
            $renderCredential('jndi', 'JNDI / WildFly', ':JNDI');
            $renderCredential('bis', 'BIS10', ':BIS10');
        else :
            $renderCredential('wildfly', 'WildFly', ':Credentials'); ?>
            <details class="mcp-profile-section">
                <summary>Pastas autorizadas</summary>
                <div class="mcp-profile-section-fields">
                    <?php
                    $renderRoots('readable_roots', 'Importação · leitura', $profile['readable_roots'] ?? [],
                        'Informe uma pasta por linha. Deixe vazio para bloquear a importação de arquivos locais.');
                    $renderRoots('writable_roots', 'Exportação · escrita', $profile['writable_roots'] ?? [],
                        'Informe uma pasta por linha. Deixe vazio para bloquear a exportação de arquivos locais.');
                    ?>
                </div>
            </details>
        <?php endif;
    });
