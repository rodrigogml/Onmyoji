<?php

declare(strict_types=1);

$management = $cloudflareState['management'] ?? [];
$catalogRevision = isset($management['revision']) ? (string) $management['revision'] : '';
$daemonRunning = ($cloudflareState['daemon_running'] ?? false) === true;
$accounts = $management['accounts'] ?? [];
$zones = $management['zones'] ?? [];
$hostnames = $management['hostnames'] ?? [];
$routesByHostname = array_column($management['routes'] ?? [], null, 'hostname');
$zonesByAlias = array_column($zones, null, 'alias');
$gatewayHostname = $management['gateway']['hostname'] ?? $cloudflareState['settings']['hostname'] ?? '';
$vaultProfiles = $cloudflareState['vault_profiles'] ?? [];
$accountsUrl = $cloudflareUrl('contas');
$accessChecks = $cloudflareResults['diagnose_access']['result']['checks'] ?? [];
$canIncludeAccount = $catalogRevision !== '' && $vaultProfiles !== [];
$legacyEntry = $cloudflareState['default_entry_path'] ?? '';
$identity = str_contains($legacyEntry, '/Serviço/') ? explode('/Serviço/', $legacyEntry, 2)[0] : ($instance['name'] ?? 'Shikigami');
$accountEntryTemplate = $cloudflareState['account_entry_path_template'] ?? $identity . '/Serviço/Cloudflare:Conta:{alias}:TunnelApiToken';
$renderVaultReference = static function (array $record, string $purpose) use ($vaultProfiles, $escape): void {
    $selected = $record['credential_profile'] ?? (count($vaultProfiles) === 1 ? $vaultProfiles[0] : '');
    ?>
    <label class="cloudflare-field">
        <span>Perfil KeePass</span>
        <select name="credential_profile" required>
            <option value="" disabled<?= in_array($selected, $vaultProfiles, true) ? '' : ' selected' ?>>Selecione um perfil</option>
            <?php foreach ($vaultProfiles as $profile) : ?>
                <option value="<?= $escape($profile) ?>"<?= $selected === $profile ? ' selected' : '' ?>><?= $escape($profile) ?></option>
            <?php endforeach; ?>
        </select>
    </label>
    <label class="cloudflare-field">
        <span>Entrada KeePass</span>
        <input name="credential_entry_path" value="<?= $escape($record['credential_entry_path'] ?? '') ?>" required maxlength="512" autocomplete="off" spellcheck="false">
    </label>
    <p class="cloudflare-help"><?= $escape($purpose) ?></p>
<?php };

