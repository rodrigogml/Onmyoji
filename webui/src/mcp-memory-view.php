<?php

declare(strict_types=1);

$memoryTabs = ['configuracoes' => 'Configurações', 'memorias' => 'Memórias'];
$memoryUrl = $sectionUrl('mcp-memory');
?>
<div class="memory-workspace scheduler-tabset" data-mcp-memory data-memory-csrf="<?= $escape($csrf) ?>" data-portal-tabs>
    <nav class="memory-tabs scheduler-tabs" role="tablist" aria-label="MCP de memória">
        <?php foreach ($memoryTabs as $tab => $label) : ?>
            <a id="memory-tab-<?= $escape($tab) ?>" href="<?= $escape($memoryUrl . '&tab=' . $tab) ?>"
               role="tab" aria-selected="<?= $memoryTab === $tab ? 'true' : 'false' ?>"
               tabindex="<?= $memoryTab === $tab ? '0' : '-1' ?>" aria-controls="memory-panel-<?= $escape($tab) ?>"
               data-portal-tab="<?= $escape($tab) ?>"><?= $escape($label) ?></a>
        <?php endforeach; ?>
    </nav>

    <div class="memory-tab-content" id="memory-panel-configuracoes" role="tabpanel" aria-labelledby="memory-tab-configuracoes"
         data-portal-panel="configuracoes"<?= $memoryTab === 'configuracoes' ? '' : ' hidden' ?>>
        <?php $renderContentPanel('memory-settings', 'settings', 'Configurações do MCP', static function (): void { ?>
            <form id="memory-settings-form" autocomplete="off" method="post">
                <fieldset class="form-fields memory-settings-fields" id="memory-settings-fields" disabled>
                    <label class="switch-field" for="memory-enabled">
                        <span>Ativar MCP de memória</span>
                        <input id="memory-enabled" name="enabled" type="checkbox" role="switch" aria-describedby="memory-activation-hint">
                    </label>
                    <div class="memory-activation-details">
                        <p id="memory-config-state" hidden>Estado salvo <strong id="memory-enabled-state"></strong></p>
                        <p class="form-field-hint" id="memory-activation-hint">Disponibiliza ao agente as ferramentas de memória e os workflows de decisão e aprendizado. Você pode consultar e editar as memórias nas duas condições.</p>
                    </div>
                    <label class="form-field" for="memory-max-results">
                        <span>Limite padrão de resultados</span>
                        <input id="memory-max-results" name="max_results" type="number" min="1" max="50" step="1" required
                               aria-describedby="memory-limit-hint">
                        <small class="form-field-hint" id="memory-limit-hint">De 1 a 50. Vale para buscas do agente que não informam um limite.</small>
                    </label>
                </fieldset>
                <div class="memory-feedback">
                    <p id="memory-settings-status" class="form-field-hint" role="status">Carregando configuração…</p>
                    <p id="memory-settings-error" class="memory-error" role="alert" hidden></p>
                    <button id="memory-reload-settings" type="button" class="primary-button secondary-button" hidden>Tentar novamente</button>
                    <div id="memory-settings-conflict" class="memory-settings-conflict" hidden>
                        <p id="memory-settings-current"></p>
                        <div class="memory-actions">
                            <button id="memory-use-settings" type="button" class="primary-button secondary-button">Usar valores atuais</button>
                            <button id="memory-keep-settings" type="button" class="primary-button secondary-button">Manter minhas alterações</button>
                        </div>
                    </div>
                </div>
                <footer class="form-footer">
                    <button id="memory-save-settings" type="submit" class="primary-button" disabled>Salvar configurações</button>
                </footer>
            </form>
        <?php }); ?>
    </div>

    <div class="memory-tab-content" id="memory-panel-memorias" role="tabpanel" aria-labelledby="memory-tab-memorias"
         data-portal-panel="memorias"<?= $memoryTab === 'memorias' ? '' : ' hidden' ?>>
        <?php $renderContentPanel('memory-catalog', 'search', 'Memórias salvas', static function () use ($renderDataTable): void { ?>
            <form id="memory-search-form" class="memory-search" role="search" aria-label="Busca nas memórias" method="post">
                <label class="form-field" for="memory-query">
                    <span>Buscar memórias</span>
                    <input id="memory-query" name="query" type="search" maxlength="500" autocomplete="off" spellcheck="false"
                           aria-describedby="memory-search-hint">
                </label>
                <div class="memory-actions">
                    <button id="memory-search-button" type="submit" class="primary-button" disabled>Buscar</button>
                    <button id="memory-clear-search" type="button" class="primary-button secondary-button" disabled>Limpar</button>
                </div>
                <small class="form-field-hint" id="memory-search-hint">Busca por qualquer termo na condição, na instrução ou nas palavras-chave.</small>
            </form>
            <div class="memory-feedback">
                <p id="memory-results-status" class="form-field-hint" role="status">Carregando memórias…</p>
                <p id="memory-results-error" class="memory-error" role="alert" hidden></p>
                <button id="memory-retry-results" type="button" class="primary-button secondary-button" hidden>Tentar novamente</button>
            </div>
            <div id="memory-results" hidden>
                <?php $renderDataTable(['Quando aplicar', 'Ação'], static function (): void {},
                    headingId: 'memory-catalog-title', classes: 'catalog-table memory-table', frameClasses: 'catalog-table-frame', id: 'memory-table'); ?>
            </div>
            <nav class="form-footer catalog-footer" id="memory-pagination" aria-label="Páginas de memórias" hidden>
                <button id="memory-previous" type="button" class="primary-button secondary-button" disabled>Anterior</button>
                <button id="memory-next" type="button" class="primary-button secondary-button" disabled>Próxima</button>
            </nav>
            <template id="memory-row-template">
                <tr>
                    <th scope="row">
                        <span data-memory-condition></span>
                        <small class="catalog-row-detail" data-memory-excerpt></small>
                        <small class="catalog-row-detail" data-memory-terms></small>
                    </th>
                    <td><button type="button" class="primary-button secondary-button" data-memory-open>Ver instrução</button></td>
                </tr>
            </template>
        <?php }, classes: 'catalog-panel'); ?>
    </div>

    <dialog id="memory-dialog" data-portal-dialog data-portal-fit-viewport aria-labelledby="memory-dialog-title">
        <header class="panel-header"><h2 id="memory-dialog-title">Instrução de memória</h2></header>
        <div class="portal-dialog-body">
            <div class="memory-feedback">
                <p id="memory-dialog-status" class="form-field-hint" role="status" hidden></p>
                <p id="memory-dialog-error" class="memory-error" role="alert" hidden></p>
                <div class="memory-actions">
                    <button id="memory-retry-detail" type="button" class="primary-button secondary-button" hidden>Tentar novamente</button>
                    <button id="memory-load-current" type="button" class="primary-button secondary-button" hidden>Ver versão atual</button>
                </div>
            </div>
            <dl id="memory-detail" class="memory-detail detail-list" hidden>
                <div><dt>Quando aplicar</dt><dd data-memory-value="applies_when"></dd></div>
                <div><dt>Instrução</dt><dd data-memory-value="instruction"></dd></div>
                <div><dt>Palavras-chave</dt><dd data-memory-value="keywords"></dd></div>
            </dl>
            <form id="memory-editor" class="form-fields" autocomplete="off" method="post" data-portal-guard-unsaved hidden>
                <label class="form-field" for="memory-applies-when">
                    <span>Quando aplicar</span>
                    <textarea id="memory-applies-when" name="applies_when" rows="3" maxlength="1000" required
                              aria-describedby="memory-applies-when-error"></textarea>
                    <small id="memory-applies-when-error" class="form-field-hint memory-error" hidden></small>
                </label>
                <label class="form-field" for="memory-instruction">
                    <span>Instrução</span>
                    <textarea id="memory-instruction" name="instruction" rows="6" maxlength="4000" required
                              aria-describedby="memory-instruction-error"></textarea>
                    <small id="memory-instruction-error" class="form-field-hint memory-error" hidden></small>
                </label>
                <label class="form-field" for="memory-keywords">
                    <span>Palavras-chave</span>
                    <textarea id="memory-keywords" name="keywords" rows="4" maxlength="680" required
                              aria-describedby="memory-keywords-hint memory-keywords-error"></textarea>
                    <small id="memory-keywords-hint" class="form-field-hint">Informe de 3 a 8 palavras-chave distintas, uma por linha, com 2 a 40 caracteres cada.</small>
                    <small id="memory-keywords-error" class="form-field-hint memory-error" hidden></small>
                </label>
            </form>
            <section id="memory-current-version" class="memory-current-version" aria-labelledby="memory-current-title" hidden>
                <h3 id="memory-current-title" tabindex="-1">Versão atual</h3>
                <dl class="memory-detail detail-list">
                    <div><dt>Quando aplicar</dt><dd data-memory-value="applies_when"></dd></div>
                    <div><dt>Instrução</dt><dd data-memory-value="instruction"></dd></div>
                    <div><dt>Palavras-chave</dt><dd data-memory-value="keywords"></dd></div>
                </dl>
                <button id="memory-review-current" type="button" class="primary-button secondary-button">Manter meu rascunho</button>
            </section>
            <div id="memory-delete-details" class="form-fields" hidden>
                <p>Esta exclusão é irreversível.</p>
                <p><strong>Quando aplicar</strong><br><span id="memory-delete-condition"></span></p>
            </div>
        </div>
        <footer class="form-footer memory-dialog-actions">
            <button id="memory-delete" type="button" class="primary-button secondary-button danger-button" hidden>Excluir definitivamente</button>
            <button id="memory-close" type="button" class="primary-button secondary-button" data-portal-close-dialog>Fechar</button>
            <button id="memory-edit" type="button" class="primary-button" hidden>Editar</button>
            <button id="memory-save" type="submit" form="memory-editor" class="primary-button" hidden>Salvar alterações</button>
            <button id="memory-cancel-delete" type="button" class="primary-button secondary-button" hidden>Cancelar exclusão</button>
            <button id="memory-confirm-delete" type="button" class="primary-button danger-button" hidden>Excluir definitivamente</button>
        </footer>
    </dialog>
    <noscript><p class="memory-feedback">Ative o JavaScript para usar as configurações e consultar as memórias.</p></noscript>
</div>
