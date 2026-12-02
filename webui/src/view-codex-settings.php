<?php

declare(strict_types=1);

?>
<section class="panel" id="codex-executable" aria-labelledby="codex-executable-title" data-codex-csrf="<?= $escape($csrf) ?>">
    <header class="panel-header">
        <?= $icon('terminal') ?>
        <h2 id="codex-executable-title">Configuração do executável</h2>
    </header>
    <dl class="detail-list">
        <div class="detail-row">
            <dt>Executável configurado</dt>
            <dd data-codex-active-path><?= $escape($instance['executable'] ?: 'Não configurado') ?></dd>
        </div>
        <div class="detail-row">
            <dt>Versão configurada</dt>
            <dd data-codex-active-version>—</dd>
        </div>
    </dl>
    <div class="form-fields codex-settings-fields">
        <label class="codex-settings-field">
            <span>Executáveis disponíveis</span>
            <select data-codex-executables disabled>
                <option value="">Procure os executáveis primeiro</option>
            </select>
        </label>
        <p class="codex-settings-status" data-codex-discovery-status role="status"></p>
        <p class="codex-settings-status" data-codex-executable-status role="status"></p>
    </div>
    <footer class="form-footer">
        <button class="primary-button codex-settings-secondary" type="button" data-codex-discover disabled>Procurar</button>
        <button class="primary-button" type="button" data-codex-review aria-haspopup="dialog"
                aria-controls="codex-executable-confirmation" disabled>Salvar</button>
    </footer>
    <dialog id="codex-executable-confirmation" data-portal-dialog aria-labelledby="codex-executable-confirmation-title">
        <header class="panel-header">
            <?= $icon('terminal') ?>
            <h2 id="codex-executable-confirmation-title">Usar este executável do Codex CLI?</h2>
        </header>
        <div class="portal-dialog-body">
            <dl class="detail-list">
                <div class="detail-row">
                    <dt>Caminho</dt>
                    <dd data-codex-confirm-path></dd>
                </div>
                <div class="detail-row">
                    <dt>Versão</dt>
                    <dd data-codex-confirm-version></dd>
                </div>
            </dl>
            <p class="codex-settings-status codex-confirm-status" data-codex-confirm-status role="status"></p>
        </div>
        <form class="form-footer" method="dialog">
            <button class="primary-button codex-settings-secondary" value="cancel" type="submit" autofocus>Cancelar</button>
            <button class="primary-button" value="save" type="submit">Confirmar e salvar</button>
        </form>
    </dialog>
</section>

<section class="panel" id="codex-defaults" aria-labelledby="codex-defaults-title">
    <header class="panel-header">
        <?= $icon('sliders') ?>
        <h2 id="codex-defaults-title">Padrões para novas conversas</h2>
    </header>
    <form data-codex-defaults>
        <div class="form-fields codex-settings-fields codex-defaults-fields">
            <label class="codex-settings-field">
                <span>Modelo padrão</span>
                <select name="model" disabled>
                    <option value="">Padrão do Codex CLI</option>
                </select>
            </label>
            <label class="codex-settings-field">
                <span>Esforço de raciocínio padrão</span>
                <select name="reasoning_effort" disabled>
                    <option value="">Padrão do modelo</option>
                </select>
            </label>
            <p class="codex-settings-status" data-codex-defaults-status role="status">Consultando modelos e esforços…</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button codex-settings-secondary" type="button" data-codex-retry hidden>Tentar novamente</button>
            <button class="primary-button" type="submit" disabled>Salvar padrões</button>
        </footer>
    </form>
</section>
