<?php

declare(strict_types=1);

$accounts = $management['accounts'] ?? [];
$accountsByAlias = array_column($accounts, null, 'alias');
$zones = $management['zones'] ?? [];
$hostnames = $management['hostnames'] ?? [];
$routesByHostname = array_column($management['routes'] ?? [], null, 'hostname');
$zonesByAlias = array_column($zones, null, 'alias');
$gatewayHostname = $management['gateway']['hostname'] ?? $cloudflareState['settings']['hostname'] ?? '';
$accountsUrl = $cloudflareUrl('contas');
$accessChecks = $cloudflareResults['diagnose_access']['result']['checks'] ?? [];
$canIncludeAccount = $catalogRevision !== '' && $vaultProfiles !== [];
$canIncludeZone = $catalogRevision !== '' && $accounts !== [];
$legacyEntry = $cloudflareState['default_entry_path'] ?? '';
$identity = str_contains($legacyEntry, '/Serviço/') ? explode('/Serviço/', $legacyEntry, 2)[0] : ($instance['name'] ?? 'Shikigami');
$accountEntryTemplate = $cloudflareState['account_entry_path_template'] ?? $identity . '/Serviço/Cloudflare:Conta:{alias}';
$zoneEntryTemplate = $cloudflareState['zone_entry_path_template'] ?? $identity . '/Serviço/Cloudflare:Zona:{domain}';
$renderVaultProfile = static function (array $record, bool $wide = false) use ($vaultProfiles, $escape): void {
    $selected = $record['credential_profile'] ?? (count($vaultProfiles) === 1 ? $vaultProfiles[0] : '');
    ?>
    <label class="cloudflare-field<?= $wide ? ' cloudflare-field-wide' : '' ?>">
        <span>Perfil KeePass</span>
        <select name="credential_profile" required>
            <option value="" disabled<?= in_array($selected, $vaultProfiles, true) ? '' : ' selected' ?>>Selecione um perfil</option>
            <?php foreach ($vaultProfiles as $profile) : ?>
                <option value="<?= $escape($profile) ?>"<?= $selected === $profile ? ' selected' : '' ?>><?= $escape($profile) ?></option>
            <?php endforeach; ?>
        </select>
    </label>
<?php };

