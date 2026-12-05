<?php

declare(strict_types=1);

$vaultProfile = $keepassGrant['selected'];
$vaultUrl = $sectionUrl('keepass-access');
$vaultInitial = isset($keepassVaultInitial)
    ? json_encode($keepassVaultInitial, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR)
    : null;
$renderContentPanel('keepass-vault', 'safe', $vaultProfile, static function () use (
    $vaultProfile, $vaultUrl, $keepassGrant, $csrf, $escape, $icon
): void { ?>
    <div class="keepass-vault-body">
        <div class="keepass-vault-toolbar">
            <form class="keepass-vault-search" role="search" aria-label="Busca no cofre" data-vault-search>
                <label for="keepass-vault-query">Buscar entradas</label>
                <div class="keepass-vault-search-controls">
                    <input type="text" id="keepass-vault-query" name="query" inputmode="search" maxlength="256"
                           placeholder="Título ou caminho" autocomplete="off" spellcheck="false">
                    <button type="button" class="keepass-vault-icon" data-vault-action="clear-search"
                            aria-label="Fechar busca" title="Fechar busca" hidden><?= $icon('close') ?></button>
                    <button type="submit" class="keepass-vault-icon" aria-label="Buscar" title="Buscar"><?= $icon('search') ?></button>
                </div>
            </form>
            <nav aria-label="Caminho da pasta" data-vault-breadcrumb hidden></nav>
        </div>
        <div class="keepass-vault-layout" data-vault-contents>
            <aside class="keepass-vault-folders" aria-labelledby="keepass-vault-folders-title">
                <h3 id="keepass-vault-folders-title">Pastas</h3>
                <div data-vault-tree></div>
            </aside>
            <div class="keepass-vault-group">
                <h3 id="keepass-vault-entries-title">Entradas</h3>
                <div class="keepass-vault-results" data-vault-results>
                    <div data-vault-entries></div>
                    <p class="keepass-vault-error" role="alert" data-vault-error hidden></p>
                    <div class="keepass-vault-actions">
                        <button class="primary-button secondary-button" type="button" data-vault-action="retry" hidden>Tentar novamente</button>
                        <button class="primary-button secondary-button" type="button" data-vault-action="more" hidden>Carregar mais</button>
                    </div>
                    <p class="portal-progress keepass-vault-progress" role="status" data-vault-status>Carregando cofre…</p>
                </div>
            </div>
        </div>
    </div>
    <dialog class="keepass-dialog keepass-vault-dialog" id="keepass-vault-details" data-vault-detail data-portal-dialog
            aria-labelledby="keepass-vault-entry-title">
        <header class="panel-header">
            <?= $icon('eye') ?>
            <h2 id="keepass-vault-entry-title" tabindex="-1" data-vault-entry-title>Detalhes da entrada</h2>
        </header>
        <div class="portal-dialog-body keepass-vault-detail-content">
            <div data-vault-detail-body></div>
            <p class="keepass-vault-error" role="alert" data-vault-detail-error hidden></p>
            <p class="portal-progress keepass-vault-progress" role="status" data-vault-detail-status></p>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-vault-action="close-entry">Fechar</button>
        </footer>
    </dialog>
    <?php foreach (['copy', 'user', 'key', 'clock', 'eye', 'eye-off'] as $name) : ?>
        <template data-vault-icon="<?= $escape($name) ?>"><?= $icon($name) ?></template>
    <?php endforeach; ?>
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
