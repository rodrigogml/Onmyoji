<?php

declare(strict_types=1);

$renderChannelMediaField = static function (array $field) use ($escape): void {
    $kind = $field['kind'];
    $name = 'fields[' . $field['name'] . ']';
    if ($kind === 'switch') : ?>
        <label class="switch-field"><span><?= $escape($field['label']) ?></span>
            <input type="checkbox" role="switch" name="<?= $escape($name) ?>" value="1"<?= $field['value'] ? ' checked' : '' ?>>
        </label>
    <?php else : ?>
        <label class="form-field"><span><?= $escape($field['label']) ?></span>
            <?php if (in_array($kind, ['narration', 'profile', 'format'], true)) : ?>
                <select name="<?= $escape($name) ?>">
                    <?php foreach ($field['options'] as $option) :
                        $value = is_array($option) ? $option['value'] : $option;
                        $label = is_array($option) ? $option['label'] : ($option === '' ? 'Sem perfil' : $option); ?>
                        <option value="<?= $escape($value) ?>"<?= $value === $field['value'] ? ' selected' : '' ?>><?= $escape($label) ?></option>
                    <?php endforeach; ?>
                </select>
            <?php elseif ($field['bounds'] !== []) : ?>
                <input type="number" name="<?= $escape($name) ?>" value="<?= $escape((string) $field['value']) ?>"
                       min="<?= $escape((string) $field['bounds'][0]) ?>" max="<?= $escape((string) $field['bounds'][1]) ?>"
                       step="<?= $kind === 'number' ? '1' : 'any' ?>" required>
            <?php else : ?>
                <input type="text" name="<?= $escape($name) ?>" value="<?= $escape($field['value']) ?>" maxlength="500">
            <?php endif; ?>
        </label>
    <?php endif;
};
