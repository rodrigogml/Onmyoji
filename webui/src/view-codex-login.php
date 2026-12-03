<?php

declare(strict_types=1);

?>
<dialog id="codex-account-login" data-portal-dialog aria-labelledby="codex-account-login-title">
    <header class="panel-header">
        <?= $icon('code') ?>
        <h2 id="codex-account-login-title" tabindex="-1">Fazer login no Codex</h2>
    </header>
    <div class="portal-dialog-body codex-login-body">
        <p class="codex-usage-status" data-codex-login-status role="status"></p>
        <div data-codex-login-device hidden>
            <p>Abra a página da OpenAI e informe o código temporário.</p>
            <div class="codex-login-code">
                <input type="text" data-codex-login-code aria-label="Código de autorização" readonly
                       autocomplete="off" spellcheck="false">
                <button class="primary-button secondary-button" type="button" data-codex-login-copy
                        aria-label="Copiar código de autorização">Copiar</button>
            </div>
            <p class="codex-usage-status codex-login-copy-status" data-codex-login-copy-status role="status"></p>
            <a class="primary-button codex-login-link" data-codex-login-link
               target="_blank" rel="noopener noreferrer">Abrir autorização da OpenAI</a>
        </div>
        <p class="codex-login-error" data-codex-login-error role="alert" hidden></p>
    </div>
    <form class="form-footer" method="dialog">
        <input type="hidden" data-codex-login-csrf value="<?= $escape($csrf) ?>">
        <button class="primary-button secondary-button" type="button" data-codex-login-dismiss autofocus>Fechar</button>
        <button class="primary-button secondary-button" type="button" data-codex-login-cancel hidden>Cancelar autorização</button>
        <button class="primary-button" type="button" data-codex-login-retry hidden>Tentar novamente</button>
    </form>
</dialog>
<dialog id="codex-account-logout" data-portal-dialog aria-labelledby="codex-account-logout-title">
    <header class="panel-header">
        <?= $icon('alert') ?>
        <h2 id="codex-account-logout-title">Desconectar conta do Codex?</h2>
    </header>
    <div class="portal-dialog-body codex-login-body">
        <p>Esta ação encerra o login do Codex nesta instância. A conta é compartilhada pelas conversas Web, pelo Telegram e pelo Codex CLI da instância.</p>
        <p class="codex-usage-status" data-codex-logout-status role="status"></p>
        <p class="codex-login-error" data-codex-logout-error role="alert" hidden></p>
    </div>
    <form class="form-footer" method="dialog">
        <button class="primary-button secondary-button" type="submit" value="cancel" data-codex-logout-cancel autofocus>Cancelar</button>
        <button class="primary-button secondary-button" type="button" data-codex-logout-check hidden>Consultar andamento</button>
        <button class="primary-button danger-button" type="submit" value="confirm" data-codex-logout-confirm
                data-portal-busy-button="keep-label">
            <span data-portal-busy-label aria-hidden="true"></span>Desconectar
        </button>
    </form>
</dialog>
