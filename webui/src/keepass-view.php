<?php

declare(strict_types=1);

$keepassRevision = $keepassState['revision'] ?? '';
$keepassUrl = $sectionUrl('keepass');
$executables = $keepassState['executables'] ?? [];
$profiles = $keepassState['profiles'] ?? [];
$internalVaults = $keepassState['internal_vaults'] ?? [];
$isWindows = ($keepassState['platform'] ?? null) === 'windows';
$targetPrefix = $keepassState['windows_target_prefix'] ?? '';
$windowsTargetPlaceholder = $targetPrefix === '' ? 'Destino padrão da instância' : $targetPrefix . 'nome-do-perfil';

$keepassHidden = static function (string $action, ?string $name = null) use ($csrf, $keepassRevision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($keepassRevision) ?>">
    <input type="hidden" name="action" value="keepass:<?= $escape($action) ?>">
    <?php if ($name !== null) : ?>
        <input type="hidden" name="name" value="<?= $escape($name) ?>">
    <?php endif; ?>
<?php };

$keepassExecutable = static function (?string $current = null) use ($executables, $escape): void { ?>
    <label class="keepass-field">
        <span>Executável KeePassXC</span>
        <select name="executable">
            <?php if ($current !== null) : ?>
                <option value="current">Manter <?= $escape($current) ?></option>
            <?php else : ?>
                <option value="">Seleção automática</option>
            <?php endif; ?>
            <?php foreach ($executables as $executable) : ?>
                <option value="<?= $escape($executable['id']) ?>"><?= $escape($executable['label']) ?></option>
            <?php endforeach; ?>
        </select>
    </label>
<?php };

$keepassRoots = static function (array $roots = []) use ($escape): void { ?>
    <label class="keepass-field">
        <span>Raízes de entradas permitidas</span>
        <input name="roots" value="<?= $escape(implode('; ', $roots)) ?>" maxlength="4096" autocomplete="off" spellcheck="false">
        <small>Separe os caminhos com ponto e vírgula. Deixe em branco para permitir todas as raízes.</small>
    </label>
<?php };

$keepassTarget = static function (string $target = '') use ($isWindows, $windowsTargetPlaceholder, $escape): void {
    if (!$isWindows) {
        return;
    } ?>
    <label class="keepass-field">
        <span>Destino no Windows Credential Manager</span>
        <input name="windows_target" value="<?= $escape($target) ?>" placeholder="<?= $escape($windowsTargetPlaceholder) ?>"
               maxlength="512" autocomplete="off" spellcheck="false">
        <small>Deixe em branco para usar o destino padrão da instância.</small>
    </label>
<?php };

$keepassPassword = static function (bool $confirmation = false): void { ?>
    <label class="keepass-field">
        <span>Senha mestra</span>
        <input type="password" name="password" autocomplete="new-password" required maxlength="4096">
    </label>
    <?php if ($confirmation) : ?>
        <label class="keepass-field">
            <span>Repita a senha mestra</span>
            <input type="password" name="password_confirmation" autocomplete="new-password" required maxlength="4096">
        </label>
    <?php endif; ?>
<?php };

