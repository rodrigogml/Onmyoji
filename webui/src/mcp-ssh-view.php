<?php

declare(strict_types=1);

$sshUrl = $sectionUrl('mcp-ssh');
$profiles = $mcpSshState['profiles'] ?? [];
$vaults = $mcpSshState['vaults'] ?? [];
$fieldLabels = ['password' => 'Senha', 'username' => 'Usuário', 'url' => 'URL', 'notes' => 'Notas'];
$fields = static function (string $action, string $name = '') use ($escape, $csrf, $mcpSshState): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="action" value="mcp-ssh:<?= $escape($action) ?>">
    <input type="hidden" name="revision" value="<?= $escape($mcpSshState['revision']) ?>">
    <?php if ($name !== '') : ?><input type="hidden" name="name" value="<?= $escape($name) ?>"><?php endif; ?>
<?php };
$button = static function (string $symbol, string $label, string $id, ?string $dialog = null) use ($escape, $icon): void { ?>
    <button id="<?= $escape($id) ?>" type="<?= $dialog === null ? 'submit' : 'button' ?>"
            class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?php if ($dialog !== null) : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"
            <?php else : ?>data-portal-busy-button<?php endif; ?>><?= $icon($symbol) ?></button>
<?php };
$dialog = static function (string $id, string $title, string $submit, string $pending, callable $body,
    ?string $trigger = null, bool $danger = false, bool $followup = false, ?array $endpoint = null) use ($escape, $sshUrl, $mcpSshDialog): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>"
            <?php if ($trigger !== null) : ?>data-portal-fallback-focus="<?= $escape($trigger) ?>"<?php endif; ?>
            <?php if ($followup) : ?>data-portal-open-on-refresh="<?= $escape($trigger ?? '') ?>" <?= $mcpSshDialog ? 'open' : '' ?><?php endif; ?>>
        <header class="panel-header"><h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2></header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($sshUrl) ?>" autocomplete="off"
                  data-portal-form data-portal-refresh-dialog data-portal-pending="<?= $escape($pending) ?>"
                  <?php if ($endpoint !== null) : ?>
                      data-mcp-ssh-editor data-mcp-ssh-host="<?= $escape($endpoint[0]) ?>" data-mcp-ssh-port="<?= $escape($endpoint[1]) ?>"
                  <?php endif; ?>
                  <?= !$danger && !$followup ? 'data-portal-guard-unsaved' : '' ?>>
                <div class="form-fields"><?php $body(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $danger ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$editor = static function (?array $profile = null) use ($dialog, $fields, $escape, $vaults, $fieldLabels, $mcpSshState): void {
    $name = $profile['name'] ?? '';
    $mode = ($profile['certificate_attachment'] ?? '') !== '' ? 'certificate' : ($profile['auth_mode'] ?? 'password');
    $selectedVault = $profile['credential_profile'] ?? '';
    $id = $name === '' ? 'mcp-ssh-create' : 'mcp-ssh-editor-' . $name;
    $prefix = $mcpSshState['entry_prefix'];
    $entry = $profile['credential_entry_path'] ?? '';
    $custom = $entry !== '' && $entry !== $prefix . $name;
    $dialog($id, $name === '' ? 'Adicionar perfil' : 'Editar perfil · ' . $name,
        $name === '' ? 'Salvar como inativo' : 'Salvar alterações', 'Salvando perfil…',
        static function () use ($id, $name, $mode, $profile, $selectedVault, $vaults, $fields, $escape, $fieldLabels, $prefix, $entry, $custom): void {
            $fields($name === '' ? 'create' : 'edit', $name);
            if ($name === '') : ?>
                <label class="form-field"><span>Nome do perfil</span>
                    <input name="name" type="text" maxlength="64" pattern="[A-Za-z0-9_\-]+" data-keepass-entry-profile
                           autocapitalize="none" spellcheck="false" placeholder="Ex. servidor-producao" required>
                </label>
            <?php endif; ?>
            <input type="hidden" name="host_ticket" value="">
            <label class="form-field"><span>Quando usar este perfil</span><input name="description" type="text" maxlength="240" value="<?= $escape($profile['description'] ?? '') ?>" required></label>
            <label class="form-field"><span>Host</span><input name="host" maxlength="253" value="<?= $escape($profile['host'] ?? '') ?>" required></label>
            <label class="form-field"><span>Porta</span><input name="port" type="number" min="1" max="65535" value="<?= $escape((string) ($profile['port'] ?? 22)) ?>" required></label>
            <label class="form-field"><span>Usuário SSH</span><input name="username" maxlength="128" value="<?= $escape($profile['username'] ?? '') ?>" required></label>
            <small class="form-field-hint" data-mcp-ssh-status role="status"></small>
            <div class="form-fields" data-mcp-ssh-preview hidden>
                <p>Compare a impressão digital com a informada pelo administrador do servidor.</p>
                <p><span data-mcp-ssh-algorithm></span> · <code style="overflow-wrap: anywhere" data-mcp-ssh-fingerprint></code></p>
                <label class="switch-field"><span>Confirmar chave do servidor</span><input type="checkbox" data-mcp-ssh-accept></label>
            </div>
            <label class="form-field"><span>Autenticação</span><select name="auth_mode">
                <option value="password" <?= $mode === 'password' ? 'selected' : '' ?>>Senha</option>
                <option value="key" <?= $mode === 'key' ? 'selected' : '' ?>>Chave privada</option>
                <option value="certificate" <?= $mode === 'certificate' ? 'selected' : '' ?>>Certificado OpenSSH</option>
            </select></label>
            <label class="form-field"><span>Perfil KeePass</span><select name="credential_profile" required>
                <option value=""<?= in_array($selectedVault, $vaults, true) ? '' : ' selected' ?> disabled>Selecione o perfil KeePass</option>
                <?php foreach ($vaults as $vault) : ?>
                    <option value="<?= $escape($vault) ?>" <?= $vault === $selectedVault ? 'selected' : '' ?>><?= $escape($vault) ?></option>
                <?php endforeach; ?>
            </select></label>
            <label class="switch-field"><span>Personalizar entrada KeePass</span>
                <input type="checkbox" name="customize_credential_entry_path" value="1" data-keepass-entry-customize
                       aria-controls="<?= $escape($id . '-entry') ?>"<?= $custom ? ' checked' : '' ?>>
            </label>
            <label class="form-field"><span>Caminho da entrada KeePass</span>
                <input id="<?= $escape($id . '-entry') ?>" type="text" name="credential_entry_path"
                       value="<?= $escape($entry) ?>" maxlength="1024" placeholder="Preencha o nome do perfil"
                       data-keepass-entry-prefix="<?= $escape($prefix) ?>" data-keepass-entry-require-profile
                       autocomplete="off" autocapitalize="none" spellcheck="false" required<?= $custom ? '' : ' disabled' ?>>
            </label>
            <fieldset class="form-fields" data-mcp-ssh-auth="password"<?= $mode === 'password' ? '' : ' hidden disabled' ?>>
                <label class="form-field"><span>Senha SSH</span>
                    <input type="password" name="password" maxlength="1024" autocomplete="new-password">
                    <small class="form-field-hint">Deixe em branco para usar a senha já armazenada na entrada KeePass.</small>
                </label>
            </fieldset>
            <fieldset class="form-fields" data-mcp-ssh-auth="key certificate"<?= $mode !== 'password' ? '' : ' hidden disabled' ?>>
                <label class="form-field"><span>Arquivo da chave privada</span>
                    <input type="file" data-portal-json-file="private_key_file" data-portal-retain-upload data-max-bytes="<?= MCP_SSH_UPLOAD_BYTES ?>">
                    <small class="form-field-hint">Arquivo OpenSSH ou PEM de até 32 KiB. Deixe vazio para usar o anexo da entrada KeePass.</small>
                </label>
                <label class="form-field"><span>Passphrase da chave</span>
                    <input type="password" name="passphrase" maxlength="1024" autocomplete="new-password">
                    <small class="form-field-hint">Preencha se a chave tiver passphrase e quiser gravá-la nesta entrada.</small>
                </label>
            </fieldset>
            <fieldset class="form-fields" data-mcp-ssh-auth="certificate"<?= $mode === 'certificate' ? '' : ' hidden disabled' ?>>
                <label class="form-field"><span>Arquivo do certificado OpenSSH</span>
                    <input type="file" accept=".pub" data-portal-json-file="certificate_file" data-portal-retain-upload data-max-bytes="<?= MCP_SSH_UPLOAD_BYTES ?>">
                    <small class="form-field-hint">Certificado de usuário assinado, de até 32 KiB. Deixe vazio para usar o anexo da entrada KeePass.</small>
                </label>
            </fieldset>
            <label class="switch-field"><span>Substituir dados existentes no KeePass</span>
                <input type="checkbox" name="replace_credentials" value="1">
            </label>
            <details>
                <summary>Opções avançadas</summary>
                <div class="form-fields">
                    <fieldset class="form-fields" data-mcp-ssh-auth="password"<?= $mode === 'password' ? '' : ' hidden disabled' ?>>
                        <label class="form-field"><span>Campo da senha no KeePass</span><select name="password_field">
                            <?php foreach ($fieldLabels as $field => $label) : ?>
                                <option value="<?= $escape($field) ?>"<?= $field === ($profile['password_field'] ?? 'password') ? ' selected' : '' ?>><?= $escape($label) ?></option>
                            <?php endforeach; ?>
                        </select></label>
                    </fieldset>
                    <fieldset class="form-fields" data-mcp-ssh-auth="key certificate"<?= $mode !== 'password' ? '' : ' hidden disabled' ?>>
                        <label class="form-field"><span>Nome do anexo da chave privada</span>
                            <input name="key_attachment" maxlength="255" value="<?= $escape(($profile['key_attachment'] ?? '') ?: 'id_ssh') ?>">
                        </label>
                        <label class="form-field"><span>Campo da passphrase no KeePass</span><select name="passphrase_field">
                            <option value="">Automático ao informar a passphrase</option>
                            <?php foreach ($fieldLabels as $field => $label) : ?>
                                <option value="<?= $escape($field) ?>"<?= $field === ($profile['passphrase_field'] ?? '') ? ' selected' : '' ?>><?= $escape($label) ?></option>
                            <?php endforeach; ?>
                        </select></label>
                    </fieldset>
                    <fieldset class="form-fields" data-mcp-ssh-auth="certificate"<?= $mode === 'certificate' ? '' : ' hidden disabled' ?>>
                        <label class="form-field"><span>Nome do anexo do certificado</span>
                            <input name="certificate_attachment" maxlength="255" value="<?= $escape(($profile['certificate_attachment'] ?? '') ?: 'id_ssh-cert.pub') ?>">
                        </label>
                    </fieldset>
                    <label class="form-field"><span>Raízes locais de upload</span><textarea name="readable_roots" rows="3" maxlength="4096"><?= $escape(implode("\n", $profile['readable_roots'] ?? [])) ?></textarea></label>
                    <label class="form-field"><span>Raízes locais de download</span><textarea name="writable_roots" rows="3" maxlength="4096"><?= $escape(implode("\n", $profile['writable_roots'] ?? [])) ?></textarea></label>
                    <small class="form-field-hint">Informe um diretório da instância por linha. Uma lista vazia bloqueia transferências nessa direção.</small>
                </div>
            </details>
        <?php }, $name === '' ? 'mcp-ssh-add' : 'mcp-ssh-edit-' . $name,
        endpoint: [$profile['host'] ?? '', (string) ($profile['port'] ?? '')]);
};

$renderContentPanel('mcp-ssh-profiles', 'terminal', 'Perfis SSH', static function () use ($mcpSshError, $profiles, $vaults, $sshUrl,
    $renderCatalogTable, $escape, $sectionUrl, $editor, $dialog, $fields, $button, $mcpSshHostPreview): void {
    if ($mcpSshError !== null) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpSshError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($sshUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    endif;
    if ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil SSH para configurar uma conexão.</p></div>
    <?php else :
        $rows = array_map(static function (array $profile): array {
            $host = str_contains($profile['host'], ':') ? '[' . $profile['host'] . ']' : $profile['host'];
            $mode = $profile['auth_mode'] === 'password' ? 'Senha'
                : ($profile['certificate_attachment'] === '' ? 'Chave privada' : 'Certificado OpenSSH');
            return ['id' => 'mcp-ssh-profile-' . $profile['name'], 'label' => $profile['name'], 'profile' => $profile,
                'details' => [$profile['description'], $host . ':' . $profile['port'], $mode]];
        }, $profiles);
        $renderCatalogTable('mcp-ssh-profiles-title', 'Perfil', $rows, static function (array $row) use ($sshUrl, $fields, $button, $escape): void {
            $profile = $row['profile'];
            $name = $profile['name'];
            $button('edit', 'Editar · ' . $name, 'mcp-ssh-edit-' . $name, 'mcp-ssh-editor-' . $name);
            $actions = ['verify_host' => ['vault', 'Verificar chave do servidor', 'verify'], 'test' => ['test', 'Testar conexão', 'test']];
            foreach ($actions as $action => [$symbol, $label, $id]) : ?>
                <form method="post" action="<?= $escape($sshUrl) ?>" data-portal-form>
                    <?php $fields($action, $name); $button($symbol, $label . ' · ' . $name, 'mcp-ssh-' . $id . '-' . $name); ?>
                </form>
            <?php endforeach; ?>
            <form method="post" action="<?= $escape($sshUrl) ?>" data-portal-form data-portal-pending="Verificando perfil…">
                <?php $fields($profile['enabled'] ? 'disable' : 'enable', $name); ?>
                <button class="primary-button secondary-button catalog-icon-button activation-switch" type="submit" role="switch"
                        aria-checked="<?= $profile['enabled'] ? 'true' : 'false' ?>" aria-label="<?= $escape('Ativação do perfil ' . $name) ?>"
                        title="<?= $profile['enabled'] ? 'Inativar perfil' : 'Ativar perfil' ?>" data-portal-busy-button>
                    <span class="activation-switch-icon" aria-hidden="true"></span><span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php $button('delete', 'Remover · ' . $name, 'mcp-ssh-remove-' . $name, 'mcp-ssh-delete-' . $name);
        }, renderStatus: static function (array $row): void {
            echo $row['profile']['enabled'] ? 'Ativo' : 'Inativo';
            if ($row['profile']['vault_missing']) : ?><small class="catalog-row-detail">Perfil KeePass indisponível</small><?php endif;
        });
    endif; ?>
    <footer class="form-footer catalog-footer">
        <?php if ($vaults === []) : ?>
            <a class="primary-button secondary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a>
        <?php else : ?>
            <button type="button" id="mcp-ssh-add" class="primary-button" data-portal-show-dialog="mcp-ssh-create" aria-haspopup="dialog">Adicionar perfil</button>
        <?php endif; ?>
    </footer>
    <?php if ($vaults !== []) { $editor(); }
    foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        $dialog('mcp-ssh-delete-' . $name, 'Remover perfil SSH · ' . $name, 'Confirmar remoção', 'Removendo perfil…',
            static function () use ($fields, $name): void {
                $fields('remove', $name); ?>
                <input type="hidden" name="confirm" value="1">
                <p>A entrada KeePass e as chaves de servidor registradas serão preservadas.</p>
            <?php }, 'mcp-ssh-remove-' . $name, danger: true);
    }
    if ($mcpSshHostPreview !== null) {
        $preview = $mcpSshHostPreview;
        $dialog('mcp-ssh-confirm-host', 'Confirmar chave do servidor', 'Confiar nesta chave', 'Confirmando chave SSH…',
            static function () use ($preview, $fields, $escape): void {
                $fields('confirm_host'); ?>
                <input type="hidden" name="ticket" value="<?= $escape($preview['ticket']) ?>">
                <p>Compare a impressão digital com a informada pelo administrador do servidor.</p>
                <dl>
                    <dt>Host</dt><dd><?= $escape($preview['host']) ?></dd>
                    <dt>Porta</dt><dd><?= $escape((string) $preview['port']) ?></dd>
                    <dt>Algoritmo</dt><dd><?= $escape($preview['algorithm']) ?></dd>
                    <dt>Impressão digital</dt><dd><code style="overflow-wrap: anywhere"><?= $escape($preview['fingerprint']) ?></code></dd>
                </dl>
            <?php }, $preview['trigger'], followup: true);
    }
}, classes: 'catalog-panel');
