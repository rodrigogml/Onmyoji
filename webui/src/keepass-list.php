<?php declare(strict_types=1); ?>

<section class="panel" id="keepass-list" aria-labelledby="keepass-title">
    <header class="panel-header">
        <?= $icon('vault') ?>
        <h2 id="keepass-title">Cofres cadastrados</h2>
    </header>
    <?php if ($keepassRevision === '') : ?>
        <p class="keepass-notice keepass-warning" role="alert"><?= $escape($keepassState['error'] ?? 'O catálogo KeePass está indisponível.') ?></p>
    <?php else : ?>
        <?php if ($keepassProfile !== '') : ?>
            <p class="keepass-notice keepass-warning" role="status">Este perfil de cofre não está mais cadastrado.</p>
        <?php endif; ?>
        <?php if ($executables === []) : ?>
            <p class="keepass-notice keepass-warning" role="status">Configure o KeePassXC no setup de terminal para criar ou associar cofres.</p>
        <?php endif; ?>
        <?php if ($profiles === []) : ?>
            <p class="keepass-notice">Nenhum cofre cadastrado.</p>
        <?php else : ?>
            <table class="catalog-table" aria-labelledby="keepass-title">
                <thead>
                    <tr><th scope="col">Perfil</th><th scope="col">Ações</th></tr>
                </thead>
                <tbody>
                    <?php foreach ($profiles as $profile) : ?>
                        <?php
                        $name = $profile['name'];
                        $profileId = $keepassProfileId($name);
                        $profileUrl = $keepassUrl . '&profile=' . rawurlencode($name);
                        ?>
                        <tr data-keepass-row="<?= $escape($name) ?>">
                            <th scope="row"><?= $escape($name) ?></th>
                            <td>
                                <div class="catalog-row-actions">
                                    <form method="post" action="<?= $escape($keepassUrl) ?>" data-portal-form>
                                        <?php $keepassHidden('test', $name); ?>
                                        <?php $keepassTestButton($name, compact: true); ?>
                                    </form>
                                    <a class="primary-button secondary-button catalog-icon-button" href="<?= $escape($profileUrl) ?>"
                                       data-keepass-edit title="Editar perfil" aria-label="<?= $escape('Editar perfil ' . $name) ?>"><?= $icon('edit') ?></a>
                                    <button class="primary-button catalog-icon-button danger-button" id="<?= $escape($profileId . '-remove-open') ?>"
                                            type="button" aria-haspopup="dialog" aria-controls="<?= $escape($profileId . '-remove') ?>"
                                            data-portal-show-dialog="<?= $escape($profileId . '-remove') ?>" data-keepass-remove
                                            title="Excluir perfil" aria-label="<?= $escape('Excluir perfil ' . $name) ?>"><?= $icon('delete') ?></button>
                                </div>
                            </td>
                        </tr>
                    <?php endforeach; ?>
                </tbody>
            </table>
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
        <table class="catalog-table" aria-labelledby="keepass-internal-title">
            <thead>
                <tr><th scope="col">Cofre</th><th scope="col">Ações</th></tr>
            </thead>
            <tbody>
                <?php foreach ($internalVaults as $vault) : ?>
                    <?php $vaultId = 'keepass-internal-' . substr(hash('sha256', $vault['name']), 0, 16); ?>
                    <tr>
                        <th scope="row"><?= $escape($vault['name']) ?></th>
                        <td>
                            <?php if ($executables !== []) : ?>
                                <div class="catalog-row-actions keepass-recovery-actions">
                                    <button class="primary-button secondary-button" type="button" id="<?= $escape($vaultId . '-associate-open') ?>"
                                            aria-haspopup="dialog" aria-controls="<?= $escape($vaultId . '-associate') ?>"
                                            data-portal-show-dialog="<?= $escape($vaultId . '-associate') ?>">Associar</button>
                                    <?php if ($vault['recreatable']) : ?>
                                        <button class="primary-button danger-button" type="button" id="<?= $escape($vaultId . '-recreate-open') ?>"
                                                aria-haspopup="dialog" aria-controls="<?= $escape($vaultId . '-recreate') ?>"
                                                data-portal-show-dialog="<?= $escape($vaultId . '-recreate') ?>">Recriar</button>
                                    <?php endif; ?>
                                </div>
                            <?php endif; ?>
                        </td>
                    </tr>
                <?php endforeach; ?>
            </tbody>
        </table>
    </section>
<?php endif; ?>

<?php foreach ($profiles as $profile) : ?>
    <?php
    $name = $profile['name'];
    $keepassDialog($keepassProfileId($name) . '-remove', 'Excluir perfil', 'Excluir perfil', 'Excluindo perfil…', static function () use (
        $keepassHidden, $name, $escape
    ): void {
        $keepassHidden('remove', $name); ?>
        <p>O perfil <strong><?= $escape($name) ?></strong> deixará de estar disponível para suas integrações. O arquivo KDBX será preservado.</p>
        <label class="keepass-field">
            <span>Digite REMOVER para confirmar</span>
            <input name="confirm" required pattern="REMOVER" maxlength="7" autocomplete="off" spellcheck="false">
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
