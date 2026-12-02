<?php

declare(strict_types=1);

$name = $selectedProfile['name'];
$profileId = $keepassProfileId($name);
$authLabel = $keepassAuthLabel($selectedProfile['auth_mode']);
?>

<div class="keepass-editor" id="keepass-editor">
    <a class="keepass-back" id="keepass-back" href="<?= $escape($keepassUrl) ?>"><?= $icon('arrow-right') ?>Voltar aos cofres</a>
    <section class="panel" aria-labelledby="keepass-profile-title">
        <header class="panel-header">
            <?= $icon('vault') ?>
            <h2 id="keepass-profile-title"><?= $escape($name) ?></h2>
        </header>
        <form method="post" action="<?= $escape($keepassFormUrl) ?>" id="keepass-test-form" hidden data-portal-form>
            <?php $keepassHidden('test', $name); ?>
        </form>
        <form method="post" action="<?= $escape($keepassFormUrl) ?>" id="keepass-update-form"
              data-portal-form aria-labelledby="keepass-profile-settings">
            <?php $keepassHidden('update', $name); ?>
            <div class="form-fields keepass-fields">
                <h3 id="keepass-profile-settings">Configurações do cofre</h3>
                <?php if ($selectedProfile['shared_vault']) : ?>
                    <p class="keepass-warning">Alterar o arquivo ou o executável afeta os outros perfis que compartilham este cofre.</p>
                <?php endif; ?>
                <div class="keepass-grid keepass-connection-grid">
                    <label class="keepass-field">
                        <span>Caminho do arquivo KDBX</span>
                        <input name="database" value="<?= $escape($selectedProfile['database']) ?>" maxlength="4096" autocomplete="off" spellcheck="false">
                    </label>
                    <?php $keepassExecutable($selectedProfile['executable']); ?>
                </div>
                <?php $keepassRoots($selectedProfile['roots']); ?>
            </div>
            <footer class="form-footer">
                <?php $keepassTestButton($name, formId: 'keepass-test-form'); ?>
                <button class="primary-button" id="keepass-save" type="submit" data-portal-busy-button>
                    <span>Salvar configurações</span>
                    <span data-portal-busy-label role="status">Salvando…</span>
                </button>
            </footer>
        </form>
    </section>

    <section class="panel" aria-labelledby="keepass-profile-auth">
        <header class="panel-header">
            <?= $icon('sliders') ?>
            <h2 id="keepass-profile-auth">Autenticação</h2>
        </header>
        <dl class="keepass-auth-description">
            <div><dt>Provedor</dt><dd><?= $escape($authLabel) ?></dd></div>
            <?php if ($isWindows && $selectedProfile['windows_target'] !== '') : ?>
                <div><dt>Destino da credencial</dt><dd><?= $escape($selectedProfile['windows_target']) ?></dd></div>
            <?php endif; ?>
        </dl>
        <footer class="form-footer keepass-auth-actions">
            <button class="primary-button secondary-button" id="<?= $escape($profileId . '-auth-open') ?>" type="button"
                    aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($profileId . '-auth') ?>">Configurar provedor</button>
            <button class="primary-button secondary-button" id="<?= $escape($profileId . '-password-open') ?>" type="button"
                    aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($profileId . '-password') ?>">Salvar senha mestra</button>
        </footer>
    </section>
</div>

<?php
$keepassDialog($profileId . '-auth', 'Configurar autenticação', 'Salvar autenticação', 'Configurando autenticação…', static function () use (
    $keepassHidden, $name, $selectedProfile, $keepassTarget, $isWindows
): void {
    $keepassHidden('auth', $name);
    if ($isWindows) :
        $keepassTarget($selectedProfile['windows_target']); ?>
        <p class="keepass-hint">Se alterar o destino, salve a senha mestra no novo local.</p>
    <?php else : ?>
        <p>O perfil passará a usar o arquivo protegido da instância. Salve a senha mestra nesse arquivo após a troca.</p>
    <?php endif;
});

$keepassDialog($profileId . '-password', 'Salvar senha mestra', 'Salvar senha', 'Protegendo senha mestra…', static function () use (
    $keepassHidden, $name, $selectedProfile, $escape, $keepassPassword, $isWindows, $authLabel
): void {
    $keepassHidden('password', $name);
    if (!$isWindows && $selectedProfile['auth_mode'] === 'command') : ?>
        <label class="keepass-field">
            <span>Armazenamento</span>
            <select name="provider">
                <option value="current">Secret Service</option>
                <option value="protected_file">Arquivo local protegido</option>
            </select>
        </label>
    <?php else : ?>
        <input type="hidden" name="provider" value="current">
        <p class="keepass-hint"><?= $escape($authLabel) ?></p>
    <?php endif;
    $keepassPassword();
});
