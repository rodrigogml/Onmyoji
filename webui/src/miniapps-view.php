<?php

declare(strict_types=1);

?>
<section class="panel" aria-labelledby="miniapps-publication-title">
    <header class="panel-header">
        <?= $icon('apps') ?>
        <h2 id="miniapps-publication-title">Mini Apps</h2>
    </header>
    <p class="cloudflare-help">Consulte e gerencie os aplicativos em <a href="<?= $escape($sectionUrl('apps')) ?>">Apps</a>.</p>
    <p class="cloudflare-help">A publicação e a configuração dos túneis ficam em <a href="<?= $escape($sectionUrl('tuneis')) ?>">Túneis</a>.</p>
</section>
