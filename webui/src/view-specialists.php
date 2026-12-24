<?php
declare(strict_types=1);
?>
<form class="execution-settings" data-specialists-settings data-csrf="<?= $escape($csrf) ?>" method="post">
    <fieldset class="execution-panels" disabled>
        <?php $renderContentPanel('specialist-sources', 'folder', 'Catálogo de Especialistas', static function () use ($icon): void { ?>
            <div class="specialist-fields">
                <label class="switch-field">
                    <span>Habilitar especialistas nas conversas Web</span>
                    <input type="checkbox" role="switch" name="enabled">
                </label>
                <p>As pastas globais são opcionais. Para usar especialistas apenas em determinados projetos, configure a pasta em cada projeto e mantenha este controle ativado.</p>
                <p class="execution-warning">Use somente pastas confiáveis. Os arquivos dos especialistas fornecem instruções de desenvolvedor ao Codex.</p>
                <ul data-specialist-roots></ul>
                <label for="specialist-source">Pasta do catálogo global no servidor</label>
                <div class="form-field projects-workspace-controls">
                    <input type="text" id="specialist-source" name="path" maxlength="4096" spellcheck="false" autocomplete="off">
                    <button type="button" data-specialist-browse class="primary-button secondary-button catalog-icon-button"
                            aria-label="Procurar pasta" title="Procurar pasta" aria-controls="projects-workspace-dialog"
                            aria-haspopup="dialog"><?= $icon('folder-search') ?></button>
                </div>
                <div class="specialist-actions">
                    <button type="button" data-specialist-add class="primary-button secondary-button">Adicionar pasta</button>
                    <button type="button" data-specialist-validate class="primary-button secondary-button">Verificar</button>
                </div>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('specialist-delegation', 'layers', 'Chamadas entre especialistas', static function (): void { ?>
            <div class="form-fields">
                <label class="form-field">
                    <span>Níveis de delegação</span>
                    <input name="max_depth" type="number" min="1" max="32" required>
                    <small class="form-field-hint">De 1 a 32. A primeira chamada do participante principal conta como nível 1.</small>
                </label>
                <label class="form-field">
                    <span>Chamadas por pedido</span>
                    <input name="max_calls" type="number" min="1" max="1000" required>
                    <small class="form-field-hint">De 1 a 1.000. O limite inclui todos os níveis e as continuações do trabalho.</small>
                </label>
                <label class="form-field">
                    <span>Proteção das interações</span>
                    <select name="protection" aria-describedby="specialist-protection-help">
                        <option value="off">Desligada</option>
                        <option value="sensitive">Ocultar dados sensíveis</option>
                        <option value="hidden">Ocultar todos os valores</option>
                    </select>
                </label>
                <p>Com os especialistas habilitados, o Shikigami e os próprios especialistas podem solicitar trabalhos automaticamente. Cada chamada renova o prazo de execução.</p>
                <p>A proteção vale para todo o histórico e para novas exportações em Markdown. Os dados originais ficam preservados. Arquivos já baixados permanecem iguais.</p>
                <p id="specialist-protection-help" class="execution-warning" role="status" data-specialist-protection-help></p>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('specialist-catalog', 'agent', 'Diagnóstico do catálogo global', static function (): void { ?>
            <div class="specialist-fields">
                <strong data-specialist-totals></strong>
                <p data-specialist-updated></p>
                <ul data-specialist-problems></ul>
                <div class="specialist-actions">
                    <button type="button" data-specialist-refresh class="primary-button secondary-button">Atualizar catálogo</button>
                </div>
            </div>
        <?php }); ?>
    </fieldset>
    <footer class="form-footer">
        <span role="status" data-specialist-status>Consultando configurações…</span>
        <button class="primary-button secondary-button" type="button" data-specialist-reload hidden>Recarregar</button>
        <button class="primary-button" type="submit" disabled>Salvar configurações</button>
    </footer>
</form>
<?php require __DIR__ . '/view-folder-browser.php'; ?>
