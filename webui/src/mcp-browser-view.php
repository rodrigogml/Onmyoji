<?php

declare(strict_types=1);

$browserBusy = static function (string $label, string $attribute, string $style = 'secondary-button'): void { ?>
    <button class="primary-button <?= $style ?>" type="button" <?= $attribute ?> data-portal-busy-button="keep-label" disabled>
        <span data-portal-busy-label aria-hidden="true"></span><?= $label ?>
    </button>
<?php };
?>
<div data-browser-settings data-browser-csrf="<?= $escape($csrf) ?>">
    <?php $renderContentPanel('browser-runtime', 'globe', 'Estado do navegador', static function () use ($browserBusy): void { ?>
        <dl class="detail-list detail-list-plain" data-browser-diagnostics hidden>
            <div class="detail-row"><dt>Sistema</dt><dd data-browser-windows></dd></div>
            <div class="detail-row"><dt>Navegador</dt><dd data-browser-engine></dd></div>
            <div class="detail-row"><dt>Playwright</dt><dd data-browser-playwright></dd></div>
            <div class="detail-row"><dt>SDK MCP</dt><dd data-browser-mcp></dd></div>
            <div class="detail-row"><dt>Conversas Web</dt><dd data-browser-conversations></dd></div>
            <div class="detail-row"><dt>Navegador do agente</dt><dd data-browser-state></dd></div>
        </dl>
        <p class="form-fields" data-browser-next hidden></p>
        <p class="form-fields" data-browser-settings-status role="status">Consultando o Gateway…</p>
        <p class="form-fields" data-browser-job-status role="status" hidden></p>
        <footer class="form-footer browser-actions">
            <a class="primary-button secondary-button" href="?section=daemon" data-browser-daemon hidden>Abrir Daemon</a>
            <a class="primary-button secondary-button" href="?section=codex" data-browser-codex hidden>Abrir Codex CLI</a>
            <button class="primary-button secondary-button" type="button" data-browser-reload>Atualizar estado</button>
            <?php $browserBusy('Testar navegador', 'data-browser-check hidden'); ?>
            <?php $browserBusy('Preparar navegador', 'data-browser-prepare hidden', ''); ?>
            <?php $browserBusy('Ativar navegador', 'data-browser-toggle hidden', ''); ?>
        </footer>
    <?php }); ?>
    <?php $renderContentPanel('browser-projects', 'projects', 'Acesso por projeto', static function () use ($browserBusy): void { ?>
        <div class="form-fields" data-browser-project-fields hidden>
            <label class="form-field"><span>Projeto</span><select data-browser-project></select></label>
            <label class="switch-field"><span>Permitir navegação em sites públicos</span><input type="checkbox" data-browser-public></label>
            <fieldset class="browser-fieldset" data-browser-grants-fieldset hidden>
                <legend>Portais autorizados</legend>
                <div data-browser-grants></div>
            </fieldset>
            <p class="form-field-hint" data-browser-grants-empty hidden>Para usar um site com login, adicione um portal no catálogo abaixo.</p>
        </div>
        <p class="form-fields" data-browser-project-empty hidden>Crie um projeto para conceder acesso ao navegador.</p>
        <p class="form-fields" data-browser-project-status role="status" hidden></p>
        <footer class="form-footer browser-actions" data-browser-project-actions hidden>
            <a class="primary-button secondary-button" href="?section=projetos" data-browser-create-project hidden>Abrir Projetos</a>
            <a class="primary-button secondary-button" data-browser-open-project hidden>Abrir conversas</a>
            <?php $browserBusy('Salvar acesso', 'data-browser-save-grant', ''); ?>
        </footer>
    <?php }); ?>
    <?php $renderContentPanel('browser-portals', 'key', 'Portais com login', static function () use ($icon, $renderDataTable): void { ?>
        <p class="form-fields" data-browser-portal-empty hidden>Adicione um portal para vincular credenciais do KeePass e definir como o agente entra.</p>
        <?php $renderDataTable(['Portal', 'Autenticação', 'Ações'], static function (): void {},
            headingId: 'browser-portals-title', classes: 'catalog-table', frameClasses: 'catalog-table-frame',
            data: ['browser-portal-table' => null], mobileCards: true); ?>
        <p class="form-fields" data-browser-portal-status role="status" hidden></p>
        <footer class="form-footer catalog-footer">
            <button class="primary-button" type="button" data-browser-add-portal aria-haspopup="dialog" disabled><?= $icon('plus') ?> Novo portal</button>
        </footer>
        <template data-browser-portal-row>
            <tr role="row">
                <th scope="row" role="rowheader"><span data-browser-row-name></span><small class="catalog-row-detail" data-browser-row-origin></small></th>
                <td role="cell" data-browser-row-policy></td>
                <td role="cell">
                    <div class="catalog-row-actions">
                        <button class="primary-button secondary-button catalog-icon-button" type="button" data-browser-row-edit aria-haspopup="dialog"><?= $icon('edit') ?></button>
                        <button class="primary-button secondary-button catalog-icon-button" type="button" data-browser-row-test data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $icon('test') ?></button>
                        <button class="primary-button danger-button catalog-icon-button" type="button" data-browser-row-delete aria-haspopup="dialog"><?= $icon('delete') ?></button>
                    </div>
                </td>
            </tr>
        </template>
    <?php }, classes: 'catalog-panel'); ?>
    <?php $renderContentPanel('browser-audit', 'activity', 'Autenticações recentes', static function () use ($renderDataTable): void { ?>
        <p class="form-fields" data-browser-audit-empty>Nenhuma autenticação registrada.</p>
        <?php $renderDataTable(['Portal', 'Projeto', 'Data', 'Resultado'], static function (): void {},
            headingId: 'browser-audit-title', classes: 'catalog-table', frameClasses: 'catalog-table-frame',
            data: ['browser-audit-table' => null]); ?>
    <?php }, classes: 'catalog-panel'); ?>
    <dialog class="browser-dialog browser-editor" data-browser-editor data-portal-dialog data-portal-fit-viewport aria-labelledby="browser-editor-title">
        <header class="panel-header"><?= $icon('key') ?><h2 id="browser-editor-title" data-browser-editor-title>Novo portal</h2></header>
        <div class="portal-dialog-body">
            <form id="browser-portal-form" data-browser-portal-form autocomplete="off">
                <div class="form-fields">
                    <label class="form-field"><span>Nome do portal</span><input name="label" required maxlength="120"></label>
                    <label class="form-field"><span>Endereço de entrada</span><input type="url" name="url" required maxlength="4096" placeholder="https://portal.exemplo.com"></label>
                    <label class="form-field"><span>Autenticação do agente</span><select name="policy">
                        <option value="approval">Com aprovação</option><option value="automatic">Automática</option>
                    </select></label>
                    <label class="form-field"><span>Autorizar ao salvar</span><select name="project"></select></label>
                    <details class="browser-options">
                        <summary>Identificador e origens autorizadas</summary>
                        <label class="form-field"><span>Identificador</span>
                            <input name="id" pattern="[a-z][a-z0-9_\-]{0,63}" maxlength="64">
                            <small class="form-field-hint">O nome gera o identificador quando o campo fica vazio.</small>
                        </label>
                        <label class="form-field"><span>Origens HTTPS autorizadas</span><textarea name="origins" rows="3"></textarea>
                            <small class="form-field-hint">A origem do endereço de entrada é incluída automaticamente. Adicione um endereço por linha, incluindo o provedor de login quando houver redirecionamento.</small>
                        </label>
                    </details>
                </div>
                <fieldset class="browser-fieldset">
                    <legend>Credenciais KeePass</legend>
                    <div class="browser-actions">
                        <a class="primary-button secondary-button" href="?section=keepass" target="_blank" rel="noopener">Abrir cofres KeePass</a>
                        <button class="primary-button secondary-button" type="button" data-browser-load-vaults>Carregar cofres</button>
                    </div>
                    <div class="form-fields">
                        <label class="form-field"><span>Cofre de usuário e senha</span><select name="login_profile"></select></label>
                        <label class="form-field"><span>Entrada de usuário e senha</span><select name="login_entry"></select></label>
                        <label class="form-field"><span>Cofre do TOTP (opcional)</span><select name="totp_profile"></select></label>
                        <label class="form-field"><span>Entrada TOTP separada (opcional)</span><select name="totp_entry"></select></label>
                    </div>
                </fieldset>
                <fieldset class="browser-fieldset">
                    <legend>Etapas de login</legend>
                    <p class="form-field-hint">Abra a prévia para apontar os campos, os botões e o elemento que indica que o login terminou.</p>
                    <button class="primary-button secondary-button" type="button" data-browser-preview aria-haspopup="dialog">Abrir prévia</button>
                    <div data-browser-steps></div>
                    <button class="primary-button secondary-button" type="button" data-browser-add-step>Adicionar etapa</button>
                    <div data-browser-success></div>
                </fieldset>
                <p data-browser-editor-status role="status" hidden></p>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-browser-editor-close>Cancelar</button>
            <button type="submit" form="browser-portal-form" class="primary-button" data-browser-save-portal data-portal-busy-button="keep-label">
                <span data-portal-busy-label aria-hidden="true"></span>Salvar portal
            </button>
        </footer>
    </dialog>
    <dialog data-browser-delete-dialog data-portal-dialog aria-labelledby="browser-delete-title">
        <header class="panel-header"><h2 id="browser-delete-title">Excluir portal</h2></header>
        <div class="portal-dialog-body"><p data-browser-delete-message></p><p data-browser-delete-status role="status" hidden></p></div>
        <form class="form-footer" method="dialog">
            <button class="primary-button secondary-button" value="cancel">Cancelar</button>
            <button class="primary-button danger-button" type="button" data-browser-delete-portal>Excluir portal</button>
        </form>
    </dialog>
    <dialog class="browser-dialog" data-browser-preview-dialog aria-labelledby="browser-preview-title">
        <header class="panel-header"><h2 id="browser-preview-title">Prévia do portal</h2></header>
        <div class="portal-dialog-body">
            <label class="form-field"><span>Ação ao clicar na página</span><select data-browser-pick-target></select></label>
            <p data-browser-pick-help role="status"></p>
            <?php require __DIR__ . '/browser-viewport.php'; ?>
        </div>
        <footer class="form-footer"><button class="primary-button" type="button" data-browser-view-close>Voltar ao cadastro</button></footer>
    </dialog>
</div>