$keepassDialog = static function (
    string $id, string $title, string $submit, string $pending, callable $fields, bool $danger = false
) use ($keepassUrl, $escape, $icon): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>">
        <header class="panel-header">
            <?= $icon($danger ? 'alert' : 'vault') ?>
            <h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form class="form-fields keepass-fields" id="<?= $escape($id . '-form') ?>" method="post"
                  action="<?= $escape($keepassUrl) ?>" autocomplete="off" data-portal-form data-portal-refresh-dialog>
                <?php $fields(); ?>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button keepass-secondary" type="button" data-portal-close-dialog<?= $danger ? ' autofocus' : '' ?>>Cancelar</button>
            <button class="primary-button<?= $danger ? ' keepass-danger' : '' ?>" type="submit" form="<?= $escape($id . '-form') ?>"
                    data-portal-pending="<?= $escape($pending) ?>"><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$keepassRegistration = static function (string $id, string $mode, ?array $internal = null) use (
    $keepassDialog, $keepassHidden, $keepassExecutable, $keepassRoots, $keepassTarget, $keepassPassword, $keepassState, $escape
): void {
    $title = match ($mode) {
        'local' => 'Criar cofre local',
        'recreate' => 'Recriar cofre local',
        default => 'Associar KDBX existente',
    };
    $keepassDialog($id, $title, $title, 'Configurando cofre KeePass…', static function () use (
        $mode, $internal, $keepassHidden, $keepassExecutable, $keepassRoots, $keepassTarget, $keepassPassword, $keepassState, $escape
    ): void {
        $keepassHidden('create', $internal['name'] ?? null); ?>
        <input type="hidden" name="mode" value="<?= $escape($mode) ?>">
        <?php if ($internal !== null) : ?>
            <p><strong><?= $escape($internal['name']) ?></strong><br><?= $escape($internal['database']) ?></p>
        <?php else : ?>
            <label class="keepass-field">
                <span>Nome do perfil</span>
                <input name="name" value="<?= $escape($keepassState['suggested_name'] ?? '') ?>" maxlength="1024" pattern="[A-Za-z0-9_\-]+"
                       autocomplete="off" spellcheck="false" required>
                <small>Use letras de A a Z, números, hífen ou sublinhado.</small>
            </label>
        <?php endif; ?>
        <?php if ($mode === 'existing' && $internal === null) : ?>
            <label class="keepass-field">
                <span>Caminho do arquivo KDBX</span>
                <input name="database" required maxlength="4096" autocomplete="off" spellcheck="false">
                <small>Informe o caminho do cofre no servidor onde o Onmyōji está em execução.</small>
            </label>
        <?php endif; ?>
        <?php if ($mode === 'local') : ?>
            <p>O arquivo KDBX será criado na pasta de cofres da instância.</p>
        <?php endif; ?>
        <?php $keepassExecutable(); ?>
        <?php $keepassRoots(); ?>
        <?php $keepassTarget(); ?>
        <?php $keepassPassword($mode !== 'existing'); ?>
        <?php if ($mode === 'recreate') : ?>
            <input type="hidden" name="file_revision" value="<?= $escape($internal['revision']) ?>">
            <p class="keepass-warning">Recriar o cofre apaga as entradas do arquivo atual e cria um cofre vazio.</p>
            <label class="keepass-field">
                <span>Digite RECRIAR para confirmar</span>
                <input name="confirm" required pattern="RECRIAR" maxlength="7" autocomplete="off" spellcheck="false">
            </label>
        <?php endif; ?>
    <?php }, $mode === 'recreate');
};

$keepassAuthLabel = static fn (?string $mode): string => match ($mode) {
    'windows_credential_manager' => 'Windows Credential Manager',
    'protected_file' => 'Arquivo local protegido',
    'command' => 'Secret Service',
    default => 'Pendente',
};
?>

