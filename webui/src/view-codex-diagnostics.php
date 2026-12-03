<?php

declare(strict_types=1);

?>
<footer class="form-footer">
    <button class="primary-button secondary-button" type="button" data-codex-run-diagnostics
            aria-haspopup="dialog" aria-controls="codex-diagnostics">Executar diagnóstico</button>
</footer>
<dialog id="codex-diagnostics" data-portal-dialog aria-labelledby="codex-diagnostics-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="codex-diagnostics-title">Diagnóstico do Codex CLI</h2>
    </header>
    <div class="portal-dialog-body">
        <p class="portal-progress" data-codex-diagnostics-progress role="status" hidden></p>
        <dl class="detail-list detail-list-plain codex-diagnostics-list" data-codex-diagnostics-list></dl>
        <p class="codex-diagnostics-error" data-codex-diagnostics-error role="alert" hidden></p>
    </div>
    <form method="dialog" class="form-footer">
        <button class="primary-button secondary-button" type="submit" autofocus>Fechar</button>
        <button class="primary-button" type="button" data-codex-diagnostics-retry hidden>Tentar novamente</button>
    </form>
</dialog>
