<?php

declare(strict_types=1);

?>
<div class="header-tools" id="portal-update" data-portal-fragment="portal-update">
    <a class="updates-link updates-link--<?= $escape($headerUpdate['kind']) ?>" href="<?= $escape($sectionUrl('git')) ?>"
       aria-label="<?= $escape($headerUpdate['label'] . ' · Atualização do sistema') ?>" title="<?= $escape($headerUpdate['label']) ?>"
       data-update-indicator data-update-state="<?= $escape($headerUpdate['kind']) ?>"<?= ($updateChecked ?? false) ? ' data-update-checked' : '' ?><?= $isGit ? ' aria-current="page"' : '' ?>>
        <?= $icon('update') ?>
    </a>
</div>
