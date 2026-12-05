<?php

declare(strict_types=1);

$settingsUrl = $sectionUrl('keepass');

if ($keepassSettingsMode === 'decoy') {
    $renderContentPanel('keepass-settings-unavailable', 'safe', 'Cofres cadastrados', static function (): void { ?>
        <div class="form-fields keepass-fields">
            <p role="alert">Não foi possível localizar a ferramenta KeePassXC. Verifique a instalação.</p>
        </div>
    <?php });
    return;
}

if ($keepassSettingsMode === 'locked') {
    $renderContentPanel('keepass-settings-gate', 'safe', 'Desbloquear configurações', static function () use (
        $settingsUrl, $keepassAccessError, $csrf, $escape, $renderKeepassSecret
    ): void { ?>
        <?php if ($keepassAccessError !== null) : ?>
            <div class="form-fields keepass-fields"><p role="alert"><?= $escape($keepassAccessError) ?></p></div>
        <?php else : ?>
            <form class="form-fields keepass-fields" id="keepass-settings-unlock-form" method="post"
                  action="<?= $escape($settingsUrl) ?>" autocomplete="off" data-portal-form>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="">
                <input type="hidden" name="action" value="keepass-settings:unlock">
                <?php $renderKeepassSecret('password', 'Senha de acesso'); ?>
            </form>
            <footer class="form-footer">
                <button class="primary-button" type="submit" form="keepass-settings-unlock-form"
                        data-portal-pending="Desbloqueando…">Desbloquear</button>
            </footer>
        <?php endif; ?>
    <?php });
    return;
}

$changingPasswords = $keepassSettingsMode === 'real';
$idleMinutes = $keepassGrant['idleMinutes'] ?? KEEPASS_UNLOCK_DEFAULT_IDLE_MINUTES;
$editAccessLabel = $changingPasswords ? 'Alterar senhas' : 'Configurar senhas';
$renderContentPanel('keepass-unlock-panel', 'safe', 'Senhas de acesso às telas', static function () use (
    $changingPasswords, $settingsUrl, $editAccessLabel, $renderPanelHeading, $renderKeepassSecret,
    $idleMinutes, $escape, $csrf
): void { ?>
    <?php if ($changingPasswords) : ?>
        <form class="form-fields keepass-fields" id="keepass-idle-form" method="post" action="<?= $escape($settingsUrl) ?>" data-portal-form>
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="">
            <input type="hidden" name="action" value="keepass-settings:save-idle">
            <label class="form-field">
                <span>Bloquear após (minutos)</span>
                <input type="number" name="idle_minutes" value="<?= $escape($idleMinutes) ?>" step="1" required
                       min="<?= KEEPASS_UNLOCK_MIN_IDLE_MINUTES ?>" max="<?= KEEPASS_UNLOCK_MAX_IDLE_MINUTES ?>">
                <small>Vale para as duas telas. Sair da tela também encerra seu acesso.</small>
            </label>
        </form>
    <?php else : ?>
        <div class="form-fields keepass-fields">
            <p>Cadastre as senhas para habilitar esta página e Cofre &amp; 2FA.</p>
        </div>
    <?php endif; ?>
    <footer class="form-footer">
        <button type="button" class="primary-button<?= $changingPasswords ? ' secondary-button' : '' ?>" id="keepass-edit-access" data-portal-show-dialog="keepass-unlock-dialog"
                aria-haspopup="dialog" aria-controls="keepass-unlock-dialog">
            <?= $escape($editAccessLabel) ?>
        </button>
        <?php if ($changingPasswords) : ?>
            <button type="submit" class="primary-button" form="keepass-idle-form" data-portal-pending="Salvando tempo…">Salvar tempo</button>
        <?php endif; ?>
    </footer>
    <dialog class="keepass-dialog" id="keepass-unlock-dialog" data-portal-dialog aria-labelledby="keepass-unlock-dialog-title">
        <?php $renderPanelHeading('keepass-unlock-dialog-title', 'safe', $editAccessLabel); ?>
        <div class="portal-dialog-body">
            <form class="form-fields keepass-fields" id="keepass-configure-form" method="post" action="<?= $escape($settingsUrl) ?>"
                  autocomplete="off" data-portal-form data-portal-refresh-dialog>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="">
                <input type="hidden" name="action" value="keepass-access:configure">
                <?php if ($changingPasswords) : ?>
                    <?php $renderKeepassSecret('current_password', 'Senha real atual'); ?>
                <?php endif; ?>
                <p>Use senhas diferentes. Mínimo de <?= KEEPASS_UNLOCK_REAL_MIN_LENGTH ?> caracteres para a real e <?= KEEPASS_UNLOCK_DECOY_MIN_LENGTH ?> para a de disfarce.</p>
                <?php if ($changingPasswords) : ?>
                    <p>A troca bloqueia as sessões abertas nas duas telas.</p>
                <?php endif; ?>
                <div class="keepass-grid">
                    <?php $renderKeepassSecret('real_password', 'Senha real', KEEPASS_UNLOCK_REAL_MIN_LENGTH); ?>
                    <?php $renderKeepassSecret('real_confirmation', 'Confirmar senha real', KEEPASS_UNLOCK_REAL_MIN_LENGTH); ?>
                    <?php $renderKeepassSecret('decoy_password', 'Senha de disfarce', KEEPASS_UNLOCK_DECOY_MIN_LENGTH); ?>
                    <?php $renderKeepassSecret('decoy_confirmation', 'Confirmar senha de disfarce', KEEPASS_UNLOCK_DECOY_MIN_LENGTH); ?>
                </div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" class="primary-button" form="keepass-configure-form" data-portal-pending="Salvando senhas…">Salvar senhas</button>
        </footer>
    </dialog>
<?php });
