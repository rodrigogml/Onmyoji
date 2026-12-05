<?php

declare(strict_types=1);

$vaultProfile = $keepassGrant['selected'];
$vaultUrl = $sectionUrl('keepass-access');
$vaultInitial = isset($keepassVaultInitial)
    ? json_encode($keepassVaultInitial, JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR)
    : null;
$renderContentPanel('keepass-vault', 'safe', $vaultProfile, static function () use (
    $vaultProfile, $vaultUrl, $keepassGrant, $csrf, $escape
): void { ?>
    <div class="keepass-vault-body">
        <p class="keepass-vault-feedback" role="status" data-vault-status>Carregando cofre…</p>
        <p class="keepass-vault-error" role="alert" data-vault-error hidden></p>
        <nav aria-label="Caminho da pasta" data-vault-breadcrumb hidden></nav>
        <div class="keepass-vault-layout" data-vault-contents hidden>
            <aside class="keepass-vault-folders" aria-labelledby="keepass-vault-folders-title">
                <h3 id="keepass-vault-folders-title">Pastas</h3>
                <div data-vault-tree></div>
            </aside>
            <div class="keepass-vault-group">
                <h3 id="keepass-vault-entries-title">Entradas</h3>
                <div data-vault-entries></div>
                <div class="keepass-vault-actions">
                    <button class="primary-button secondary-button" type="button" data-vault-action="copy-group" hidden>Copiar caminho da pasta</button>
                    <button class="primary-button secondary-button" type="button" data-vault-action="more" hidden>Carregar mais</button>
                </div>
            </div>
        </div>
        <button class="primary-button secondary-button" type="button" data-vault-action="retry" hidden>Tentar novamente</button>
        <section class="keepass-vault-detail" aria-labelledby="keepass-vault-entry-title" data-vault-detail hidden>
            <h3 id="keepass-vault-entry-title" tabindex="-1" data-vault-entry-title></h3>
            <dl>
                <div data-vault-field="username" hidden>
                    <dt>Usuário</dt>
                    <dd><span data-vault-username></span>
                        <button class="primary-button secondary-button" type="button" data-vault-action="copy-username">Copiar usuário</button>
                    </dd>
                </div>
                <div data-vault-field="password" hidden>
                    <dt>Senha</dt>
                    <dd><button class="primary-button secondary-button" type="button" data-vault-action="copy-password">Copiar senha</button></dd>
                </div>
                <div data-vault-field="totp" hidden>
                    <dt>Código TOTP</dt>
                    <dd>
                        <code data-vault-totp hidden></code>
                        <span data-vault-totp-time></span>
                        <button class="primary-button secondary-button" type="button" data-vault-action="show-totp">Mostrar código</button>
                        <button class="primary-button secondary-button" type="button" data-vault-action="copy-totp">Copiar código</button>
                    </dd>
                </div>
            </dl>
            <p data-vault-no-fields hidden>Nenhum usuário, senha ou código TOTP disponível nesta entrada.</p>
            <div class="keepass-vault-actions">
                <button class="primary-button secondary-button" type="button" data-vault-action="close-entry">Fechar detalhes</button>
            </div>
        </section>
    </div>
    <form class="form-footer" method="post" action="<?= $escape($vaultUrl) ?>" data-portal-form>
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="">
        <input type="hidden" name="action" value="keepass-vault:select">
        <input type="hidden" name="grant" value="<?= $escape($keepassGrant['grant']) ?>">
        <input type="hidden" name="profile" value="<?= $escape($vaultProfile) ?>">
        <button class="primary-button secondary-button" type="submit">Trocar cofre</button>
    </form>
<?php }, classes: 'keepass-vault-panel', data: [
    'keepass-vault' => $vaultProfile, 'keepass-vault-url' => $vaultUrl, 'keepass-vault-initial' => $vaultInitial,
]);
