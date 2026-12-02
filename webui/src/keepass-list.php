<?php declare(strict_types=1); ?>

<section class="panel" id="keepass-list" aria-labelledby="keepass-title">
    <header class="panel-header keepass-toolbar">
        <h2 id="keepass-title">Cofres cadastrados</h2>
        <?php if ($keepassRevision !== '' && $executables !== []) : ?>
            <div class="keepass-actions">
                <button class="keepass-button" id="keepass-associate" type="button" aria-haspopup="dialog"
                        data-portal-show-dialog="keepass-associate-dialog">Associar KDBX</button>
                <button class="primary-button" id="keepass-create" type="button" aria-haspopup="dialog"
                        data-portal-show-dialog="keepass-create-dialog">Novo cofre</button>
            </div>
        <?php endif; ?>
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
            <ul class="keepass-rows" role="list">
                <?php foreach ($profiles as $profile) : ?>
                    <?php
                    $name = $profile['name'];
                    $profileId = $keepassProfileId($name);
                    $profileUrl = $keepassUrl . '&profile=' . rawurlencode($name);
                    ?>
                    <li class="keepass-row" data-keepass-row="<?= $escape($name) ?>">
                        <div class="keepass-row-info">
                            <span class="keepass-row-icon"><?= $icon('vault') ?></span>
                            <div class="keepass-row-text">
                                <strong><?= $escape($name) ?></strong>
                                <span class="keepass-path" title="<?= $escape($profile['database']) ?>"><?= $escape($keepassFileName($profile['database']) ?: 'Arquivo KDBX pendente') ?></span>
                            </div>
                        </div>
                        <div class="keepass-actions">
                            <?php $keepassTest($name); ?>
                            <a class="keepass-button" href="<?= $escape($profileUrl) ?>" data-keepass-edit
                               aria-label="<?= $escape('Editar perfil ' . $name) ?>"><?= $icon('edit') ?>Editar</a>
                            <button class="keepass-button keepass-icon-button" id="<?= $escape($profileId . '-remove-open') ?>"
                                    type="button" aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($profileId . '-remove') ?>"
                                    data-keepass-remove aria-label="<?= $escape('Remover perfil ' . $name) ?>"
                                    title="Remover perfil"><?= $icon('delete') ?></button>
                        </div>
                    </li>
                <?php endforeach; ?>
            </ul>
        <?php endif; ?>
    <?php endif; ?>
</section>

<?php if ($executables !== []) : ?>
    <?php $keepassRegistration('keepass-create-dialog', 'local'); ?>
    <?php $keepassRegistration('keepass-associate-dialog', 'existing'); ?>
<?php endif; ?>

<?php if ($internalVaults !== []) : ?>
    <section class="panel" aria-labelledby="keepass-internal-title">
        <header class="panel-header keepass-toolbar">
            <h2 id="keepass-internal-title">Cofres locais sem perfil</h2>
        </header>
        <ul class="keepass-rows" role="list">
            <?php foreach ($internalVaults as $vault) : ?>
                <?php $vaultId = 'keepass-internal-' . substr(hash('sha256', $vault['name']), 0, 16); ?>
                <li class="keepass-row">
                    <div class="keepass-row-info">
                        <span class="keepass-row-icon"><?= $icon('file') ?></span>
                        <div class="keepass-row-text">
                            <strong><?= $escape($vault['name']) ?></strong>
                            <span class="keepass-path" title="<?= $escape($vault['database']) ?>"><?= $escape($keepassFileName($vault['database'])) ?></span>
                        </div>
                    </div>
                    <?php if ($executables !== []) : ?>
                        <div class="keepass-actions">
                            <button class="keepass-button" type="button" id="<?= $escape($vaultId . '-associate-open') ?>"
                                    aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($vaultId . '-associate') ?>">Associar</button>
                            <?php if ($vault['recreatable']) : ?>
                                <button class="keepass-button" type="button" id="<?= $escape($vaultId . '-recreate-open') ?>"
                                        aria-haspopup="dialog" data-portal-show-dialog="<?= $escape($vaultId . '-recreate') ?>">Recriar</button>
                            <?php endif; ?>
                        </div>
                    <?php endif; ?>
                </li>
            <?php endforeach; ?>
        </ul>
    </section>
<?php endif; ?>

<?php foreach ($profiles as $profile) : ?>
    <?php
    $name = $profile['name'];
    $keepassDialog($keepassProfileId($name) . '-remove', 'Remover perfil', 'Remover perfil', 'Removendo perfil…', static function () use (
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
