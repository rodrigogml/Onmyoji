<?php

declare(strict_types=1);

$renderContentPanel('codex-permissions', 'vault', 'Permissões de execução', static function (): void {
    ?>
    <form data-codex-permissions>
        <div class="form-fields codex-defaults-fields">
            <label class="form-field">
                <span>Sandbox</span>
                <select name="sandbox_mode" disabled></select>
            </label>
            <label class="form-field">
                <span>Política de aprovação</span>
                <select name="approval_policy" disabled></select>
            </label>
            <label class="form-field codex-permissions-directories">
                <span>Diretórios adicionais de escrita</span>
                <textarea name="additional_writable_directories" rows="4" spellcheck="false" autocapitalize="off"
                          autocomplete="off" aria-describedby="codex-permissions-directory-hint" disabled></textarea>
                <small id="codex-permissions-directory-hint">Informe um caminho por linha. O Codex aplica esta lista ao permitir escrita no workspace.</small>
            </label>
            <p class="codex-settings-status" data-codex-permissions-status role="status">Consultando permissões…</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit" data-portal-busy-button="keep-label" disabled>
                <span data-portal-busy-label aria-hidden="true"></span>Salvar permissões
            </button>
        </footer>
    </form>
    <?php
});
