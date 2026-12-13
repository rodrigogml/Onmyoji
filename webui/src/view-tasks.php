<?php

declare(strict_types=1);

?>
<section class="tasks-page" data-tasks-workspace data-module="/<?= $escape($versionedAsset('tasks.js')) ?>"
         data-csrf="<?= $escape($csrf) ?>" data-tasks-agent="<?= $escape($brandName) ?>" aria-labelledby="tasks-title">
    <header class="chat-pane-header chat-conversation-header">
        <div class="chat-conversation-title">
            <h1 id="tasks-title">Tarefas</h1>
        </div>
        <div class="chat-header-actions">
            <button type="button" class="chat-icon-button" data-tasks-open="settings" aria-label="Configurações" title="Configurações" aria-haspopup="dialog">
                <?= $icon('settings') ?>
            </button>
            <button type="button" class="chat-new-button" data-tasks-open="create" aria-label="Nova tarefa" title="Nova tarefa" aria-haspopup="dialog">
                <?= $icon('plus') ?>
            </button>
        </div>
    </header>
    <dialog class="tasks-dialog tasks-quick-dialog" data-portal-dialog data-portal-fit-viewport
            data-tasks-dialog="quick" aria-labelledby="tasks-quick-title">
        <header class="tasks-header">
            <h2 id="tasks-quick-title">Nova tarefa</h2>
            <button type="button" class="chat-icon-button" data-tasks-cancel aria-label="Fechar" title="Fechar"><?= $icon('close') ?></button>
        </header>
        <div class="portal-dialog-body tasks-quick-body">
            <form class="tasks-quick chat-composer" data-tasks-quick aria-label="Criação rápida de tarefa">
                <div class="tasks-quick-entry">
                    <div class="tasks-quick-highlight" data-tasks-quick-highlight aria-hidden="true"></div>
                    <textarea id="tasks-quick-text" name="quick" rows="1" maxlength="2000" required autofocus aria-label="Texto da tarefa"
                              aria-controls="tasks-quick-options" aria-autocomplete="list"
                              placeholder="Revisar orçamento toda qua, sex às 9h"></textarea>
                </div>
                <div class="chat-compose-row">
                    <div class="chat-compose-tools">
                        <button type="button" class="chat-icon-button" popovertarget="tasks-quick-priorities"
                                aria-label="Prioridade padrão" title="Prioridade padrão" data-tasks-quick-priority data-priority="0"><?= $icon('flag') ?></button>
                        <button type="button" class="chat-icon-button" popovertarget="tasks-quick-folders"
                                aria-label="Pasta" title="Pasta" data-tasks-quick-folder><?= $icon('folder') ?></button>
                        <button type="button" class="chat-icon-button" popovertarget="tasks-quick-projects"
                                aria-label="Projeto" title="Projeto" data-tasks-quick-project><?= $icon('projects') ?></button>
                        <button type="button" class="chat-icon-button" popovertarget="tasks-quick-owners"
                                aria-label="Responsável: Você" title="Responsável: Você" data-tasks-quick-owner>
                            <?= $icon('user') ?><img src="?asset=logo" width="24" height="24" alt="" hidden>
                        </button>
                        <button type="button" class="chat-icon-button" popovertarget="tasks-quick-schedule"
                                aria-label="Data" title="Data" data-tasks-quick-date><?= $icon('calendar') ?></button>
                    </div>
                    <div class="chat-compose-tools chat-compose-tools-end">
                        <button type="button" class="chat-icon-button" data-tasks-dictation aria-label="Iniciar ditado"
                                title="Iniciar ditado"><?= $icon('microphone') ?></button>
                        <button type="submit" class="chat-send" aria-label="Revisar tarefa" title="Revisar tarefa"><?= $icon('arrow-up') ?></button>
                    </div>
                </div>
                <div class="chat-composer-popup tasks-quick-menu" id="tasks-quick-priorities" popover="auto" aria-label="Escolher prioridade">
                    <?php foreach ([1, 2, 3, 4] as $priority) : ?>
                        <button type="button" data-priority="<?= $priority ?>"><?= $icon('flag') ?>
                            Prioridade <?= $priority ?>
                        </button>
                    <?php endforeach; ?>
                    <button type="button" data-tasks-clear-priority><?= $icon('close') ?> Limpar seleção</button>
                </div>
                <div class="chat-composer-popup tasks-quick-menu" id="tasks-quick-folders" popover="auto" aria-label="Escolher pasta" data-tasks-quick-folders>
                    <p role="status">Carregando pastas…</p>
                </div>
                <div class="chat-composer-popup tasks-quick-menu" id="tasks-quick-projects" popover="auto" aria-label="Escolher Projeto" data-tasks-quick-projects>
                    <p role="status">Carregando projetos…</p>
                </div>
                <div class="chat-composer-popup tasks-quick-menu tasks-quick-owners" id="tasks-quick-owners" popover="auto" aria-label="Escolher responsável" data-tasks-quick-owners>
                    <button type="button" data-value="user"><?= $icon('user') ?> Você</button>
                    <button type="button" data-value="agent"><img src="?asset=logo" width="24" height="24" alt=""> <?= $escape($brandName) ?></button>
                    <button type="button" data-tasks-clear-owner><?= $icon('close') ?> Limpar seleção</button>
                </div>
                <div class="chat-composer-popup tasks-quick-menu tasks-date-picker" id="tasks-quick-schedule" popover="auto" aria-label="Escolher data e hora">
                    <label>Data ou recorrência
                        <input name="date_text" type="text" maxlength="250" placeholder="Ex.: toda quarta ou ev wed" autocomplete="off">
                    </label>
                    <p class="tasks-feedback" data-tasks-date-feedback role="status"></p>
                    <div class="tasks-date-shortcuts">
                        <button type="button" class="chat-icon-button" data-date-shortcut="today"
                                aria-label="Hoje" title="Hoje"><?= $icon('calendar-today') ?></button>
                        <button type="button" class="chat-icon-button" data-date-shortcut="tomorrow"
                                aria-label="Amanhã" title="Amanhã"><?= $icon('sunrise') ?></button>
                        <button type="button" class="chat-icon-button" data-date-shortcut="next-week"
                                aria-label="Próxima semana" title="Próxima semana"><?= $icon('calendar-week') ?></button>
                        <button type="button" class="chat-icon-button" data-date-shortcut="seven-days"
                                aria-label="+7 dias" title="+7 dias"><?= $icon('calendar-plus') ?></button>
                    </div>
                    <div class="tasks-date-month">
                        <button type="button" class="chat-icon-button" data-tasks-calendar-previous aria-label="Mês anterior"><?= $icon('arrow-left') ?></button>
                        <strong data-tasks-calendar-month aria-live="polite"></strong>
                        <button type="button" class="chat-icon-button" data-tasks-calendar-next aria-label="Próximo mês"><?= $icon('arrow-right') ?></button>
                    </div>
                    <div class="tasks-date-grid" data-tasks-calendar-days aria-label="Dias do mês"></div>
                    <label>Hora <input name="planned_time" type="time"></label>
                    <button type="button" data-tasks-quick-clear-date>Limpar seleção</button>
                </div>
            </form>
            <div class="tasks-quick-suggestions chat-skill-suggestions chat-composer-popup"
                 data-tasks-quick-suggestions popover="manual">
                <div id="tasks-quick-options" role="listbox" aria-label="Sugestões"></div>
            </div>
            <dl class="tasks-quick-summary" data-tasks-quick-summary aria-label="Comandos reconhecidos" hidden></dl>
            <p class="tasks-feedback" data-tasks-quick-feedback role="status"></p>
        </div>
    </dialog>
    <p class="tasks-feedback" data-tasks-feedback role="status" aria-live="polite"></p>
    <p class="tasks-feedback" data-tasks-diagnostic role="status" hidden></p>
    <div class="tasks-layout">
        <nav class="tasks-views" aria-label="Visões de Tarefas">
            <button type="button" data-tasks-view="period" aria-pressed="true">Por data</button>
            <button type="button" data-tasks-view="undated" aria-pressed="false">Sem data</button>
            <button type="button" data-tasks-view="completed" aria-pressed="false">Concluídas</button>
            <div class="tasks-folder-header">
                <h2>Pastas</h2>
                <button type="button" data-tasks-open="folder">Nova pasta</button>
            </div>
            <div class="tasks-folders" data-tasks-folders></div>
        </nav>
        <section class="tasks-results" aria-label="Lista de tarefas">
            <div data-tasks-calendar>
                <div class="tasks-actions">
                    <button type="button" data-tasks-today>Hoje</button>
                    <button type="button" data-tasks-earlier aria-label="Mostrar dias anteriores">‹</button>
                    <button type="button" data-tasks-later aria-label="Mostrar próximos dias">›</button>
                    <span data-tasks-period aria-live="polite"></span>
                </div>
                <div class="tasks-dates" data-tasks-dates aria-label="Dias do período"></div>
                <div class="tasks-range" data-tasks-range hidden>
                    <button type="button" data-tasks-extend>Até esta data</button>
                </div>
            </div>
            <details class="tasks-filters">
                <summary>Filtros, agrupamento e ordenação</summary>
                <div class="tasks-fields">
                    <label>Pasta <select data-tasks-filter="folder"></select></label>
                    <label>Projeto <select data-tasks-filter="project"></select></label>
                    <label>Tag <select data-tasks-filter="tag"></select></label>
                    <label>Responsável <select data-tasks-filter="responsible"><option value="">Todos</option><option value="user">Você</option><option value="agent"><?= $escape($brandName) ?></option></select></label>
                    <label>Prioridade <select data-tasks-filter="priority"><option value="">Todas</option><option>1</option><option>2</option><option>3</option><option>4</option></select></label>
                    <label>Estado <select data-tasks-filter="state"><option value="">Todos</option></select></label>
                    <label>Agrupar por <select data-tasks-group><option value="date">Data</option><option value="folder">Pasta</option><option value="project">Projeto</option><option value="responsible">Responsável</option><option value="priority">Prioridade</option><option value="">Sem agrupamento</option></select></label>
                    <label>Ordenar por <select data-tasks-sort><option value="date">Data e hora</option><option value="priority">Prioridade</option><option value="title">Título</option></select></label>
                </div>
            </details>
            <div class="tasks-items" data-tasks-items>Carregando tarefas…</div>
        </section>
    </div>
    <dialog class="tasks-dialog" data-tasks-dialog="edit" aria-labelledby="tasks-editor-title">
        <form data-tasks-editor data-portal-guard-unsaved>
            <header class="tasks-header"><h2 id="tasks-editor-title">Nova tarefa</h2></header>
            <p class="tasks-feedback" data-tasks-editor-feedback role="status" hidden></p>
            <label>Título <input name="title" maxlength="240" required></label>
            <label>Descrição <textarea name="description" maxlength="6000" rows="2"></textarea></label>
            <div class="tasks-fields">
                <label>Pasta <select name="folder"></select></label>
                <label>Projeto <select name="project"></select></label>
                <label>Responsável <select name="responsible" required><option value="user">Você</option><option value="agent"><?= $escape($brandName) ?></option></select></label>
                <label>Prioridade <select name="priority"><option>1</option><option>2</option><option>3</option><option>4</option></select></label>
                <label>Data <input name="date" type="date"></label>
                <label>Hora <input name="time" type="time"></label>
                <label>Recorrência <select name="recurrence"><option value="">Nenhuma</option><option value="daily">Diária</option><option value="weekly">Semanal</option><option value="monthly">Mensal</option><option value="yearly">Anual</option><option value="custom">Personalizada</option></select></label>
                <label data-tasks-repeat-text hidden>Regra de recorrência <input name="repeat_text" maxlength="1900" placeholder="Ex.: todo primeiro dia útil"></label>
                <label data-tasks-weekday hidden>Dia da semana <select name="weekday"><option value="0">Segunda</option><option value="1">Terça</option><option value="2">Quarta</option><option value="3">Quinta</option><option value="4">Sexta</option><option value="5">Sábado</option><option value="6">Domingo</option></select></label>
                <label data-tasks-month hidden>Mês <input name="month" type="number" min="1" max="12"></label>
                <label data-tasks-day hidden>Dia <input name="day" type="number" min="1" max="31"></label>
            </div>
            <label>Tags <select name="tags" multiple size="3"></select></label>
            <div class="tasks-actions"><input name="new_tag" maxlength="100" aria-label="Nome da nova tag"><button type="button" data-tasks-add-tag>Adicionar tag</button></div>
            <div data-tasks-agent-fields hidden>
                <label>Instruções de execução <textarea name="instructions" maxlength="6000" rows="3"></textarea></label>
                <label>Regras de aceite <textarea name="acceptance" maxlength="6000" rows="3"></textarea></label>
                <label class="tasks-checkbox"><input type="checkbox" name="requires_validation"> Exigir minha validação para concluir</label>
            </div>
            <footer class="tasks-actions">
                <button type="button" class="primary-button secondary-button" data-tasks-cancel>Cancelar</button>
                <button type="submit" class="primary-button">Salvar tarefa</button>
            </footer>
        </form>
    </dialog>
    <dialog class="tasks-dialog" data-tasks-dialog="details" aria-labelledby="tasks-detail-title">
        <h2 id="tasks-detail-title" data-tasks-detail-title></h2>
        <p data-tasks-detail-description></p>
        <div class="tasks-actions" data-tasks-detail-actions></div>
        <div data-tasks-detail-history></div>
        <button type="button" class="primary-button secondary-button" data-tasks-cancel>Fechar</button>
    </dialog>
    <dialog class="tasks-dialog" data-tasks-dialog="settings" aria-labelledby="tasks-settings-title">
        <form data-tasks-settings>
            <h2 id="tasks-settings-title">Configurações de Tarefas</h2>
            <label>Fuso horário <input name="timezone" list="tasks-timezones" required><datalist id="tasks-timezones"></datalist></label>
            <label>Hora padrão de execução <input name="default_time" type="time" required></label>
            <p class="tasks-feedback" role="status"></p>
            <footer class="tasks-actions"><button type="button" class="primary-button secondary-button" data-tasks-cancel>Cancelar</button><button type="submit" class="primary-button">Salvar</button></footer>
        </form>
    </dialog>
    <dialog class="tasks-dialog" data-tasks-dialog="folder" aria-labelledby="tasks-folder-title">
        <form data-tasks-folder-form>
            <h2 id="tasks-folder-title">Nova pasta</h2>
            <label>Nome <input name="name" maxlength="100" required></label>
            <label>Pasta superior <select name="parent"></select></label>
            <p class="tasks-feedback" role="status"></p>
            <footer class="tasks-actions"><button type="button" class="primary-button secondary-button" data-tasks-cancel>Cancelar</button><button type="submit" class="primary-button">Criar pasta</button></footer>
        </form>
    </dialog>
    <dialog class="tasks-dialog" data-tasks-dialog="action" aria-labelledby="tasks-action-title">
        <form data-tasks-action-form>
            <h2 id="tasks-action-title"></h2>
            <p data-tasks-action-description></p>
            <label data-tasks-action-date hidden>Nova data <input type="date" name="date"></label>
            <label data-tasks-action-outcome hidden>Resultado verificado <select name="outcome"><option value="finished">Finalizada</option><option value="failed">Falhou</option></select></label>
            <label data-tasks-action-reason hidden>Motivo <textarea name="reason" rows="2" maxlength="300"></textarea></label>
            <p class="tasks-feedback" role="status"></p>
            <footer class="tasks-actions"><button type="button" class="primary-button secondary-button" data-tasks-cancel>Cancelar</button><button type="submit" class="primary-button" data-tasks-action-submit>Confirmar</button></footer>
        </form>
    </dialog>
</section>
