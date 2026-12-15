<?php

declare(strict_types=1);

?>
<div data-browser-settings data-browser-csrf="<?= $escape($csrf) ?>">
    <?php $renderContentPanel('browser-runtime', 'globe', 'Disponibilidade', static function (): void { ?>
        <p data-browser-settings-status role="status">Consultando o Gateway…</p>
        <div class="form-fields">
            <label class="browser-check"><input type="checkbox" data-browser-enabled disabled> Habilitar navegador</label>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-browser-reload>Atualizar</button>
            <button class="primary-button" type="button" data-browser-save disabled>Salvar configuração</button>
        </footer>
    <?php }); ?>
    <?php $renderContentPanel('browser-projects', 'projects', 'Acesso por projeto', static function (): void { ?>
        <div class="form-fields" data-browser-project-fields hidden>
            <label class="form-field"><span>Projeto</span><select data-browser-project></select></label>
            <label class="browser-check"><input type="checkbox" data-browser-public> Permitir navegação em sites públicos</label>
            <fieldset class="browser-fieldset">
                <legend>Portais autorizados</legend>
                <div data-browser-grants></div>
            </fieldset>
        </div>
        <p data-browser-project-empty hidden>Crie um projeto ativo para conceder acesso.</p>
    <?php }); ?>
    <?php $renderContentPanel('browser-portals', 'key', 'Portais e autenticação', static function (): void { ?>
        <div class="form-fields">
            <label class="form-field"><span>Portal</span><select data-browser-portal></select></label>
        </div>
        <div class="form-footer">
            <button class="primary-button secondary-button" type="button" data-browser-add-portal disabled>Novo portal</button>
            <button class="primary-button secondary-button" type="button" data-browser-test disabled>Testar login</button>
            <button class="primary-button secondary-button" type="button" data-browser-delete-portal disabled>Excluir portal</button>
        </div>
        <form data-browser-portal-form hidden>
            <div class="form-fields">
                <label class="form-field"><span>Identificador</span>
                    <input name="id" required pattern="[a-z][a-z0-9_\-]{0,63}" maxlength="64">
                </label>
                <label class="form-field"><span>Nome do portal</span><input name="label" required maxlength="120"></label>
                <label class="form-field"><span>Endereço inicial HTTPS</span><input type="url" name="url" required maxlength="4096"></label>
                <label class="form-field"><span>Origens HTTPS autorizadas, uma por linha</span><textarea name="origins" rows="3" required></textarea></label>
                <label class="form-field"><span>Autenticação do agente</span><select name="policy">
                    <option value="approval">Com aprovação</option><option value="automatic">Automática</option>
                </select></label>
            </div>
            <fieldset class="browser-fieldset">
                <legend>Credenciais KeePass</legend>
                <p><a href="?section=keepass" target="_blank" rel="noopener">Desbloquear Cofres KeePass</a> para selecionar entradas.</p>
                <button class="primary-button secondary-button" type="button" data-browser-load-vaults>Carregar cofres</button>
                <div class="form-fields">
                    <label class="form-field"><span>Cofre de usuário e senha</span><select name="login_profile"></select></label>
                    <label class="form-field"><span>Entrada de usuário e senha</span><select name="login_entry"></select></label>
                    <label class="form-field"><span>Cofre do TOTP (entrada separada)</span><select name="totp_profile"></select></label>
                    <label class="form-field"><span>Entrada TOTP separada (opcional)</span><select name="totp_entry"></select></label>
                </div>
            </fieldset>
            <fieldset class="browser-fieldset">
                <legend>Etapas de login</legend>
                <div data-browser-steps></div>
                <button class="primary-button secondary-button" type="button" data-browser-add-step>Adicionar etapa</button>
                <div class="browser-target" data-browser-success></div>
            </fieldset>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-browser-preview>Abrir prévia</button>
                <button class="primary-button" type="submit">Salvar portal</button>
            </footer>
        </form>
        <p data-browser-portal-status role="status"></p>
    <?php }); ?>
    <?php $renderContentPanel('browser-audit', 'notes', 'Autenticações recentes', static function (): void { ?>
        <p data-browser-audit-empty>Nenhuma autenticação registrada.</p>
        <ul class="browser-audit" data-browser-audit></ul>
    <?php }); ?>
    <dialog class="browser-dialog" data-browser-preview-dialog aria-labelledby="browser-preview-title">
        <header class="panel-header"><h2 id="browser-preview-title">Prévia do portal</h2></header>
        <div class="portal-dialog-body">
            <p data-browser-pick-help role="status"></p>
            <?php require __DIR__ . '/browser-viewport.php'; ?>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="button" data-browser-browse-preview>Navegar na prévia</button>
                <button class="primary-button" type="button" data-browser-view-close>Fechar</button>
            </footer>
        </div>
    </dialog>
</div>