$renderZoneDialog = static function (array $record = []) use (
    $accountsUrl, $catalogRevision, $accounts, $accountsByAlias, $canIncludeZone, $zoneEntryTemplate,
    $renderVaultProfile, $csrf, $icon, $escape
): void {
    $alias = $record['alias'] ?? '';
    $editing = $alias !== '';
    $encodedAlias = rawurlencode($alias);
    $formKey = $editing ? 'edit-' . $encodedAlias : 'new';
    $formId = 'cloudflare-zone-' . $formKey;
    $dialogId = $editing ? 'cloudflare-edit-zone-dialog-' . $encodedAlias : 'cloudflare-include-zone-dialog';
    $credentialFieldsId = 'cloudflare-zone-credential-fields-' . $formKey;
    $entryId = 'cloudflare-zone-entry-path-' . $formKey;
    $domain = $record['domain'] ?? '';
    $defaultEntryPath = str_replace('{domain}', $domain === '' ? '{domain}' : rtrim(strtolower($domain), '.'), $zoneEntryTemplate);
    $accountReference = $accountsByAlias[$record['account'] ?? ''] ?? [];
    $savedEntryPath = $record['credential_entry_path'] ?? '';
    $matchesAccountReference = $savedEntryPath === ($accountReference['credential_entry_path'] ?? '')
        && ($record['credential_profile'] ?? '') === ($accountReference['credential_profile'] ?? '');
    $legacyReference = !isset($record['credential_source']) && $savedEntryPath !== '';
    $legacyOwnCredential = $legacyReference && !$matchesAccountReference && empty($record['legacy_standard_credential']);
    $ownCredential = ($record['credential_source'] ?? ($legacyOwnCredential ? 'zone' : 'account')) === 'zone';
    $zoneReference = $ownCredential || $legacyReference ? $record : [];
    $entryPath = $zoneReference['credential_entry_path'] ?? $defaultEntryPath;
    $customPath = $entryPath !== $defaultEntryPath;
    ?>
    <dialog class="cloudflare-dialog" id="<?= $escape($dialogId) ?>" data-portal-dialog data-cloudflare-zone-dialog
            aria-labelledby="<?= $escape($dialogId) ?>-title">
        <header class="panel-header">
            <?= $icon($editing ? 'edit' : 'globe') ?>
            <h2 id="<?= $escape($dialogId) ?>-title"><?= $editing ? 'Editar zona' : 'Incluir zona' ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields cloudflare-fields" id="<?= $escape($formId) ?>" method="post" action="<?= $escape($accountsUrl) ?>"
                  data-portal-form data-cloudflare-zone-form data-cloudflare-entry-path-template="<?= $escape($zoneEntryTemplate) ?>">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($catalogRevision) ?>">
                <input type="hidden" name="confirm" value="1">
                <input type="hidden" name="credential_source" value="<?= $ownCredential ? 'zone' : 'account' ?>">
                <?php if ($editing) : ?>
                    <input type="hidden" name="alias" value="<?= $escape($alias) ?>">
                <?php endif; ?>
                <label class="cloudflare-field cloudflare-field-wide">
                    <span>Domínio</span>
                    <input name="domain" value="<?= $escape($domain) ?>" placeholder="exemplo.com.br"
                           required maxlength="253" autocomplete="off" spellcheck="false" autofocus>
                </label>
                <label class="cloudflare-field">
                    <span>Conta</span>
                    <select name="account" required>
                        <option value="" disabled<?= empty($record['account']) ? ' selected' : '' ?>>Selecione uma conta</option>
                        <?php foreach ($accounts as $account) : ?>
                            <option value="<?= $escape($account['alias']) ?>"<?= ($record['account'] ?? '') === $account['alias'] ? ' selected' : '' ?>><?= $escape($account['alias']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-field">
                    <span>Zone ID</span>
                    <input name="zone_id" value="<?= $escape($record['zone_id'] ?? '') ?>" required maxlength="32"
                           pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
                </label>
                <label class="cloudflare-confirmation cloudflare-field-wide">
                    <input type="checkbox" data-cloudflare-zone-specific-token
                           aria-controls="<?= $escape($credentialFieldsId) ?>"<?= $ownCredential ? ' checked' : '' ?>>
                    <span>Usar token próprio da zona</span>
                </label>
                <p class="cloudflare-help">O Zone ID fica no cadastro da zona. Por padrão, o teste usa o API Token da conta selecionada no KeePass.</p>
                <fieldset id="<?= $escape($credentialFieldsId) ?>" class="cloudflare-field-wide cloudflare-zone-credential-fields"
                          aria-label="Entrada KeePass da zona" data-cloudflare-zone-credential-fields<?= $ownCredential ? '' : ' hidden disabled' ?>>
                    <input type="hidden" name="credential_path_mode" value="<?= $customPath ? 'custom' : 'standard' ?>">
                    <?php $renderVaultProfile($zoneReference, true); ?>
                    <label class="cloudflare-confirmation cloudflare-field-wide">
                        <input type="checkbox" name="customize_credential_entry_path" data-cloudflare-customize-entry-path
                               aria-controls="<?= $escape($entryId) ?>"<?= $customPath ? ' checked' : '' ?>>
                        <span>Personalizar entrada</span>
                    </label>
                    <label class="cloudflare-field cloudflare-field-wide">
                        <span>Entrada KeePass</span>
                        <input id="<?= $escape($entryId) ?>" name="credential_entry_path" value="<?= $escape($entryPath) ?>"
                               aria-describedby="<?= $escape($entryId) ?>-help"
                               required<?= $customPath ? '' : ' disabled' ?> maxlength="512" autocomplete="off" spellcheck="false">
                    </label>
                    <p class="cloudflare-help" id="<?= $escape($entryId) ?>-help">Salve o API Token no campo Senha dessa entrada. O teste exige acesso de leitura à zona e ao DNS.</p>
                </fieldset>
                <?php if (!empty($record['gateway_only'])) : ?>
                    <p class="cloudflare-help">Cadastro importado para a publicação integrada. Selecione a credencial autorizada e salve para liberar o uso em rotas externas.</p>
                <?php endif; ?>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
            <button class="primary-button cloudflare-secondary-button" type="submit" form="<?= $escape($formId) ?>"
                    name="action" value="cloudflare:test_zone_credentials" data-portal-pending="Testando acesso à zona…"<?= $canIncludeZone ? '' : ' disabled' ?>>Testar acesso</button>
            <button class="primary-button" type="submit" form="<?= $escape($formId) ?>"
                    name="action" value="cloudflare:save_zone" data-portal-pending="Salvando zona Cloudflare…"<?= $canIncludeZone ? '' : ' disabled' ?>>Salvar zona</button>
        </footer>
    </dialog>
<?php }; ?>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-accounts-title">
    <header class="panel-header">
        <?= $icon('vault') ?>
        <h2 id="cloudflare-accounts-title">Contas</h2>
    </header>
    <div class="cloudflare-block">
        <p class="cloudflare-help">
            <a href="https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/"
               target="_blank" rel="noopener noreferrer"
               aria-label="Localizar Account ID e Zone ID no painel da Cloudflare (abre em nova aba)">
                Localizar Account ID e Zone ID no painel da Cloudflare
                <svg data-external-link-icon width="14" height="14" viewBox="0 0 24 24" fill="none"
                     stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"
                     aria-hidden="true" focusable="false">
                    <path d="M13 5h6v6m0-6-9 9m0-9H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-4"/>
                </svg>
            </a>
        </p>
    </div>
    <?php if ($accounts !== []) : ?>
        <?php // Uma aba aberta pode receber este fragmento por AJAX com a folha anterior ainda carregada. ?>
        <table class="cloudflare-catalog-table cloudflare-account-table" aria-labelledby="cloudflare-accounts-title">
            <thead>
                <tr><th scope="col">Alias</th><th scope="col">Ações</th></tr>
            </thead>
            <tbody>
                <?php foreach ($accounts as $account) : ?>
                    <?php $accountKey = $escape(rawurlencode($account['alias'])); ?>
                    <tr id="cloudflare-account-record-<?= $accountKey ?>">
                        <th scope="row"><?= $escape($account['alias']) ?></th>
                        <td>
                            <div class="cloudflare-catalog-row-actions cloudflare-account-row-actions">
                                <button class="primary-button cloudflare-secondary-button cloudflare-catalog-icon-button cloudflare-account-icon-button" type="button"
                                        id="cloudflare-edit-account-<?= $accountKey ?>" aria-haspopup="dialog"
                                        aria-controls="cloudflare-edit-account-dialog-<?= $accountKey ?>"
                                        data-cloudflare-open-dialog="cloudflare-edit-account-dialog-<?= $accountKey ?>"
                                        title="Editar conta" aria-label="Editar conta <?= $escape($account['alias']) ?>"><?= $icon('edit') ?></button>
                                <form method="post" action="<?= $escape($accountsUrl) ?>" data-portal-form>
                                    <?php $cloudflareForm('test_saved_account', $catalogRevision); ?>
                                    <input type="hidden" name="alias" value="<?= $escape($account['alias']) ?>">
                                    <button class="primary-button cloudflare-secondary-button cloudflare-catalog-icon-button cloudflare-account-icon-button" type="submit"
                                            id="cloudflare-test-account-<?= $accountKey ?>" data-portal-busy-button
                                            title="Testar acesso" aria-label="Testar acesso da conta <?= $escape($account['alias']) ?>"<?= $catalogRevision === '' ? ' disabled' : '' ?>>
                                        <span><?= $icon('check') ?></span>
                                        <span data-portal-busy-label aria-hidden="true"></span>
                                    </button>
                                </form>
                                <button class="primary-button cloudflare-catalog-icon-button cloudflare-account-icon-button cloudflare-danger-button" type="button"
                                        id="cloudflare-delete-account-<?= $accountKey ?>" aria-haspopup="dialog"
                                        aria-controls="cloudflare-delete-account-dialog-<?= $accountKey ?>"
                                        data-cloudflare-open-dialog="cloudflare-delete-account-dialog-<?= $accountKey ?>"
                                        title="Excluir conta" aria-label="Excluir conta <?= $escape($account['alias']) ?>"<?= $catalogRevision === '' ? ' disabled' : '' ?>><?= $icon('delete') ?></button>
                            </div>
                        </td>
                    </tr>
                <?php endforeach; ?>
            </tbody>
        </table>
    <?php endif; ?>
    <footer class="form-footer cloudflare-catalog-add">
        <button class="primary-button" id="cloudflare-include-account" type="button" aria-haspopup="dialog"
                aria-controls="cloudflare-include-account-dialog"
                data-cloudflare-open-dialog="cloudflare-include-account-dialog"<?= $canIncludeAccount ? '' : ' disabled' ?>>Incluir conta</button>
    </footer>
</section>

<?php foreach ($accounts as $account) : ?>
    <?php $accountKey = $escape(rawurlencode($account['alias'])); ?>
    <dialog class="cloudflare-dialog" id="cloudflare-edit-account-dialog-<?= $accountKey ?>" data-portal-dialog data-cloudflare-account-dialog
            aria-labelledby="cloudflare-edit-account-title-<?= $accountKey ?>">
        <header class="panel-header">
            <?= $icon('edit') ?>
            <h2 id="cloudflare-edit-account-title-<?= $accountKey ?>">Editar conta</h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields cloudflare-fields" id="cloudflare-edit-account-form-<?= $accountKey ?>" method="post"
                  action="<?= $escape($accountsUrl) ?>" data-portal-form data-cloudflare-account-dialog-action>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($catalogRevision) ?>">
                <input type="hidden" name="confirm" value="1">
                <input type="hidden" name="alias" value="<?= $escape($account['alias']) ?>">
                <label class="cloudflare-field">
                    <span>Alias</span>
                    <input value="<?= $escape($account['alias']) ?>" disabled>
                </label>
                <label class="cloudflare-field">
                    <span>Account ID</span>
                    <input value="••••••••" disabled>
                </label>
                <?php $renderVaultProfile($account); ?>
                <label class="cloudflare-field">
                    <span>Entrada KeePass</span>
                    <input name="credential_entry_path" value="<?= $escape($account['credential_entry_path'] ?? '') ?>"
                           required maxlength="512" autocomplete="off" spellcheck="false">
                </label>
                <p class="cloudflare-help">Use a entrada do API Token com permissão de Cloudflare Tunnel para esta conta.</p>
                <?php if (!empty($account['gateway_only'])) : ?>
                    <p class="cloudflare-help">Cadastro importado para a publicação integrada. Selecione a credencial autorizada e salve para liberar o uso em rotas externas.</p>
                <?php endif; ?>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
            <button class="primary-button cloudflare-secondary-button" type="submit" form="cloudflare-edit-account-form-<?= $accountKey ?>"
                    name="action" value="cloudflare:test_saved_account" data-portal-pending="Testando acesso à conta…"<?= $canIncludeAccount ? '' : ' disabled' ?>>Testar</button>
            <button class="primary-button" type="submit" form="cloudflare-edit-account-form-<?= $accountKey ?>"
                    name="action" value="cloudflare:save_account" data-portal-pending="Salvando conta Cloudflare…"<?= $canIncludeAccount ? '' : ' disabled' ?>>Salvar</button>
        </footer>
    </dialog>

    <dialog class="cloudflare-dialog" id="cloudflare-delete-account-dialog-<?= $accountKey ?>" data-portal-dialog data-cloudflare-account-dialog
            aria-labelledby="cloudflare-delete-account-title-<?= $accountKey ?>">
        <header class="panel-header">
            <?= $icon('delete') ?>
            <h2 id="cloudflare-delete-account-title-<?= $accountKey ?>">Excluir conta</h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields" id="cloudflare-delete-account-form-<?= $accountKey ?>" method="post" action="<?= $escape($accountsUrl) ?>"
                  data-portal-form data-cloudflare-account-dialog-action>
                <?php $cloudflareForm('delete_account', $catalogRevision); ?>
                <input type="hidden" name="alias" value="<?= $escape($account['alias']) ?>">
                <input type="hidden" name="confirm" value="1">
                <p class="cloudflare-help">Excluir a conta <strong><?= $escape($account['alias']) ?></strong> do catálogo do Onmyōji?</p>
                <label class="cloudflare-confirmation">
                    <input id="cloudflare-delete-account-keepass-<?= $accountKey ?>" type="checkbox" name="delete_keepass" value="1">
                    <span>Remover também a entrada do KeePass</span>
                </label>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
            <button class="primary-button cloudflare-danger-button" type="submit" form="cloudflare-delete-account-form-<?= $accountKey ?>"
                    data-portal-pending="Excluindo conta Cloudflare…"<?= $catalogRevision === '' ? ' disabled' : '' ?>>Excluir conta</button>
        </footer>
    </dialog>
<?php endforeach; ?>

<dialog class="cloudflare-dialog" id="cloudflare-include-account-dialog" data-portal-dialog data-cloudflare-account-dialog
        aria-labelledby="cloudflare-include-account-title">
    <header class="panel-header">
        <?= $icon('vault') ?>
        <h2 id="cloudflare-include-account-title">Incluir conta</h2>
    </header>
    <div class="portal-dialog-body">
        <form class="form-fields cloudflare-fields" id="cloudflare-account-registration" method="post" action="<?= $escape($accountsUrl) ?>"
              data-portal-form data-portal-pending="Validando a credencial Cloudflare…"
              data-cloudflare-account-form data-cloudflare-entry-path-template="<?= $escape($accountEntryTemplate) ?>">
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="<?= $escape($catalogRevision) ?>">
            <input type="hidden" name="confirm" value="1">
            <input type="hidden" name="credential_mode" disabled>
            <input type="hidden" name="credential_path_mode" value="standard">
            <input type="hidden" name="keepass_ticket" disabled>
            <input type="hidden" name="confirmation_ticket" disabled>
            <label class="cloudflare-field cloudflare-field-wide">
                <span>Alias</span>
                <input name="alias" required maxlength="64" autocomplete="off" spellcheck="false" autofocus>
            </label>
            <label class="cloudflare-field cloudflare-field-wide">
                <span>Perfil KeePass</span>
                <select name="credential_profile" required>
                    <?php if (count($vaultProfiles) !== 1) : ?>
                        <option value="" selected disabled>Selecione um perfil</option>
                    <?php endif; ?>
                    <?php foreach ($vaultProfiles as $profile) : ?>
                        <option value="<?= $escape($profile) ?>"><?= $escape($profile) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <label class="cloudflare-confirmation cloudflare-field-wide">
                <input type="checkbox" id="cloudflare-customize-account-path" data-cloudflare-account-customize
                       aria-controls="cloudflare-account-entry-path">
                <span>Personalizar entrada</span>
            </label>
            <label class="cloudflare-field cloudflare-field-wide">
                <span>Entrada KeePass</span>
                <input id="cloudflare-account-entry-path" name="credential_entry_path" value="<?= $escape($accountEntryTemplate) ?>"
                       required disabled maxlength="512" autocomplete="off" spellcheck="false">
            </label>
            <div class="cloudflare-field-wide cloudflare-account-validate">
                <button class="primary-button cloudflare-secondary-button" id="cloudflare-validate-account-keepass"
                        type="submit" name="action" value="cloudflare:validate_account_keepass" formnovalidate
                        data-portal-pending="Validando a entrada no KeePass…">Validar KeePass</button>
            </div>
            <label class="cloudflare-field">
                <span>Account ID</span>
                <input name="account_id" required disabled maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
            </label>
            <label class="cloudflare-field">
                <span>API Token</span>
                <input name="api_token" type="password" required disabled maxlength="512" autocomplete="new-password" spellcheck="false">
            </label>
        </form>
        <section class="cloudflare-block" data-cloudflare-account-vault-choice hidden
                 aria-labelledby="cloudflare-account-vault-choice-title">
            <h3 id="cloudflare-account-vault-choice-title">A entrada KeePass já contém valores</h3>
            <p class="cloudflare-help" data-cloudflare-account-vault-choice-message hidden>
                A entrada precisa de um Account ID e um API Token válidos para ser reutilizada.
            </p>
        </section>
        <section class="cloudflare-block cloudflare-account-override" data-cloudflare-account-override hidden
                 aria-labelledby="cloudflare-account-override-title">
            <h3 id="cloudflare-account-override-title">Salvar sem validar o acesso?</h3>
        </section>
    </div>
    <footer class="form-footer" data-cloudflare-account-actions>
        <form method="dialog">
            <button class="primary-button cloudflare-secondary-button" type="submit" data-portal-close-dialog>Cancelar</button>
        </form>
        <button class="primary-button cloudflare-secondary-button" type="submit" form="cloudflare-account-registration"
                name="action" value="cloudflare:test_account_credentials" data-cloudflare-account-credential-action
                data-portal-pending="Testando acesso à conta…" disabled>Testar acesso</button>
        <button class="primary-button" type="submit" form="cloudflare-account-registration"
                name="action" value="cloudflare:save_account" data-cloudflare-account-credential-action
                data-portal-pending="Salvando conta Cloudflare…" disabled>Salvar conta</button>
    </footer>
    <footer class="form-footer" data-cloudflare-account-vault-choice-actions hidden>
        <button class="primary-button cloudflare-secondary-button" type="button" data-cloudflare-account-vault-cancel>Voltar</button>
        <button class="primary-button cloudflare-secondary-button" type="button" data-cloudflare-account-vault-mode="replace">Substituir credenciais</button>
        <button class="primary-button" type="button" data-cloudflare-account-vault-mode="existing">Usar valores existentes</button>
    </footer>
    <footer class="form-footer" data-cloudflare-account-override-actions hidden>
        <button class="primary-button cloudflare-secondary-button" type="button" data-cloudflare-account-override-cancel>Cancelar</button>
        <button class="primary-button" type="button" data-cloudflare-account-override-submit>Salvar mesmo assim</button>
    </footer>
</dialog>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-zones-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="cloudflare-zones-title">Zonas</h2>
    </header>
    <?php $cloudflareOperations('contas', ['diagnose_access' => 'Testando acesso à zona…']); ?>
    <?php if ($accounts === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta para adicionar uma zona.</p></div>
    <?php endif; ?>
    <?php if ($zones !== []) : ?>
        <table class="cloudflare-catalog-table" aria-labelledby="cloudflare-zones-title">
            <thead>
                <tr><th scope="col">Domínio</th><th scope="col">Ações</th></tr>
            </thead>
            <tbody>
                <?php foreach ($zones as $zone) : ?>
                    <?php $zoneKey = $escape(rawurlencode($zone['alias'])); ?>
                    <tr id="cloudflare-zone-record-<?= $zoneKey ?>">
                        <th scope="row"><?= $escape($zone['domain']) ?></th>
                        <td>
                            <div class="cloudflare-catalog-row-actions">
                                <button class="primary-button cloudflare-secondary-button cloudflare-catalog-icon-button" type="button"
                                        id="cloudflare-edit-zone-<?= $zoneKey ?>" aria-haspopup="dialog"
                                        aria-controls="cloudflare-edit-zone-dialog-<?= $zoneKey ?>"
                                        data-cloudflare-open-dialog="cloudflare-edit-zone-dialog-<?= $zoneKey ?>"
                                        title="Editar zona" aria-label="Editar zona <?= $escape($zone['domain']) ?>"><?= $icon('edit') ?></button>
                                <form method="post" action="<?= $escape($accountsUrl) ?>" data-portal-form>
                                    <?php $cloudflareForm('test_zone_credentials', $catalogRevision); ?>
                                    <input type="hidden" name="alias" value="<?= $escape($zone['alias']) ?>">
                                    <button class="primary-button cloudflare-secondary-button cloudflare-catalog-icon-button" type="submit"
                                            id="cloudflare-test-zone-<?= $zoneKey ?>" data-portal-busy-button
                                            title="Testar acesso" aria-label="Testar acesso à zona <?= $escape($zone['domain']) ?>"<?= $catalogRevision === '' ? ' disabled' : '' ?>>
                                        <span><?= $icon('check') ?></span>
                                        <span data-portal-busy-label aria-hidden="true"></span>
                                    </button>
                                </form>
                                <button class="primary-button cloudflare-catalog-icon-button cloudflare-danger-button" type="button"
                                        id="cloudflare-delete-zone-<?= $zoneKey ?>" aria-haspopup="dialog"
                                        aria-controls="cloudflare-delete-zone-dialog-<?= $zoneKey ?>"
                                        data-cloudflare-open-dialog="cloudflare-delete-zone-dialog-<?= $zoneKey ?>"
                                        title="Excluir zona" aria-label="Excluir zona <?= $escape($zone['domain']) ?>"<?= $catalogRevision === '' ? ' disabled' : '' ?>><?= $icon('delete') ?></button>
                            </div>
                        </td>
                    </tr>
                <?php endforeach; ?>
            </tbody>
        </table>
    <?php endif; ?>
    <footer class="form-footer cloudflare-catalog-add">
        <button class="primary-button" id="cloudflare-include-zone" type="button" aria-haspopup="dialog"
                aria-controls="cloudflare-include-zone-dialog"
                data-cloudflare-open-dialog="cloudflare-include-zone-dialog"<?= $canIncludeZone ? '' : ' disabled' ?>>Incluir zona</button>
    </footer>
</section>

<?php $renderZoneDialog(); ?>
<?php foreach ($zones as $zone) : ?>
    <?php $renderZoneDialog($zone); ?>
    <?php $zoneKey = $escape(rawurlencode($zone['alias'])); ?>
    <dialog class="cloudflare-dialog" id="cloudflare-delete-zone-dialog-<?= $zoneKey ?>" data-portal-dialog data-cloudflare-zone-dialog
            aria-labelledby="cloudflare-delete-zone-title-<?= $zoneKey ?>"
            aria-describedby="cloudflare-delete-zone-description-<?= $zoneKey ?>">
        <header class="panel-header">
            <?= $icon('delete') ?>
            <h2 id="cloudflare-delete-zone-title-<?= $zoneKey ?>">Excluir zona</h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields" id="cloudflare-delete-zone-form-<?= $zoneKey ?>" method="post" action="<?= $escape($accountsUrl) ?>"
                  data-portal-form data-cloudflare-zone-delete-form>
                <?php $cloudflareForm('delete_zone', $catalogRevision); ?>
                <input type="hidden" name="alias" value="<?= $escape($zone['alias']) ?>">
                <input type="hidden" name="confirm" value="1">
                <p class="cloudflare-help" id="cloudflare-delete-zone-description-<?= $zoneKey ?>">
                    Excluir a zona <strong><?= $escape($zone['domain']) ?></strong> do catálogo do Onmyōji? Sua entrada no KeePass será preservada.
                </p>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="button" data-portal-close-dialog autofocus>Cancelar</button>
            <button class="primary-button cloudflare-danger-button" type="submit" form="cloudflare-delete-zone-form-<?= $zoneKey ?>"
                    data-portal-pending="Excluindo zona Cloudflare…"<?= $catalogRevision === '' ? ' disabled' : '' ?>>Excluir zona</button>
        </footer>
    </dialog>
<?php endforeach; ?>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-hostnames-title">
    <header class="panel-header">
        <?= $icon('layers') ?>
        <h2 id="cloudflare-hostnames-title">Hostnames</h2>
    </header>
    <?php if ($hostnames !== [] || $gatewayHostname !== '') : ?>
        <dl class="detail-list">
            <?php foreach ($hostnames as $item) : ?>
                <?php
                $hostname = $item['hostname'];
                $route = $routesByHostname[$hostname] ?? null;
                $miniApps = $hostname === $gatewayHostname;
                ?>
                <div class="detail-row">
                    <dt><?= $escape($hostname) ?></dt>
                    <dd>
                        <?= $escape($zonesByAlias[$item['zone']]['domain'] ?? $item['zone']) ?> ·
                        <?php if ($miniApps) : ?>
                            Reservado · <a class="cloudflare-text-link" href="<?= $escape($sectionUrl('mini-apps')) ?>">Mini Apps</a>
                        <?php elseif ($route !== null) : ?>
                            <?= !empty($route['dns_record_id']) ? 'Publicado' : 'Reservado' ?> · <?= $escape($route['tunnel']) ?>
                        <?php else : ?>
                            Disponível
                        <?php endif; ?>
                    </dd>
                </div>
            <?php endforeach; ?>
            <?php if ($gatewayHostname !== '' && !in_array($gatewayHostname, array_column($hostnames, 'hostname'), true)) : ?>
                <div class="detail-row">
                    <dt><?= $escape($gatewayHostname) ?></dt>
                    <dd>Reservado · <a class="cloudflare-text-link" href="<?= $escape($sectionUrl('mini-apps')) ?>">Mini Apps</a></dd>
                </div>
            <?php endif; ?>
        </dl>
    <?php endif; ?>
    <?php if ($zones === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma zona para adicionar um hostname.</p></div>
    <?php else : ?>
        <?php $cloudflareHostnameForm('contas', $catalogRevision, $zones); ?>
    <?php endif; ?>
</section>

<?php if ($accessChecks !== []) : ?>
    <section class="panel cloudflare-panel" aria-labelledby="cloudflare-access-title">
        <header class="panel-header">
            <?= $icon('check') ?>
            <h2 id="cloudflare-access-title">Último teste de acesso</h2>
        </header>
        <dl class="detail-list" aria-live="polite">
            <?php foreach ($accessChecks as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd><?= $escape($cloudflareStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?>
                        <?php if (!empty($check['action'])) : ?><br><span class="cloudflare-help"><?= $escape($check['action']) ?></span><?php endif; ?>
                    </dd>
                </div>
            <?php endforeach; ?>
        </dl>
    </section>
<?php endif; ?>
