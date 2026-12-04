<?php

declare(strict_types=1);

$keepassRevision = $keepassState['revision'] ?? '';
$keepassUrl = $sectionUrl('keepass');
$executables = $keepassState['executables'] ?? [];
$profiles = $keepassState['profiles'] ?? [];
$internalVaults = $keepassState['internal_vaults'] ?? [];
$isWindows = ($keepassState['platform'] ?? null) === 'windows';
$targetPrefix = $keepassState['windows_target_prefix'] ?? '';
$selectedProfile = null;
foreach ($profiles as $profile) {
    if ($profile['name'] === $keepassProfile) {
        $selectedProfile = $profile;
        break;
    }
}
$keepassFormUrl = $selectedProfile === null ? $keepassUrl : $returnToSection;
$keepassProfileId = static fn (string $name): string => 'keepass-profile-' . substr(hash('sha256', $name), 0, 16);

$keepassHidden = static function (string $action, ?string $name = null) use ($csrf, $keepassRevision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($keepassRevision) ?>">
    <input type="hidden" name="action" value="keepass:<?= $escape($action) ?>">
    <?php if ($name !== null) : ?>
        <input type="hidden" name="name" value="<?= $escape($name) ?>">
    <?php endif; ?>
<?php };

$keepassExecutable = static function (?string $current = null) use ($executables, $escape): void { ?>
    <label class="form-field">
        <span>Executável KeePassXC</span>
        <select name="executable">
            <?php if ($current !== null) : ?>
                <option value="current">Manter <?= $escape($current) ?></option>
            <?php else : ?>
                <option value="">Detecção automática</option>
            <?php endif; ?>
            <?php foreach ($executables as $executable) : ?>
                <option value="<?= $escape($executable['id']) ?>"><?= $escape($executable['label']) ?></option>
            <?php endforeach; ?>
        </select>
    </label>
<?php };

$keepassRoots = static function (array $roots = []) use ($escape): void { ?>
    <label class="form-field">
        <span>Raízes permitidas</span>
        <input type="text" name="roots" value="<?= $escape(implode('; ', $roots)) ?>" maxlength="4096" autocomplete="off" spellcheck="false">
        <small>Separe as raízes com ponto e vírgula. Em branco, permite todas.</small>
    </label>
<?php };

$keepassTarget = static function (string $target = '') use ($isWindows, $targetPrefix, $escape): void {
    if (!$isWindows) {
        return;
    } ?>
    <label class="form-field">
        <span>Destino da credencial</span>
        <input type="text" name="windows_target" value="<?= $escape($target) ?>" placeholder="<?= $escape($targetPrefix . 'nome-do-perfil') ?>"
               maxlength="512" autocomplete="off" spellcheck="false">
        <small>Em branco, usa o destino padrão da instância.</small>
    </label>
<?php };

$keepassPassword = static function (bool $confirmation = false): void { ?>
    <label class="form-field">
        <span>Senha mestra</span>
        <input type="password" name="password" autocomplete="new-password" required maxlength="4096">
    </label>
    <?php if ($confirmation) : ?>
        <label class="form-field">
            <span>Confirmar senha</span>
            <input type="password" name="password_confirmation" autocomplete="new-password" required maxlength="4096">
        </label>
    <?php endif; ?>
<?php };

$keepassProfileFields = static function (array $profile) use ($escape, $keepassExecutable, $keepassRoots): void { ?>
    <?php if ($profile['shared_vault']) : ?>
        <p class="keepass-warning">Alterar o arquivo ou o executável afeta os outros perfis que compartilham este cofre.</p>
    <?php endif; ?>
    <div class="keepass-grid keepass-connection-grid">
        <label class="form-field">
            <span>Caminho do arquivo KDBX</span>
            <input type="text" name="database" value="<?= $escape($profile['database']) ?>" maxlength="4096" autocomplete="off" spellcheck="false">
        </label>
        <?php $keepassExecutable($profile['executable']); ?>
    </div>
    <?php $keepassRoots($profile['roots']); ?>
<?php };

