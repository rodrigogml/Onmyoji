<?php

declare(strict_types=1);

// O campo fica fora dos dados nativos do formulário. O portal o envia e limpa no mesmo evento.
$renderKeepassSecret = static function (string $field, string $label, ?int $minimum = null) use ($escape): void { ?>
    <label class="form-field">
        <span><?= $escape($label) ?></span>
        <input type="text" id="keepass-screen-<?= $escape($field) ?>" data-portal-secret="<?= $escape($field) ?>"
               autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"
               <?= $minimum === null ? '' : 'minlength="' . $minimum . '"' ?> required hidden>
    </label>
<?php };

$renderKeepassSettingsLock = static function () use ($sectionUrl, $csrf, $escape): void { ?>
    <form method="post" action="<?= $escape($sectionUrl('keepass')) ?>" data-portal-form>
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="">
        <input type="hidden" name="action" value="keepass-settings:lock">
        <button type="submit" class="primary-button secondary-button">Bloquear</button>
    </form>
<?php };
