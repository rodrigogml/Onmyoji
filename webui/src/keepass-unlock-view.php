<?php

declare(strict_types=1);

$settingsUrl = $sectionUrl('keepass');
$accessConfigured = $keepassAccessConfigured ?? false;
$diagnosticRevision = $keepassState['revision'] ?? '';
$diagnosticProfiles = $keepassState['profiles'] ?? [];
$diagnostic = ($keepassDiagnostic['revision'] ?? null) === $diagnosticRevision ? $keepassDiagnostic : null;
$editAccessLabel = $accessConfigured ? 'Alterar senhas' : 'Configurar senhas';

$renderContentPanel('keepass-unlock-panel', 'safe', 'Acesso à ferramenta', static function () use (
    $accessConfigured, $settingsUrl, $editAccessLabel, $diagnosticRevision, $diagnosticProfiles, $diagnostic,
    $keepassAccessError, $renderPanelHeading, $escape, $csrf
): void { ?>
    <?php if (isset($keepassAccessError)) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($keepassAccessError) ?></p></div>
        <?php return; ?>
    <?php endif; ?>
    <div class="form-fields keepass-fields">
        <p><?= $accessConfigured ? 'Senhas de acesso configuradas.' : 'Cadastre as duas senhas de acesso para habilitar Cofre &amp; 2FA.' ?></p>
        <?php if ($accessConfigured && $diagnosticProfiles !== []) : ?>
            <form id="keepass-diagnose-form" method="post" action="<?= $escape($settingsUrl) ?>" data-portal-form>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($diagnosticRevision) ?>">
                <input type="hidden" name="action" value="keepass-access:diagnose">
                <label class="form-field">
                    <span>Perfil para diagnóstico</span>
                    <select name="name" required>
                        <option value="">Selecione um perfil</option>
                        <?php foreach ($diagnosticProfiles as $profile) : ?>
                            <option value="<?= $escape($profile['name']) ?>"<?= $profile['name'] === ($diagnostic['profile'] ?? null) ? ' selected' : '' ?>><?= $escape($profile['name']) ?></option>
                        <?php endforeach; ?>
                    </select>
                    <small>Desbloqueie Cofre &amp; 2FA com a senha real antes de executar o diagnóstico.</small>
                </label>
            </form>
        <?php endif; ?>
        <?php if ($diagnostic !== null) : ?>
            <dl class="detail-list detail-list-plain" aria-label="Diagnóstico KeePassXC">
                <div class="detail-row"><dt>Versão do KeePassXC</dt><dd><?= $escape($diagnostic['version'] ?: 'Indisponível') ?></dd></div>
                <div class="detail-row"><dt>Listagem de entradas</dt><dd><?= $diagnostic['list'] ? 'Disponível' : 'Indisponível' ?></dd></div>
                <div class="detail-row"><dt>Consulta de TOTP</dt><dd><?= $diagnostic['totp'] ? 'Disponível' : 'Indisponível' ?></dd></div>
                <div class="detail-row"><dt>Resultado</dt><dd><?= match ($diagnostic['state']) {
                    'ready' => 'Acesso confirmado',
                    'open_failed' => 'Falha na abertura do KDBX',
                    'incompatible' => 'Executável incompatível',
                    'unavailable' => 'Executável indisponível',
                } ?></dd></div>
            </dl>
        <?php endif; ?>
    </div>
    <footer class="form-footer">
        <?php if ($accessConfigured && $diagnosticProfiles !== []) : ?>
            <button type="submit" class="primary-button secondary-button" form="keepass-diagnose-form"
                    data-portal-pending="Executando diagnóstico…">Executar diagnóstico</button>
        <?php endif; ?>
        <button type="button" class="primary-button" id="keepass-edit-access" data-portal-show-dialog="keepass-unlock-dialog"
                aria-haspopup="dialog" aria-controls="keepass-unlock-dialog">
            <?= $escape($editAccessLabel) ?>
        </button>
    </footer>
    <dialog class="keepass-dialog" id="keepass-unlock-dialog" data-portal-dialog aria-labelledby="keepass-unlock-dialog-title">
        <?php $renderPanelHeading('keepass-unlock-dialog-title', 'safe', $editAccessLabel); ?>
        <div class="portal-dialog-body">
            <form class="form-fields keepass-fields" id="keepass-configure-form" method="post" action="<?= $escape($settingsUrl) ?>"
                  autocomplete="off" data-portal-form data-portal-refresh-dialog>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="">
                <input type="hidden" name="action" value="keepass-access:configure">
                <?php if ($accessConfigured) : ?>
                    <label class="form-field">
                        <span>Senha real atual</span>
                        <input type="password" name="current_password" autocomplete="new-password" required>
                    </label>
                <?php endif; ?>
                <p>Use senhas diferentes. A real exige pelo menos <?= KEEPASS_UNLOCK_REAL_MIN_LENGTH ?> caracteres e a de disfarce, pelo menos <?= KEEPASS_UNLOCK_DECOY_MIN_LENGTH ?>. A troca bloqueia as sessões abertas da ferramenta.</p>
                <div class="keepass-grid">
                    <label class="form-field">
                        <span>Senha real</span>
                        <input type="password" name="real_password" autocomplete="new-password" minlength="<?= KEEPASS_UNLOCK_REAL_MIN_LENGTH ?>" required>
                    </label>
                    <label class="form-field">
                        <span>Confirmar senha real</span>
                        <input type="password" name="real_confirmation" autocomplete="new-password" minlength="<?= KEEPASS_UNLOCK_REAL_MIN_LENGTH ?>" required>
                    </label>
                    <label class="form-field">
                        <span>Senha de disfarce</span>
                        <input type="password" name="decoy_password" autocomplete="new-password" minlength="<?= KEEPASS_UNLOCK_DECOY_MIN_LENGTH ?>" required>
                    </label>
                    <label class="form-field">
                        <span>Confirmar senha de disfarce</span>
                        <input type="password" name="decoy_confirmation" autocomplete="new-password" minlength="<?= KEEPASS_UNLOCK_DECOY_MIN_LENGTH ?>" required>
                    </label>
                </div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" class="primary-button" form="keepass-configure-form" data-portal-pending="Salvando senhas…">Salvar senhas</button>
        </footer>
    </dialog>
<?php }, fragment: true);