$keepassDialog = static function (
    string $id, string $title, string $submit, string $pending, callable $fields, bool $danger = false
) use ($keepassFormUrl, $escape, $renderPanelHeading): void { ?>
    <dialog class="keepass-dialog" id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>">
        <?php $renderPanelHeading($id . '-title', $danger ? 'alert' : 'safe', $title); ?>
        <div class="portal-dialog-body">
            <form class="form-fields keepass-fields" id="<?= $escape($id . '-form') ?>" method="post"
                  action="<?= $escape($keepassFormUrl) ?>" autocomplete="off" data-portal-form data-portal-refresh-dialog>
                <?php $fields(); ?>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog<?= $danger ? ' autofocus' : '' ?>>Cancelar</button>
            <button class="primary-button<?= $danger ? ' danger-button' : '' ?>" type="submit" form="<?= $escape($id . '-form') ?>"
                    data-portal-pending="<?= $escape($pending) ?>"><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$keepassFileName = static function (string $database) use ($root, $isWindows): string {
    $path = str_replace('\\', '/', $database);
    $base = rtrim(str_replace('\\', '/', $root), '/') . '/';
    $inInstance = $isWindows ? strncasecmp($path, $base, strlen($base)) === 0 : str_starts_with($path, $base);
    return $inInstance ? substr($path, strlen($base)) : $path;
};

$keepassTestButton = static function (string $name, bool $compact = false, ?string $formId = null) use ($keepassProfileId, $escape, $icon): void { ?>
    <button class="primary-button secondary-button<?= $compact ? ' catalog-icon-button' : '' ?>"
            id="<?= $escape(($formId ?? $keepassProfileId($name)) . '-test') ?>" type="submit"<?= $formId === null ? '' : ' form="' . $escape($formId) . '"' ?>
            data-keepass-test data-portal-busy-button title="Testar acesso" aria-label="<?= $escape('Testar acesso a ' . $name) ?>">
        <?php if ($compact) : ?>
            <span><?= $icon('test') ?></span>
            <span data-portal-busy-label aria-hidden="true"></span>
        <?php else : ?>
            <span>Testar acesso</span>
            <span data-portal-busy-label role="status">Testando…</span>
        <?php endif; ?>
    </button>
<?php };

$keepassRegistration = static function (string $id, string $mode, ?array $internal = null) use (
    $keepassDialog, $keepassHidden, $keepassExecutable, $keepassRoots, $keepassTarget,
    $keepassPassword, $keepassState, $keepassFileName, $escape
): void {
    [$title, $submit] = match ($mode) {
        'local' => ['Novo cofre KeePass', 'Criar cofre'],
        'recreate' => ['Recriar cofre local', 'Recriar cofre'],
        default => ['Associar KDBX', 'Associar cofre'],
    };
    $keepassDialog($id, $title, $submit, 'Configurando cofre…', static function () use (
        $mode, $internal, $keepassHidden, $keepassExecutable, $keepassRoots,
        $keepassTarget, $keepassPassword, $keepassState, $keepassFileName, $escape
    ): void {
        $keepassHidden('create', $internal['name'] ?? null); ?>
        <input type="hidden" name="mode" value="<?= $escape($mode) ?>">
        <?php if ($internal !== null) : ?>
            <p class="keepass-file-note"><strong><?= $escape($internal['name']) ?></strong>
                <span><?= $escape($keepassFileName($internal['database'])) ?></span></p>
        <?php else : ?>
            <label class="form-field">
                <span>Nome do perfil</span>
                <input type="text" name="name" value="<?= $escape($keepassState['suggested_name'] ?? '') ?>" maxlength="<?= $mode === 'local' ? '200' : '1024' ?>"
                       pattern="[A-Za-z0-9_\-]+" autocomplete="off" spellcheck="false" required>
                <small>Letras sem acento, números, hífen e sublinhado.</small>
            </label>
        <?php endif; ?>
        <?php if ($mode === 'existing' && $internal === null) : ?>
            <label class="form-field">
                <span>Caminho do arquivo KDBX</span>
                <input type="text" name="database" required maxlength="4096" autocomplete="off" spellcheck="false">
                <small>Indique o caminho do arquivo no servidor Onmyōji.</small>
            </label>
        <?php elseif ($mode === 'local') : ?>
            <p class="keepass-hint">O arquivo será criado na pasta de cofres da instância.</p>
        <?php endif; ?>
        <?php if ($mode === 'recreate') : ?>
            <p class="keepass-warning">O novo cofre ficará vazio. As entradas do arquivo atual serão apagadas.</p>
            <input type="hidden" name="file_revision" value="<?= $escape($internal['revision']) ?>">
            <label class="form-field">
                <span>Digite RECRIAR para confirmar</span>
                <input type="text" name="confirm" required pattern="RECRIAR" maxlength="7" autocomplete="off" spellcheck="false">
            </label>
        <?php endif; ?>
        <div class="keepass-grid<?= $mode === 'existing' ? ' keepass-grid-single' : '' ?>">
            <?php $keepassPassword($mode !== 'existing'); ?>
        </div>
        <details class="keepass-options" id="<?= $escape($id . '-options') ?>">
            <summary>Opções avançadas</summary>
            <div class="keepass-option-fields">
                <?php $keepassExecutable(); ?>
                <?php $keepassRoots(); ?>
                <?php $keepassTarget(); ?>
            </div>
        </details>
    <?php }, $mode === 'recreate');
};

$keepassAuthLabel = static fn (?string $mode): string => match ($mode) {
    'windows_credential_manager' => 'Windows Credential Manager',
    'protected_file' => 'Arquivo local protegido',
    'command' => 'Secret Service',
    default => 'Pendente',
};
?>

<div class="keepass-catalog" id="keepass-profiles" data-portal-fragment="keepass-profiles" data-keepass-profile="<?= $escape($keepassProfile) ?>">
    <?php if ($selectedProfile !== null) : ?>
        <?php require __DIR__ . '/keepass-profile.php'; ?>
    <?php else : ?>
        <?php require __DIR__ . '/keepass-list.php'; ?>
    <?php endif; ?>
</div>
