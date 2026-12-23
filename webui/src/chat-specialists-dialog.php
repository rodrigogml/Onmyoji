<?php
declare(strict_types=1);
?>
<dialog class="specialist-dialog" id="specialist-dialog" data-specialist-dialog aria-labelledby="specialist-heading">
    <header class="panel-header">
        <button type="button" class="chat-icon-button" data-specialist-back aria-label="Voltar" title="Voltar" hidden><?= $chatIcon('back') ?></button>
        <h2 id="specialist-heading" data-specialist-heading>Especialistas</h2>
        <button type="button" class="chat-icon-button" data-specialist-cancel aria-label="Cancelar" title="Cancelar"><?= $chatIcon('close') ?></button>
    </header>
    <div class="specialist-body" data-specialist-body>
        <section data-specialist-current hidden>
            <div class="specialist-bio" data-specialist-bio></div>
            <p data-specialist-current-work></p>
            <div class="specialist-actions">
                <button type="button" class="primary-button secondary-button" data-specialist-switch>Trocar especialista</button>
                <button type="button" class="primary-button secondary-button" data-specialist-switch-work>Escolher outro trabalho</button>
                <button type="button" class="primary-button secondary-button" data-specialist-reinsert>Inserir novamente o prompt</button>
                <button type="button" class="primary-button secondary-button" data-specialist-remove>Remover especialista</button>
            </div>
        </section>
        <section data-specialist-gallery hidden>
            <div class="specialist-search form-field">
                <input type="search" data-specialist-search placeholder="Buscar por nome ou ID" aria-label="Buscar especialista" autocomplete="off">
                <select data-specialist-type aria-label="Tipo de trabalho"></select>
            </div>
            <div class="specialist-categories" role="group" aria-label="Categorias" data-specialist-categories></div>
            <div class="specialist-grid" data-specialist-cards></div>
            <p role="status" data-specialist-empty></p>
            <button type="button" class="primary-button secondary-button" data-specialist-retry hidden>Tentar novamente</button>
        </section>
        <section data-specialist-works hidden>
            <div class="specialist-bio" data-specialist-work-bio></div>
            <div class="specialist-work-list" data-specialist-work-list role="group" aria-label="Trabalhos"></div>
            <button type="button" class="chat-message-retry" data-specialist-all-works hidden>Mostrar todos os trabalhos</button>
            <div data-specialist-preview hidden>
                <h3>Prévia do prompt</h3>
                <pre tabindex="0" data-specialist-prompt></pre>
                <p data-specialist-missing></p>
            </div>
        </section>
        <section data-specialist-recover hidden>
            <p data-specialist-recover-description></p>
        </section>
        <section data-specialist-confirm-remove hidden>
            <p>O próximo envio será feito para <?= $escape($brandName) ?>.</p>
        </section>
        <label class="specialist-check" data-specialist-clean-option hidden>
            <input type="checkbox" data-specialist-clean>Remover também o prompt anterior, que continua intacto
        </label>
        <p class="specialist-warning" role="status" data-specialist-warning hidden></p>
    </div>
    <footer class="form-footer">
        <button type="button" class="primary-button secondary-button" data-specialist-without-work hidden
                title="Selecionar somente o especialista, sem inserir um prompt">Usar sem trabalho</button>
        <button type="button" class="primary-button secondary-button" data-specialist-close>Cancelar</button>
        <button type="button" class="primary-button" data-specialist-apply hidden>Usar trabalho</button>
    </footer>
</dialog>
