<?php

declare(strict_types=1);

$renderPageHeader('projects', 'Projetos');
$renderContentPanel(
    'projects-catalog',
    'projects',
    'Cadastro',
    static function () use ($icon, $renderDataTable): void {
        ?>
        <div class="form-fields projects-filter">
            <label class="form-field">
                <span>Exibir</span>
                <select data-projects-filter>
                    <option value="active">Projetos ativos</option>
                    <option value="archived">Projetos arquivados</option>
                </select>
            </label>
        </div>
        <p class="portal-progress" data-projects-loading role="status">Carregando projetos…</p>
        <p class="projects-status projects-catalog-status" data-projects-status role="status"></p>
        <?php $renderDataTable(
            ['Projeto', 'Conversas', 'Ações'],
            static function (): void {},
            headingId: 'projects-catalog-title',
            classes: 'catalog-table projects-table',
            frameClasses: 'catalog-table-frame projects-table-frame',
            data: ['projects-list' => null],
        ); ?>
        <footer class="form-footer catalog-footer">
            <button type="button" class="primary-button secondary-button" data-projects-retry hidden>Tentar novamente</button>
            <button type="button" class="primary-button" data-projects-create aria-haspopup="dialog"
                    aria-controls="projects-edit-dialog" disabled>Novo projeto</button>
        </footer>

        <template data-projects-row>
            <tr>
                <th scope="row">
                    <span class="projects-identifier">
                        <span class="projects-emblem" data-projects-icon></span>
                        <span data-projects-name></span>
                    </span>
                    <small class="catalog-row-detail" data-projects-description hidden></small>
                    <small class="catalog-row-detail" data-projects-workspace-label></small>
                    <small class="catalog-row-detail" data-projects-model-label></small>
                    <small class="catalog-row-detail" data-projects-browser hidden><a data-projects-browser-link>Navegador</a>
                        <span data-projects-browser-access></span>
                    </small>
                </th>
                <td data-projects-count></td>
                <td>
                    <div class="catalog-row-actions">
                        <a class="primary-button secondary-button catalog-icon-button" data-projects-browse><?= $icon('chat') ?></a>
                        <a class="primary-button secondary-button catalog-icon-button" data-projects-start><?= $icon('plus') ?></a>
                        <button type="button" class="primary-button secondary-button catalog-icon-button" data-projects-edit
                                aria-haspopup="dialog" aria-controls="projects-edit-dialog"><?= $icon('edit') ?></button>
                        <button type="button" class="primary-button secondary-button catalog-icon-button" data-projects-archive><?= $icon('archive') ?></button>
                        <button type="button" class="primary-button secondary-button catalog-icon-button" data-projects-restore><?= $icon('restore') ?></button>
                        <button type="button" class="primary-button catalog-icon-button danger-button" data-projects-delete
                                aria-haspopup="dialog" aria-controls="projects-delete-dialog"><?= $icon('delete') ?></button>
                    </div>
                </td>
            </tr>
        </template>

        <dialog id="projects-edit-dialog" data-portal-dialog data-projects-dialog aria-labelledby="projects-dialog-title">
            <header class="panel-header">
                <?= $icon('projects') ?>
                <h2 id="projects-dialog-title" data-projects-dialog-title>Novo projeto</h2>
            </header>
            <form class="portal-dialog-form" data-projects-form>
                <div class="portal-dialog-body">
                    <div class="form-fields">
                        <label class="form-field">
                            <span>Nome</span><input type="text" name="name" required maxlength="100" autofocus>
                        </label>
                        <label class="form-field">
                            <span>Descrição</span><textarea name="description" rows="2" maxlength="2000"></textarea>
                        </label>
                        <fieldset class="projects-fieldset">
                            <legend>Ícone do projeto</legend>
                            <div class="projects-icon-options" data-projects-icon-options></div>
                        </fieldset>
                        <fieldset class="projects-fieldset">
                            <legend>Diretório de trabalho</legend>
                            <label class="form-field">
                                <span>Origem</span>
                                <select name="workspace_mode">
                                    <option value="inherit">Usar pasta padrão da instância</option>
                                    <option value="custom">Usar diretório próprio</option>
                                </select>
                            </label>
                            <div class="projects-workspace-actions">
                                <div class="projects-workspace-field" data-projects-custom hidden>
                                    <label class="form-field" for="projects-workspace-input">Pasta local no servidor</label>
                                    <div class="form-field projects-workspace-controls">
                                        <input type="text" id="projects-workspace-input" name="workspace" maxlength="4096" spellcheck="false">
                                        <button type="button" class="primary-button secondary-button catalog-icon-button" data-projects-browse-workspace
                                                aria-haspopup="dialog" aria-controls="projects-workspace-dialog"
                                                aria-label="Procurar pasta" title="Procurar pasta"><?= $icon('folder-search') ?></button>
                                    </div>
                                </div>
                                <button type="button" class="primary-button secondary-button" data-projects-validate data-portal-busy-button="keep-label">
                                    <span data-portal-busy-label aria-hidden="true"></span>Verificar diretório
                                </button>
                            </div>
                            <p class="projects-status" data-projects-workspace-feedback role="status"></p>
                            <p class="projects-status" data-projects-workspace-change hidden>A pasta atualizada valerá para os próximos trabalhos das conversas existentes.</p>
                        </fieldset>
                        <fieldset class="projects-fieldset">
                            <legend>Padrões do Codex</legend>
                            <div class="projects-options">
                                <label class="form-field"><span>Modelo</span><select name="model"><option value="">Herdar</option></select></label>
                                <label class="form-field"><span>Esforço de raciocínio</span><select name="reasoning_effort"><option value="">Herdar</option></select></label>
                                <label class="form-field"><span>Velocidade</span><select name="service_tier"><option value="">Herdar</option></select></label>
                            </div>
                            <p class="projects-status" data-projects-options-feedback role="status"></p>
                        </fieldset>
                        <label class="form-field">
                            <span>Instruções adicionais</span>
                            <textarea name="instructions" rows="4" maxlength="12000" spellcheck="false"></textarea>
                        </label>
                        <p class="projects-status" data-projects-form-feedback role="status"></p>
                    </div>
                </div>
                <footer class="form-footer">
                    <button type="button" class="primary-button secondary-button" data-projects-cancel>Cancelar</button>
                    <button type="submit" class="primary-button" data-portal-busy-button="keep-label">
                        <span data-portal-busy-label aria-hidden="true"></span>Salvar projeto
                    </button>
                </footer>
            </form>
        </dialog>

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

        <dialog id="projects-delete-dialog" data-portal-dialog data-projects-delete-dialog aria-labelledby="projects-delete-title"
                aria-describedby="projects-delete-description">
            <header class="panel-header">
                <?= $icon('delete') ?>
                <h2 id="projects-delete-title">Excluir projeto</h2>
            </header>
            <div class="portal-dialog-body">
                <p class="projects-confirm-description" id="projects-delete-description" data-projects-delete-description></p>
            </div>
            <form class="form-footer" method="dialog">
                <button type="submit" class="primary-button secondary-button" value="cancel" autofocus>Cancelar</button>
                <button type="submit" class="primary-button danger-button" value="delete">Excluir projeto</button>
            </form>
        </dialog>
        <?php
    },
    classes: 'catalog-panel projects-workspace',
    data: ['projects-workspace' => null, 'csrf' => $csrf, 'module' => '/' . $versionedAsset('projects.js')],
);
