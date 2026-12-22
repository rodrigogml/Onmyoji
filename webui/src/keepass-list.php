<?php declare(strict_types=1); ?>

<?php $renderContentPanel('keepass-list', 'safe', 'Cofres cadastrados', static function () use (
    $keepassRevision, $keepassState, $keepassProfile, $executables, $profiles, $renderCatalogTable,
    $keepassProfileId, $keepassUrl, $keepassHidden, $keepassTestButton, $escape, $icon
): void { ?>
    <?php if ($keepassRevision === '') : ?>
        <p class="keepass-notice keepass-warning" role="alert"><?= $escape($keepassState['error'] ?? 'O catálogo KeePass está indisponível.') ?></p>
    <?php else : ?>
        <?php if ($keepassProfile !== '') : ?>
            <p class="keepass-notice keepass-warning" role="status">Este perfil de cofre não está mais cadastrado.</p>
        <?php endif; ?>
        <?php if ($executables === []) : ?>
            <p class="keepass-notice keepass-warning" role="status">Instale o KeePassXC e disponibilize o keepassxc-cli para a conta do painel antes de criar ou associar cofres.</p>
        <?php endif; ?>
        <?php if ($profiles === []) : ?>
            <p class="keepass-notice">Nenhum cofre cadastrado.</p>
        <?php else : ?>
            <?php
            $rows = array_map(static fn (array $profile): array => [
                'id' => 'keepass-row-' . $profile['name'], 'label' => $profile['name'],
            ], $profiles);
            $renderCatalogTable('keepass-title', 'Perfil', $rows, static function (array $row) use (
                $keepassProfileId, $keepassUrl, $keepassHidden, $keepassTestButton, $escape, $icon
            ): void {
                $name = $row['label'];
                $profileId = $keepassProfileId($name);
                ?>
                <form method="post" action="<?= $escape($keepassUrl) ?>" data-portal-form>
                    <?php $keepassHidden('test', $name); ?>
                    <?php $keepassTestButton($name, compact: true); ?>
                </form>
                <button class="primary-button secondary-button catalog-icon-button" id="<?= $escape($profileId . '-edit-open') ?>"
                        type="button" aria-haspopup="dialog" aria-controls="<?= $escape($profileId . '-edit') ?>"
                        data-portal-show-dialog="<?= $escape($profileId . '-edit') ?>" data-keepass-edit
                        title="Editar perfil" aria-label="<?= $escape('Editar perfil ' . $name) ?>"><?= $icon('edit') ?></button>
                <button class="primary-button catalog-icon-button danger-button" id="<?= $escape($profileId . '-remove-open') ?>"
                        type="button" aria-haspopup="dialog" aria-controls="<?= $escape($profileId . '-remove') ?>"
                        data-portal-show-dialog="<?= $escape($profileId . '-remove') ?>" data-keepass-remove
                        title="Excluir perfil" aria-label="<?= $escape('Excluir perfil ' . $name) ?>"><?= $icon('delete') ?></button>
            <?php }); ?>
        <?php endif; ?>
    <?php endif; ?>
    <?php if ($keepassRevision !== '' && $executables !== []) : ?>
        <footer class="form-footer catalog-footer">
            <button class="primary-button secondary-button" id="keepass-associate" type="button" aria-haspopup="dialog"
                    aria-controls="keepass-associate-dialog" data-portal-show-dialog="keepass-associate-dialog">Associar KDBX</button>
            <button class="primary-button" id="keepass-create" type="button" aria-haspopup="dialog"
                    aria-controls="keepass-create-dialog" data-portal-show-dialog="keepass-create-dialog">Novo cofre</button>
        </footer>
    <?php endif; ?>
<?php }, classes: 'catalog-panel', headingId: 'keepass-title'); ?>

<?php if ($executables !== []) : ?>
    <?php $keepassRegistration('keepass-create-dialog', 'local'); ?>
    <?php $keepassRegistration('keepass-associate-dialog', 'existing'); ?>
<?php endif; ?>

