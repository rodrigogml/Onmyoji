<?php

declare(strict_types=1);

$accessUrl = $sectionUrl('keepass-access');
$unlocked = array_key_exists('catalog', $keepassAccessState ?? []);
$catalog = $keepassAccessState['catalog'] ?? null;
$configured = $keepassAccessState['configured'] ?? false;
$renderContentPanel('keepass-access-panel', 'safe', $unlocked ? 'Selecionar cofre' : 'Desbloquear cofre', static function () use (
    $unlocked, $catalog, $configured, $keepassAccessError, $accessUrl, $csrf, $escape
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
            <label class="form-field">
                <span>Senha de acesso</span>
                <input type="password" name="password" autocomplete="new-password" maxlength="128" required>
            </label>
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
        <form id="keepass-lock-form" method="post" action="<?= $escape($accessUrl) ?>" data-portal-form>
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="">
            <input type="hidden" name="action" value="keepass-access:lock">
        </form>
        <footer class="form-footer">
            <button type="submit" class="primary-button secondary-button" form="keepass-lock-form">Bloquear</button>
            <?php if (!empty($catalog['profiles'])) : ?>
                <button type="submit" class="primary-button" form="keepass-open-form"
                        data-portal-pending="Acessando o cofre…">Abrir cofre</button>
            <?php endif; ?>
        </footer>
    <?php endif; ?>
<?php }, fragment: true);
