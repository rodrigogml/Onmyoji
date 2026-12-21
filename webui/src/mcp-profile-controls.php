<?php

declare(strict_types=1);

$fields = static function (string $action, ?string $name = null) use ($escape, $csrf, $section, $catalogRevision): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="action" value="<?= $escape($section . ':' . $action) ?>">
    <input type="hidden" name="revision" value="<?= $escape($catalogRevision) ?>">
    <?php if ($name !== null) : ?><input type="hidden" name="name" value="<?= $escape($name) ?>"><?php endif; ?>
<?php };

$iconButton = static function (string $symbol, string $label, string $id, ?string $dialog = null) use ($escape, $icon): void { ?>
    <button class="primary-button catalog-icon-button <?= $symbol === 'delete' ? 'danger-button' : 'secondary-button' ?>"
            id="<?= $escape($id) ?>" type="<?= $dialog === null ? 'submit' : 'button' ?>"
            aria-label="<?= $escape($label) ?>" title="<?= $escape($label) ?>"
            <?php if ($dialog !== null) : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"
            <?php else : ?>data-portal-busy-button<?php endif; ?>><?= $icon($symbol) ?></button>
<?php };

$dialog = static function (string $id, string $title, string $submit, string $pending, callable $renderFields,
    string $mode = 'editor', ?string $url = null) use ($escape, $catalogUrl, $catalogFallback, $section): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog data-portal-fit-viewport aria-labelledby="<?= $escape($id . '-title') ?>"
            data-portal-fallback-focus="<?= $escape($mode === 'install' ? $section . '-install-button' : $catalogFallback) ?>">
        <header class="panel-header"><h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2></header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" method="post" action="<?= $escape($url ?? $catalogUrl) ?>" autocomplete="off"
                  data-portal-form data-portal-refresh-dialog data-portal-pending="<?= $escape($pending) ?>"
                  <?= !in_array($mode, ['remove', 'install', 'apply'], true) ? 'data-portal-guard-unsaved' : '' ?> <?= $mode === 'editor' ? 'data-mcp-profile-editor' : '' ?>>
                <div class="form-fields"><?php $renderFields(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $mode === 'remove' ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$renderRoots = static function (string $field, string $label, array $roots, string $hint, bool $required = false) use ($escape): void { ?>
    <label class="form-field"><span><?= $escape($label) ?></span>
        <textarea name="<?= $escape($field) ?>" rows="3" maxlength="4096"<?= $required ? ' required' : '' ?>><?= $escape(implode("\n", $roots)) ?></textarea>
        <small class="form-field-hint"><?= $escape($hint) ?></small>
    </label>
<?php };

$activationSwitch = static function (string $name, bool $enabled) use ($section, $catalogUrl, $fields, $escape): void { ?>
    <form method="post" action="<?= $escape($catalogUrl) ?>" data-portal-form data-portal-pending="Atualizando perfil…">
        <?php $fields($enabled ? 'disable' : 'enable', $name); ?>
        <button id="<?= $escape($section . '-active-' . $name) ?>" class="primary-button secondary-button catalog-icon-button activation-switch"
                type="submit" role="switch" aria-checked="<?= $enabled ? 'true' : 'false' ?>"
                aria-label="<?= $escape('Ativação do perfil ' . $name) ?>" title="<?= $enabled ? 'Inativar perfil' : 'Ativar perfil' ?>"
                data-portal-busy-button><span class="activation-switch-icon" aria-hidden="true"></span></button>
    </form>
<?php };
