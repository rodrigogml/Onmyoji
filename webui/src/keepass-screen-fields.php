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
