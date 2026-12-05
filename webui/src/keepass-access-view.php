<?php

declare(strict_types=1);

if (($keepassGrant['selected'] ?? null) !== null) {
    require __DIR__ . '/keepass-vault-view.php';
    return;
}

$accessUrl = $sectionUrl('keepass-access');
$unlocked = $keepassGrant !== null && array_key_exists('catalog', $keepassAccessState ?? []);
$catalog = $keepassAccessState['catalog'] ?? null;
$configured = $keepassAccessState['configured'] ?? false;
$renderContentPanel('keepass-access-panel', 'safe', $unlocked ? 'Selecionar cofre' : 'Desbloquear cofre', static function () use (
    $unlocked, $catalog, $configured, $keepassGrant, $keepassAccessError, $accessUrl, $csrf, $escape, $renderKeepassSecret
): void { ?>
    <?php if (isset($keepassAccessError)) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($keepassAccessError) ?></p></div>
    <?php elseif (!$configured) : ?>
        <div class="form-fields">
            <p>Configure as senhas de acesso antes de abrir um cofre.</p>
        </div>
        <footer class="form-footer">
            <a class="primary-button" href="?menu=settings&amp;section=keepass">Configurar acesso</a>
        </footer>
    <?php elseif (!$unlocked) : ?>
        <form class="form-fields keepass-fields" id="keepass-unlock-form" method="post" action="<?= $escape($accessUrl) ?>"
              autocomplete="off" data-portal-form data-portal-refresh-dialog>
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="">
            <input type="hidden" name="action" value="keepass-access:unlock">
            <?php $renderKeepassSecret('password', 'Senha de acesso'); ?>
        </form>
        <footer class="form-footer">
            <button type="submit" class="primary-button" form="keepass-unlock-form"
                    data-portal-pending="Desbloqueando…">Desbloquear</button>
        </footer>
    <?php else : ?>
        <?php if ($catalog === null || $catalog['profiles'] === []) : ?>
            <div class="form-fields">
                <p><?= $catalog === null ? 'Falha ao carregar os perfis de cofre.' : 'Nenhum perfil de cofre cadastrado.' ?></p>
            </div>
        <?php else : ?>
            <form class="form-fields" id="keepass-open-form" method="post" action="<?= $escape($accessUrl) ?>" data-portal-form>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($catalog['revision']) ?>">
                <input type="hidden" name="grant" value="<?= $escape($keepassGrant['grant']) ?>">
                <input type="hidden" name="action" value="keepass-access:open">
                <label class="form-field">
                    <span>Perfil do cofre</span>
                    <select name="name" required>
                        <option value="">Selecione um perfil</option>
                        <?php foreach ($catalog['profiles'] as $name) : ?>
                            <option value="<?= $escape($name) ?>"><?= $escape($name) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
            </form>
        <?php endif; ?>
        <?php if (!empty($catalog['profiles'])) : ?>
            <footer class="form-footer">
                <button type="submit" class="primary-button" id="keepass-open-button" form="keepass-open-form" data-portal-busy-button>
                    <span>Abrir cofre</span>
                    <span data-portal-busy-label role="status">Abrindo…</span>
                </button>
            </footer>
        <?php endif; ?>
    <?php endif; ?>
<?php }, fragment: true);