<?php if ($internalVaults !== []) : ?>
    <?php $renderContentPanel('keepass-internal', 'file', 'Cofres locais sem perfil', static function () use (
        $internalVaults, $executables, $renderCatalogTable, $escape
    ): void {
        $rows = array_map(static fn (array $vault): array => [
            'id' => 'keepass-internal-' . substr(hash('sha256', $vault['name']), 0, 16),
            'label' => $vault['name'],
            'recreatable' => $vault['recreatable'],
        ], $internalVaults);
        $renderActions = $executables === [] ? null : static function (array $row) use ($escape): void {
            $vaultId = $row['id'];
            ?>
            <button class="primary-button secondary-button" type="button" id="<?= $escape($vaultId . '-associate-open') ?>"
                    aria-haspopup="dialog" aria-controls="<?= $escape($vaultId . '-associate') ?>"
                    data-portal-show-dialog="<?= $escape($vaultId . '-associate') ?>">Associar</button>
            <?php if ($row['recreatable']) : ?>
                <button class="primary-button danger-button" type="button" id="<?= $escape($vaultId . '-recreate-open') ?>"
                        aria-haspopup="dialog" aria-controls="<?= $escape($vaultId . '-recreate') ?>"
                        data-portal-show-dialog="<?= $escape($vaultId . '-recreate') ?>">Recriar</button>
            <?php endif; ?>
        <?php };
        $renderCatalogTable('keepass-internal-title', 'Cofre', $rows, $renderActions);
    }, classes: 'catalog-panel'); ?>
<?php endif; ?>

<?php foreach ($profiles as $profile) : ?>
    <?php
    $name = $profile['name'];
    $profileId = $keepassProfileId($name);
    $editDialogId = $profileId . '-edit';
    $editFormId = $editDialogId . '-form';
    $testFormId = $editDialogId . '-test-form';
    $profileUrl = $keepassUrl . '&profile=' . rawurlencode($name);
    ?>
    <dialog class="keepass-dialog" id="<?= $escape($editDialogId) ?>" data-portal-dialog aria-labelledby="<?= $escape($editDialogId . '-title') ?>">
        <?php $renderPanelHeading($editDialogId . '-title', 'edit', 'Editar perfil ' . $name); ?>
        <div class="portal-dialog-body">
            <form class="form-fields keepass-fields" id="<?= $escape($editFormId) ?>" method="post"
                  action="<?= $escape($keepassUrl) ?>" data-portal-form data-portal-refresh-dialog>
                <?php $keepassHidden('update', $name); ?>
                <?php $keepassProfileFields($profile); ?>
                <a href="<?= $escape($profileUrl) ?>" data-keepass-auth-link>Autenticação e senha</a>
            </form>
            <form id="<?= $escape($testFormId) ?>" method="post" action="<?= $escape($keepassUrl) ?>"
                  hidden data-portal-form data-portal-refresh-dialog>
                <?php $keepassHidden('test', $name); ?>
            </form>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Cancelar</button>
            <?php $keepassTestButton($name, formId: $testFormId); ?>
            <button class="primary-button" type="submit" form="<?= $escape($editFormId) ?>"
                    data-portal-pending="Salvando perfil…">Salvar</button>
        </footer>
    </dialog>
    <?php
    $keepassDialog($profileId . '-remove', 'Excluir perfil', 'Excluir perfil', 'Excluindo perfil…', static function () use (
        $keepassHidden, $name, $escape
    ): void {
        $keepassHidden('remove', $name); ?>
        <p>O perfil <strong><?= $escape($name) ?></strong> deixará de estar disponível para suas integrações. O arquivo KDBX será preservado.</p>
        <label class="form-field">
            <span>Digite REMOVER para confirmar</span>
            <input type="text" name="confirm" required pattern="REMOVER" maxlength="7" autocomplete="off" spellcheck="false">
        </label>
    <?php }, true); ?>
<?php endforeach; ?>

<?php if ($executables !== []) : ?>
    <?php foreach ($internalVaults as $vault) : ?>
        <?php
        $vaultId = 'keepass-internal-' . substr(hash('sha256', $vault['name']), 0, 16);
        $keepassRegistration($vaultId . '-associate', 'existing', $vault);
        if ($vault['recreatable']) {
            $keepassRegistration($vaultId . '-recreate', 'recreate', $vault);
        }
        ?>
    <?php endforeach; ?>
<?php endif; ?>