<div class="keepass-catalog" id="keepass-profiles" data-portal-fragment="keepass-profiles">
    <section class="panel" aria-labelledby="keepass-title">
        <header class="panel-header keepass-header">
            <?= $icon('vault') ?>
            <h2 id="keepass-title">Perfis de cofre</h2>
            <?php if ($keepassRevision !== '' && $executables !== []) : ?>
                <div class="keepass-actions">
                    <button class="primary-button keepass-secondary" id="keepass-associate" type="button" aria-haspopup="dialog"
                            data-portal-show-dialog="keepass-associate-dialog">Associar KDBX</button>
                    <button class="primary-button" id="keepass-create" type="button" aria-haspopup="dialog"
                            data-portal-show-dialog="keepass-create-dialog">Criar cofre local</button>
                </div>
            <?php endif; ?>
        </header>
        <?php if ($keepassRevision === '') : ?>
            <p class="keepass-notice" role="alert"><?= $escape($keepassState['error'] ?? 'O catálogo KeePass está indisponível.') ?></p>
        <?php else : ?>
            <?php if ($executables === []) : ?>
                <p class="keepass-notice" role="status">KeePassXC CLI indisponível. Use o menu KeePass do setup Python para instalar ou indicar o executável no servidor.</p>
            <?php endif; ?>
            <?php if ($profiles === []) : ?>
                <p class="keepass-notice">Nenhum perfil de cofre cadastrado.</p>
            <?php endif; ?>
            <?php foreach ($profiles as $profile) : ?>
                <?php $profileId = 'keepass-profile-' . substr(hash('sha256', $profile['name']), 0, 16); ?>
                <details class="keepass-profile" id="<?= $escape($profileId) ?>">
                    <summary><strong><?= $escape($profile['name']) ?></strong><span><?= $escape($profile['database'] ?: 'Caminho KDBX pendente') ?></span></summary>
                    <dl class="detail-list">
                        <div class="detail-row"><dt>Executável</dt><dd><?= $escape($profile['executable']) ?></dd></div>
                        <div class="detail-row"><dt>Autenticação</dt><dd><?= $escape($keepassAuthLabel($profile['auth_mode'])) ?></dd></div>
                        <div class="detail-row"><dt>Raízes permitidas</dt><dd><?= $escape($profile['roots'] === [] ? 'Todas' : implode('; ', $profile['roots'])) ?></dd></div>
                    </dl>
                    <div class="form-footer keepass-actions">
                        <?php foreach (['update' => 'Editar perfil', 'auth' => 'Autenticação', 'password' => 'Salvar senha mestra', 'remove' => 'Remover perfil'] as $action => $label) : ?>
                            <?php $dialogId = $profileId . '-' . $action; ?>
                            <button class="primary-button keepass-secondary" id="<?= $escape($dialogId . '-open') ?>" type="button"
                                    aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($dialogId) ?>"><?= $escape($label) ?></button>
                        <?php endforeach; ?>
                        <form method="post" action="<?= $escape($keepassUrl) ?>" data-portal-form data-portal-pending="Testando acesso ao cofre…">
                            <?php $keepassHidden('test', $profile['name']); ?>
                            <button class="primary-button" id="<?= $escape($profileId . '-test') ?>" type="submit">Testar acesso</button>
                        </form>
                    </div>
                </details>
            <?php endforeach; ?>
        <?php endif; ?>
    </section>

    <?php if ($executables !== []) : ?>
        <?php $keepassRegistration('keepass-create-dialog', 'local'); ?>
        <?php $keepassRegistration('keepass-associate-dialog', 'existing'); ?>
    <?php endif; ?>

    <?php if ($internalVaults !== []) : ?>
        <section class="panel" aria-labelledby="keepass-internal-title">
            <header class="panel-header">
                <?= $icon('file') ?>
                <h2 id="keepass-internal-title">Cofres locais sem perfil</h2>
            </header>
            <?php foreach ($internalVaults as $vault) : ?>
                <?php $vaultId = 'keepass-internal-' . substr(hash('sha256', $vault['name']), 0, 16); ?>
                <div class="keepass-internal">
                    <div><strong><?= $escape($vault['name']) ?></strong><span><?= $escape($vault['database']) ?></span></div>
                    <?php if ($executables !== []) : ?>
                        <div class="keepass-actions">
                            <button class="primary-button keepass-secondary" id="<?= $escape($vaultId . '-associate-open') ?>" type="button"
                                    aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($vaultId . '-associate') ?>">Associar</button>
                            <?php if ($vault['recreatable']) : ?>
                                <button class="primary-button keepass-secondary" id="<?= $escape($vaultId . '-recreate-open') ?>" type="button"
                                        aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($vaultId . '-recreate') ?>">Recriar</button>
                            <?php endif; ?>
                        </div>
                        <?php $keepassRegistration($vaultId . '-associate', 'existing', $vault); ?>
                        <?php if ($vault['recreatable']) : ?>
                            <?php $keepassRegistration($vaultId . '-recreate', 'recreate', $vault); ?>
                        <?php endif; ?>
                    <?php endif; ?>
                </div>
            <?php endforeach; ?>
        </section>
    <?php endif; ?>

    <?php foreach ($profiles as $profile) : ?>
        <?php
        $profileId = 'keepass-profile-' . substr(hash('sha256', $profile['name']), 0, 16);
        $name = $profile['name'];
        $keepassDialog($profileId . '-update', 'Editar perfil de cofre', 'Salvar perfil', 'Salvando perfil de cofre…', static function () use (
            $keepassHidden, $name, $profile, $escape, $keepassExecutable, $keepassRoots
        ): void {
            $keepassHidden('update', $name); ?>
            <p>Perfil <strong><?= $escape($name) ?></strong></p>
            <?php if ($profile['shared_vault']) : ?>
                <p class="keepass-warning">Alterar o arquivo ou o executável afeta os outros perfis que compartilham este cofre.</p>
            <?php endif; ?>
            <label class="keepass-field">
                <span>Caminho do arquivo KDBX</span>
                <input name="database" value="<?= $escape($profile['database']) ?>" maxlength="4096" autocomplete="off" spellcheck="false">
            </label>
            <?php $keepassExecutable($profile['executable']); ?>
            <?php $keepassRoots($profile['roots']); ?>
        <?php });

        $keepassDialog($profileId . '-auth', 'Configurar autenticação', 'Salvar autenticação', 'Configurando autenticação…', static function () use (
            $keepassHidden, $name, $profile, $escape, $keepassTarget, $isWindows
        ): void {
            $keepassHidden('auth', $name); ?>
            <p>Perfil <strong><?= $escape($name) ?></strong></p>
            <?php if ($isWindows) : ?>
                <?php $keepassTarget($profile['windows_target']); ?>
                <p>Após trocar o destino, salve a senha mestra no perfil para disponibilizá-la ao cofre.</p>
            <?php else : ?>
                <p>Use o arquivo protegido da instância para autenticar este perfil. Salve a senha mestra para ativar o novo destino.</p>
            <?php endif; ?>
        <?php });

        $keepassDialog($profileId . '-password', 'Salvar senha mestra', 'Salvar senha', 'Protegendo senha mestra…', static function () use (
            $keepassHidden, $name, $profile, $escape, $keepassPassword, $isWindows, $keepassAuthLabel
        ): void {
            $keepassHidden('password', $name); ?>
            <p>Perfil <strong><?= $escape($name) ?></strong></p>
            <?php if (!$isWindows && $profile['auth_mode'] === 'command') : ?>
                <label class="keepass-field">
                    <span>Armazenamento da senha</span>
                    <select name="provider">
                        <option value="current">Secret Service</option>
                        <option value="protected_file">Arquivo local protegido</option>
                    </select>
                </label>
            <?php else : ?>
                <input type="hidden" name="provider" value="current">
                <p><?= $escape($keepassAuthLabel($profile['auth_mode'])) ?></p>
            <?php endif; ?>
            <?php $keepassPassword(); ?>
        <?php });

        $keepassDialog($profileId . '-remove', 'Remover perfil de cofre', 'Remover perfil', 'Removendo perfil…', static function () use (
            $keepassHidden, $name, $escape
        ): void {
            $keepassHidden('remove', $name); ?>
            <p>Remover o perfil <strong><?= $escape($name) ?></strong>? As integrações que usam esse perfil precisarão de outra referência. O arquivo KDBX será preservado.</p>
            <label class="keepass-field">
                <span>Digite REMOVER para confirmar</span>
                <input name="confirm" required pattern="REMOVER" maxlength="7" autocomplete="off" spellcheck="false">
            </label>
        <?php }, true);
        ?>
    <?php endforeach; ?>
</div>
