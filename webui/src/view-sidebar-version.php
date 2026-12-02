<?php

declare(strict_types=1);

?>
<div class="sidebar-version" id="portal-sidebar-version" data-portal-fragment="portal-sidebar-version">
    <?php if ($version !== '') : ?>
        <span title="Versão instalada">v<?= $escape($version) ?></span>
    <?php endif; ?>
</div>
