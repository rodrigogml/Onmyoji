<?php

declare(strict_types=1);

$name = $selectedProfile['name'];
$profileId = $keepassProfileId($name);
$authLabel = $keepassAuthLabel($selectedProfile['auth_mode']);
?>

<div class="keepass-editor" id="keepass-editor">
    <div class="keepass-editor-nav">
        <a class="keepass-back" id="keepass-back" href="<?= $escape($keepassUrl) ?>"><?= $icon('arrow-left') ?>Voltar aos cofres</a>
        <?php $renderKeepassSettingsLock(); ?>
    </div>
    <?php $renderContentPanel('keepass-profile-settings-panel', 'safe', $name, static function () use (
        $escape, $keepassFormUrl, $keepassHidden, $keepassProfileFields, $keepassTestButton, $name, $selectedProfile
    ): void { ?>
        <form method="post" action="<?= $escape($keepassFormUrl) ?>" id="keepass-test-form" hidden data-portal-form>
            <?php $keepassHidden('test', $name); ?>
        </form>
        <form method="post" action="<?= $escape($keepassFormUrl) ?>" id="keepass-update-form"
              data-portal-form aria-labelledby="keepass-profile-settings">
            <?php $keepassHidden('update', $name); ?>
            <div class="form-fields keepass-fields">
                <h3 id="keepass-profile-settings">Configurações do cofre</h3>
                <?php $keepassProfileFields($selectedProfile); ?>
            </div>
            <footer class="form-footer">
                <?php $keepassTestButton($name, formId: 'keepass-test-form'); ?>
                <button class="primary-button" id="keepass-save" type="submit" data-portal-busy-button>
                    <span>Salvar configurações</span>
                    <span data-portal-busy-label role="status">Salvando…</span>
                </button>
            </footer>
        </form>
    <?php }, headingId: 'keepass-profile-title'); ?>

    <?php $renderContentPanel('keepass-profile-auth-panel', 'sliders', 'Autenticação', static function () use (
        $escape, $authLabel, $selectedProfile, $isWindows, $profileId
    ): void { ?>
        <dl class="detail-list detail-list-plain">
            <div class="detail-row"><dt>Provedor</dt><dd><?= $escape($authLabel) ?></dd></div>
            <?php if ($isWindows && $selectedProfile['windows_target'] !== '') : ?>
                <div class="detail-row"><dt>Destino da credencial</dt><dd><?= $escape($selectedProfile['windows_target']) ?></dd></div>
            <?php endif; ?>
        </dl>
        <footer class="form-footer">
            <button class="primary-button secondary-button" id="<?= $escape($profileId . '-auth-open') ?>" type="button"
                    aria-haspopup="dialog" aria-controls="<?= $escape($profileId . '-auth') ?>"
                    data-portal-show-dialog="<?= $escape($profileId . '-auth') ?>">Configurar provedor</button>
            <button class="primary-button secondary-button" id="<?= $escape($profileId . '-password-open') ?>" type="button"
                    aria-haspopup="dialog" aria-controls="<?= $escape($profileId . '-password') ?>"
                    data-portal-show-dialog="<?= $escape($profileId . '-password') ?>">Salvar senha mestra</button>
        </footer>
    <?php }, headingId: 'keepass-profile-auth'); ?>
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
        <label class="form-field">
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