$renderProfile = static function (string $kind, array $record = []) use (
    $accountsUrl, $catalogRevision, $accounts, $vaultProfiles, $renderVaultReference, $cloudflareForm, $escape
): void {
    $isZone = $kind === 'zone';
    $alias = $record['alias'] ?? '';
    $canSave = $catalogRevision !== '' && $vaultProfiles !== [] && (!$isZone || $accounts !== []);
    ?>
    <form class="cloudflare-action-form" id="cloudflare-<?= $escape($kind . '-' . ($alias === '' ? 'new' : 'edit-' . rawurlencode($alias))) ?>"
          method="post" action="<?= $escape($accountsUrl) ?>" data-portal-form>
        <?php $cloudflareForm($isZone ? 'save_zone' : 'save_account', $catalogRevision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields cloudflare-fields">
            <label class="cloudflare-field">
                <span>Alias</span>
                <input name="alias" value="<?= $escape($alias) ?>"<?= $alias === '' ? ' required' : ' readonly' ?> maxlength="64" autocomplete="off" spellcheck="false">
            </label>
            <?php if ($isZone) : ?>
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
                    <span>Domínio</span>
                    <input name="domain" value="<?= $escape($record['domain'] ?? '') ?>" placeholder="exemplo.com.br" required maxlength="253" autocomplete="off" spellcheck="false">
                </label>
            <?php endif; ?>
            <?php $identifier = $isZone ? 'zone_id' : 'account_id'; ?>
            <label class="cloudflare-field">
                <span><?= $isZone ? 'Zone ID' : 'Account ID' ?></span>
                <input name="<?= $escape($identifier) ?>" value="<?= $escape($record[$identifier] ?? '') ?>" required maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
            </label>
            <?php $renderVaultReference($record, $isZone
                ? 'Use a entrada do API Token com acesso de leitura da zona e permissões DNS na zona cadastrada.'
                : 'Use a entrada do API Token com permissão de Cloudflare Tunnel para esta conta.'); ?>
            <?php if (!empty($record['gateway_only'])) : ?>
                <p class="cloudflare-help">Cadastro importado para a publicação integrada. Selecione a credencial autorizada e salve para liberar o uso em rotas externas.</p>
            <?php endif; ?>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $canSave ? '' : ' disabled' ?>><?= $isZone ? 'Salvar zona' : 'Salvar conta' ?></button>
        </footer>
    </form>
<?php };

$testAccess = static function (string $kind, string $alias) use ($accountsUrl, $catalogRevision, $cloudflareForm, $daemonRunning, $escape): void { ?>
    <form class="form-footer" method="post" action="<?= $escape($accountsUrl) ?>" data-portal-form>
        <?php $cloudflareForm('diagnose_access', $catalogRevision); ?>
        <input type="hidden" name="<?= $escape($kind) ?>" value="<?= $escape($alias) ?>">
        <button class="primary-button cloudflare-secondary-button" type="submit"
                aria-label="Testar acesso a <?= $escape($alias) ?>"<?= $daemonRunning ? '' : ' disabled' ?>>Testar acesso</button>
    </form>
<?php }; ?>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-accounts-title">
    <header class="panel-header">
        <?= $icon('vault') ?>
        <h2 id="cloudflare-accounts-title">Contas</h2>
    </header>
    <?php
    if (!empty($management['error']) || $catalogRevision === '') {
        $cloudflareContext('Catálogo indisponível', ($management['error'] ?? '') ?: 'O catálogo Cloudflare está indisponível.');
    } elseif ($vaultProfiles === []) {
        $cloudflareContext('Perfil KeePass necessário', 'Cadastre um perfil KeePass no setup da instância para vincular as credenciais.');
    } elseif (!$daemonRunning) {
        $cloudflareContext('Daemon parado', 'Inicie o daemon para executar operações Cloudflare.');
    }
    ?>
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
    <?php if ($gatewayHostname !== '' && !in_array($gatewayHostname, array_column($hostnames, 'hostname'), true)) : ?>
        <form class="cloudflare-action-form" id="cloudflare-import-gateway" method="post" action="<?= $escape($accountsUrl) ?>"
              data-portal-form data-portal-pending="Importando a publicação de <?= $escape($gatewayHostname) ?>…">
            <?php $cloudflareForm('import_gateway', $catalogRevision); ?>
            <input type="hidden" name="confirm" value="1">
            <footer class="form-footer">
                <button class="primary-button cloudflare-secondary-button" type="submit"<?= $daemonRunning ? '' : ' disabled' ?>>Importar publicação atual</button>
            </footer>
        </form>
    <?php endif; ?>
    <?php foreach ($accounts as $account) : ?>
        <details class="cloudflare-record" id="cloudflare-account-record-<?= $escape(rawurlencode($account['alias'])) ?>">
            <summary><?= $escape($account['alias']) ?></summary>
            <?php $renderProfile('account', $account); ?>
            <?php $testAccess('account', $account['alias']); ?>
        </details>
    <?php endforeach; ?>
    <footer class="form-footer cloudflare-account-add">
        <h3>Nova conta</h3>
        <button class="primary-button" id="cloudflare-include-account" type="button" aria-haspopup="dialog"
                aria-controls="cloudflare-include-account-dialog"
                data-cloudflare-open-dialog="cloudflare-include-account-dialog"<?= $canIncludeAccount ? '' : ' disabled' ?>>Incluir conta</button>
    </footer>
</section>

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
            <label class="cloudflare-field">
                <span>Alias</span>
                <input name="alias" required maxlength="64" pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,63}" autocomplete="off" spellcheck="false" autofocus>
            </label>
            <label class="cloudflare-field">
                <span>Account ID</span>
                <input name="account_id" required maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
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
            <fieldset class="cloudflare-account-options cloudflare-field-wide">
                <legend>Entrada KeePass</legend>
                <label><input type="radio" name="credential_path_mode" value="standard" checked> Usar caminho padrão</label>
                <label><input type="radio" name="credential_path_mode" value="custom"> Informar outro caminho</label>
            </fieldset>
            <label class="cloudflare-field cloudflare-field-wide" data-cloudflare-standard-account-path>
                <span>Caminho padrão</span>
                <input id="cloudflare-account-standard-path" value="<?= $escape($accountEntryTemplate) ?>" readonly>
            </label>
            <label class="cloudflare-field cloudflare-field-wide" data-cloudflare-custom-account-path hidden>
                <span>Caminho da entrada</span>
                <input name="credential_entry_path" maxlength="512" autocomplete="off" spellcheck="false" disabled>
            </label>
            <fieldset class="cloudflare-account-options cloudflare-field-wide">
                <legend>API Token</legend>
                <label><input type="radio" name="credential_mode" value="provided" checked> Informar API Token</label>
                <label><input type="radio" name="credential_mode" value="existing"> Usar entrada existente</label>
            </fieldset>
            <label class="cloudflare-field cloudflare-field-wide" data-cloudflare-account-token>
                <span>API Token da conta</span>
                <input name="api_token" type="password" required maxlength="512" autocomplete="new-password" spellcheck="false">
            </label>
            <p class="cloudflare-help">Use um token com permissão de Cloudflare Tunnel nesta conta. Ao salvar uma conta com um token informado aqui, o Onmyōji grava o token no KeePass.</p>
        </form>
    </div>
    <footer class="form-footer">
        <form method="dialog">
            <button class="primary-button cloudflare-secondary-button" type="submit" data-portal-close-dialog>Cancelar</button>
        </form>
        <button class="primary-button cloudflare-secondary-button" type="submit" form="cloudflare-account-registration"
                name="action" value="cloudflare:test_account_credentials" data-portal-pending="Testando acesso à conta…">Testar acesso</button>
        <button class="primary-button" type="submit" form="cloudflare-account-registration"
                name="action" value="cloudflare:save_account" data-portal-pending="Salvando conta Cloudflare…">Salvar conta</button>
    </footer>
</dialog>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-zones-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="cloudflare-zones-title">Zonas</h2>
    </header>
    <?php if ($accounts === []) : ?>
        <div class="cloudflare-block"><p class="cloudflare-help">Cadastre uma conta para adicionar uma zona.</p></div>
    <?php else : ?>
        <details class="cloudflare-record" id="cloudflare-zone-add"<?= $zones === [] ? ' open' : '' ?>>
            <summary>Nova zona</summary>
            <?php $renderProfile('zone'); ?>
        </details>
    <?php endif; ?>
    <?php foreach ($zones as $zone) : ?>
        <details class="cloudflare-record" id="cloudflare-zone-record-<?= $escape(rawurlencode($zone['alias'])) ?>">
            <summary><?= $escape($zone['domain']) ?> <small><?= $escape($zone['account']) ?></small></summary>
            <?php $renderProfile('zone', $zone); ?>
            <?php $testAccess('zone', $zone['alias']); ?>
        </details>
    <?php endforeach; ?>
</section>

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

<?php $cloudflareOperations('contas', ['diagnose_access', 'import_gateway']); ?>
