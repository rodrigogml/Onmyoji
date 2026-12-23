<?php

declare(strict_types=1);

$memoryTabs = ['configuracoes' => 'Configurações', 'memorias' => 'Memórias', 'aprendizado' => 'Aprendizado',
    'assistente' => 'Assistente', 'diagnostico' => 'Diagnóstico'];
$memoryUrl = $sectionUrl('mcp-memory');
?>
<div class="memory-workspace scheduler-tabset" data-mcp-memory data-memory-csrf="<?= $escape($csrf) ?>" data-portal-tabs data-maintenance-only>
    <div id="memory-maintenance">
        <?php $renderContentPanel('memory-maintenance-panel', 'settings', 'Manutenção da memória', static function () use ($escape, $sectionUrl): void { ?>
            <div class="memory-feedback">
                <p id="memory-maintenance-status" role="status" tabindex="-1">Verificando o banco de instruções…</p>
                <p id="memory-maintenance-detail" class="form-field-hint" hidden></p>
                <p id="memory-maintenance-error" class="memory-error" role="alert" hidden></p>
                <div class="memory-actions">
                    <button id="memory-migrate" type="button" class="primary-button" hidden>Revisar migração</button>
                    <button id="memory-verify" type="button" class="primary-button secondary-button" hidden>Verificar novamente</button>
                    <a id="memory-daemon-link" href="<?= $escape($sectionUrl('daemon')) ?>" hidden>Ver estado do daemon</a>
                    <button id="memory-dismiss" type="button" class="primary-button secondary-button" hidden>Fechar</button>
                </div>
            </div>
        <?php }); ?>
    </div>

    <dialog id="memory-confirm-maintenance" data-portal-dialog data-portal-fit-viewport
            aria-labelledby="memory-maintenance-title" aria-describedby="memory-confirm-summary memory-confirm-detail">
        <header class="panel-header"><h2 id="memory-maintenance-title"></h2></header>
        <div class="portal-dialog-body">
            <div class="form-fields">
                <p id="memory-confirm-summary"></p>
                <p id="memory-confirm-detail" class="form-field-hint"></p>
            </div>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog autofocus>Cancelar</button>
            <button id="memory-accept-maintenance" type="button" class="primary-button" data-portal-busy-button="keep-label">
                <span data-portal-busy-label aria-hidden="true"></span><span id="memory-accept-label"></span>
            </button>
        </footer>
    </dialog>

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
                        <p class="form-field-hint" id="memory-activation-hint">Permite que o agente consulte instruções salvas. Ao desativar, as análises pendentes são canceladas. A administração das memórias permanece disponível.</p>
                    </div>
                    <label class="switch-field" for="memory-hybrid">
                        <span>Busca híbrida local</span>
                        <input id="memory-hybrid" name="hybrid" type="checkbox" role="switch" disabled
                               aria-describedby="memory-hybrid-hint memory-vector-status">
                    </label>
                    <div class="memory-activation-details">
                        <p class="form-field-hint" id="memory-hybrid-hint">Combina palavras-chave e semelhança de significado. Se o modelo local ficar indisponível, a busca textual continua funcionando.</p>
                        <p class="form-field-hint" id="memory-vector-status" role="status">Verificando o índice local…</p>
                        <div class="memory-actions">
                            <button id="memory-prepare" class="primary-button secondary-button" type="button" disabled>Preparar e ativar busca híbrida</button>
                            <button id="memory-rebuild" class="primary-button secondary-button" type="button" hidden>Reconstruir índice</button>
                        </div>
                        <p id="memory-vector-draft" class="form-field-hint" hidden>Salve as alterações ou restaure os valores antes de iniciar a manutenção.</p>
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
        <?php $renderContentPanel('memory-agent-settings', 'memory', 'Agente de memória', static function (): void { ?>
            <form id="memory-agent-options" class="form-fields" autocomplete="off">
                <label class="form-field">Modelo auxiliar
                    <input id="memory-agent-model" name="model" placeholder="Automático" maxlength="100" disabled>
                    <small class="form-field-hint">Informe o identificador de um modelo disponível no Codex ou deixe em branco para seleção automática.</small>
                </label>
                <label class="form-field">ID do proprietário no Telegram
                    <input id="memory-telegram-owner" inputmode="numeric" pattern="[1-9][0-9]{0,18}" maxlength="19" placeholder="Sem vínculo" disabled>
                </label>
                <label class="form-field">Projeto autorizado no Telegram
                    <select id="memory-telegram-project" disabled></select>
                    <small class="form-field-hint">Opcional. O vínculo permite consultar e ajustar as memórias deste projeto no chat privado do proprietário. Limpe os dois campos para revogar o acesso.</small>
                </label>
                <p data-ma-status class="form-field-hint" role="status"></p>
                <div class="memory-actions"><button type="submit" class="primary-button" disabled>Salvar preferências do agente</button></div>
            </form>
        <?php }); ?>
    </div>

    <div class="memory-tab-content" id="memory-panel-assistente" role="tabpanel" aria-labelledby="memory-tab-assistente"
         data-portal-panel="assistente"<?= $memoryTab === 'assistente' ? '' : ' hidden' ?>>
        <?php $renderContentPanel('memory-assistant', 'memory', 'Agente de memória', static function (): void { ?>
            <div class="form-fields">
                <label class="form-field">Escopo para novas conversas<select data-ma-scope></select></label>
                <div class="memory-actions">
                    <button type="button" class="primary-button" data-ma-open="chat" disabled>Conversar com a memória</button>
                    <button type="button" class="primary-button secondary-button" data-ma-open="teach" disabled>Ensinar agora</button>
                    <button type="button" class="primary-button secondary-button" data-ma-open="search" disabled>Consultar memórias</button>
                </div>
                <p role="status" class="form-field-hint" data-ma-status></p>
                <section>
                    <h3>Conversas recentes</h3>
                    <p class="form-field-hint">Você pode retomar o diálogo por 30 dias após a última interação. As memórias salvas permanecem no catálogo.</p>
                    <div class="ma-links" id="memory-sessions"></div>
                </section>
            </div>
        <?php }); ?>
    </div>
    <div class="memory-tab-content" id="memory-panel-diagnostico" role="tabpanel" aria-labelledby="memory-tab-diagnostico"
         data-portal-panel="diagnostico"<?= $memoryTab === 'diagnostico' ? '' : ' hidden' ?>>
        <?php $renderContentPanel('memory-diagnosis', 'search', 'Diagnóstico das memórias', static function (): void { ?>
            <div class="form-fields">
                <p class="form-field-hint">Procure orientações duplicadas ou contraditórias e simule um pedido para conhecer as regras aplicáveis. O teste não executa a tarefa.</p>
                <label class="form-field">Escopo<select data-ma-scope></select></label>
                <div class="memory-actions">
                    <button type="button" class="primary-button" data-ma-open="simulate" disabled>Testar aplicação</button>
                    <button type="button" class="primary-button secondary-button" data-ma-open="review" disabled>Revisar catálogo</button>
                </div>
                <p class="form-field-hint" role="status" data-ma-status></p>
                <h3>Atividade do assistente</h3>
                <dl class="memory-metric-list" id="memory-assistant-metrics"></dl>
            </div>
        <?php }); ?>
    </div>

    <div class="memory-tab-content" id="memory-panel-aprendizado" role="tabpanel" aria-labelledby="memory-tab-aprendizado"
         data-portal-panel="aprendizado"<?= $memoryTab === 'aprendizado' ? '' : ' hidden' ?>>
        <?php $renderContentPanel('memory-learning', 'settings', 'Aprendizado por conversa', static function (): void { ?>
            <div class="form-fields memory-learning-fields">
                <p class="form-field-hint">A análise usa uma chamada separada ao modelo. Só entram mensagens permitidas do operador e o contexto necessário para interpretar a tarefa.</p>
                <label class="form-field">Aplicar a<select id="memory-scope"><option value="">Instância</option></select></label>
                <label class="form-field">Modo<select id="memory-mode">
                    <option value="">Herdar da instância</option>
                    <option value="auto">Automático</option>
                    <option value="manual">Manual</option>
                    <option value="off">Desligado</option>
                    <option value="isolated">Isolado</option>
                </select></label>
                <p class="form-field-hint" id="memory-mode-hint"></p>
                <div id="memory-defaults" class="form-fields">
                    <label class="form-field">Pausa para análise automática<select id="memory-delay">
                        <option value="10">10 minutos</option><option value="30">30 minutos</option><option value="60">1 hora</option>
                    </select></label>
                    <label class="switch-field">Antecipar a análise ao arquivar<input id="memory-archive" type="checkbox" role="switch"></label>
                    <label class="switch-field">Revisar antes de salvar no automático<input id="memory-review" type="checkbox" role="switch"></label>
                    <small class="form-field-hint">Sem revisão, apenas novas preferências explícitas do projeto e sem conflito podem ser salvas automaticamente. Análises manuais, alterações e regras globais sempre passam pela revisão.</small>
                    <label class="switch-field">Atalho ao lado de Modelo<input id="memory-shortcut" type="checkbox" role="switch"></label>
                </div>
                <div class="memory-actions">
                    <button type="button" id="memory-save-policy" class="primary-button" disabled>Salvar preferências</button>
                    <button type="button" id="memory-reload-policy" class="primary-button secondary-button">Atualizar</button>
                </div>
                <p id="memory-learning-status" role="status" class="form-field-hint"></p>
                <details class="memory-metrics">
                    <summary>Atividade e falhas</summary>
                    <p class="form-field-hint">As execuções e decisões cobrem os últimos 30 dias. A fila mostra a situação atual.</p>
                    <dl id="memory-metrics" class="memory-metric-list"></dl>
                    <p class="form-field-hint" id="memory-daily"></p>
                    <div id="memory-failed"></div>
                </details>
                <h3 id="memory-pending-heading">Sugestões para revisar</h3>
                <div id="memory-pending"></div>
                <div class="memory-actions">
                    <button type="button" class="primary-button secondary-button" id="memory-before" hidden>Anterior</button>
                    <button type="button" class="primary-button secondary-button" id="memory-after" hidden>Próxima</button>
                </div>
            </div>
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
                    <button id="memory-create" type="button" class="primary-button secondary-button" disabled>Nova memória</button>
                </div>
                <small class="form-field-hint" id="memory-search-hint">Busca nas regras ativas por condição, instrução ou palavra-chave. Limpe a busca para ver as desativadas.</small>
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
                        <small class="catalog-row-detail memory-meta" data-memory-meta></small>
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
            <section id="memory-versions" class="form-fields" hidden>
                <div class="memory-meta" id="memory-metadata"></div>
                <p class="form-field-hint" id="memory-evidence" hidden></p>
                <div class="memory-actions">
                    <button type="button" id="memory-history" class="primary-button secondary-button" aria-expanded="false" aria-controls="memory-history-list">Histórico</button>
                    <button type="button" id="memory-revoke" class="primary-button secondary-button">Desativar</button>
                    <button type="button" id="memory-discuss" class="primary-button secondary-button">Discutir com o agente</button>
                    <button type="button" id="memory-simulate" class="primary-button secondary-button">Testar aplicação</button>
                </div>
                <div id="memory-history-list" hidden></div>
                <div id="memory-version-prompt" hidden>
                    <p id="memory-version-question"></p>
                    <div class="memory-actions">
                        <button type="button" id="memory-version-cancel" class="primary-button secondary-button">Cancelar</button>
                        <button type="button" id="memory-version-confirm" class="primary-button">Confirmar</button>
                    </div>
                </div>
            </section>
            <form id="memory-editor" class="form-fields" autocomplete="off" method="post" data-portal-guard-unsaved hidden>
                <label class="form-field" for="memory-project">
                    <span>Escopo</span>
                    <select id="memory-project" name="scope"></select>
                    <small class="form-field-hint memory-error" id="memory-scope-error" hidden></small>
                    <small class="form-field-hint" id="memory-scope-warning" hidden>Ao salvar, a regra ficará disponível em todas as conversas que consultam a memória.</small>
                </label>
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
                <p>Esta exclusão é irreversível e remove todas as versões da instrução.</p>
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
