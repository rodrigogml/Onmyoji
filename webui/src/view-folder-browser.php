<?php
declare(strict_types=1);
?>
<dialog id="projects-workspace-dialog" data-portal-dialog data-projects-workspace-dialog aria-labelledby="projects-workspace-title">
    <header class="panel-header">
        <?= $icon('folder') ?>
        <h2 id="projects-workspace-title">Escolher pasta do servidor</h2>
    </header>
    <div class="projects-browser-tools">
        <button type="button" class="primary-button secondary-button" data-projects-browser-roots autofocus>Raízes</button>
        <button type="button" class="primary-button secondary-button" data-projects-browser-parent disabled>Subir um nível</button>
        <div class="projects-browser-location">
            <p class="projects-browser-name" data-projects-browser-name></p>
            <p class="projects-browser-path" data-projects-browser-path></p>
        </div>
    </div>
    <div class="portal-dialog-body projects-browser-body">
        <p class="portal-progress" data-projects-browser-loading role="status" hidden>Consultando pastas…</p>
        <p class="projects-status" data-projects-browser-status role="status"></p>
        <ul class="projects-browser-list" data-projects-browser-list aria-label="Pastas do servidor"></ul>
        <button class="primary-button secondary-button" type="button" data-projects-browser-more hidden>Mais pastas</button>
    </div>
    <form class="form-footer" method="dialog">
        <button type="submit" class="primary-button secondary-button" value="cancel">Cancelar</button>
        <button type="button" class="primary-button" data-projects-browser-confirm disabled>Escolher esta pasta</button>
    </form>
    <template data-projects-browser-entry>
        <li>
            <button type="button" class="projects-browser-entry">
                <?= $icon('folder') ?><span></span><?= $icon('arrow-right') ?>
            </button>
        </li>
    </template>
</dialog>
