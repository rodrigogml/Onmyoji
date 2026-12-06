<?php

declare(strict_types=1);

$renderPageHeader('overview', 'Projetos');
?>
<section class="projects-workspace" data-projects-workspace data-csrf="<?= $escape($csrf) ?>"
         data-module="/<?= $escape($versionedAsset('projects.js')) ?>" aria-label="Gerenciar projetos">
    <div class="projects-toolbar">
        <label>Exibir
            <select data-projects-filter>
                <option value="active">Projetos ativos</option>
                <option value="archived">Projetos arquivados</option>
            </select>
        </label>
        <button type="button" class="chat-new-button" data-projects-create disabled>Novo projeto</button>
    </div>
    <p class="projects-status" data-projects-status role="status">Carregando projetos…</p>
    <button type="button" class="chat-icon-button" data-projects-retry hidden>Tentar novamente</button>
    <ul class="projects-list" data-projects-list></ul>

    <dialog class="chat-rename-dialog projects-dialog" data-projects-dialog aria-labelledby="projects-dialog-title">
        <form data-projects-form>
            <h2 id="projects-dialog-title" data-projects-dialog-title>Novo projeto</h2>
            <fieldset>
                <legend>Identificação</legend>
                <label>Nome <input type="text" name="name" required maxlength="100" autofocus></label>
                <label>Descrição <textarea name="description" rows="2" maxlength="2000"></textarea></label>
            </fieldset>
            <fieldset>
                <legend>Diretório de trabalho</legend>
                <label>Origem
                    <select name="workspace_mode">
                        <option value="inherit">Usar pasta padrão da instância</option>
                        <option value="custom">Usar diretório próprio</option>
                    </select>
                </label>
                <label data-projects-custom hidden>Pasta local no servidor <input type="text" name="workspace" maxlength="4096" spellcheck="false"></label>
                <button type="button" class="chat-icon-button" data-projects-validate>Verificar diretório</button>
                <p class="projects-status" data-projects-workspace-feedback role="status"></p>
                <p class="projects-status" data-projects-workspace-change hidden>A pasta atualizada valerá também para os próximos trabalhos das conversas existentes.</p>
            </fieldset>
            <fieldset>
                <legend>Padrões do Codex</legend>
                <div class="projects-options">
                    <label>Modelo <select name="model"><option value="">Herdar</option></select></label>
                    <label>Esforço de raciocínio <select name="reasoning_effort"><option value="">Herdar</option></select></label>
                    <label>Velocidade <select name="service_tier"><option value="">Herdar</option></select></label>
                </div>
                <p class="projects-status" data-projects-options-feedback role="status"></p>
            </fieldset>
            <label>Instruções adicionais <textarea name="instructions" rows="5" maxlength="12000" spellcheck="false"></textarea></label>
            <p class="projects-status" data-projects-form-feedback role="status"></p>
            <div class="chat-rename-actions">
                <button type="button" class="chat-icon-button" data-projects-cancel>Cancelar</button>
                <button type="submit" class="chat-new-button">Salvar projeto</button>
            </div>
        </form>
    </dialog>
</section>
