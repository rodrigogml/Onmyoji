<?php

declare(strict_types=1);

$renderContentPanel('codex-executable', 'terminal', 'Configuração do executável', static function () use ($csrf, $escape, $icon, $instance): void {
    ?>
    <input type="hidden" data-codex-csrf value="<?= $escape($csrf) ?>">
    <dl class="detail-list detail-list-plain">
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
        <label class="form-field">
            <span>Executáveis disponíveis</span>
            <select data-codex-executables disabled>
                <option value="<?= $escape($instance['executable']) ?>"><?= $escape($instance['executable'] ?: 'Consultando executável configurado…') ?></option>
            </select>
        </label>
        <p class="codex-settings-status" data-codex-discovery-status role="status"></p>
        <p class="codex-settings-status" data-codex-executable-status role="status"></p>
        <p class="codex-settings-status" data-codex-update-progress role="status"></p>
    </div>
    <footer class="form-footer">
        <button class="primary-button secondary-button" type="button" data-codex-install
                aria-haspopup="dialog" aria-controls="codex-update-confirmation" disabled>
            Instalar cópia gerenciada
        </button>
        <button class="primary-button secondary-button" type="button" data-codex-update
                data-portal-busy-button="keep-label" aria-haspopup="dialog" aria-controls="codex-update-confirmation" disabled>
            <span data-portal-busy-label aria-hidden="true"></span>Atualizar Codex CLI
        </button>
        <button class="primary-button secondary-button" type="button" data-codex-discover data-portal-busy-button="keep-label" disabled>
            <span data-portal-busy-label aria-hidden="true"></span>Procurar
        </button>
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
            <button class="primary-button secondary-button" value="cancel" type="submit" autofocus>Cancelar</button>
            <button class="primary-button" value="save" type="submit">Confirmar e salvar</button>
        </form>
    </dialog>
    <dialog id="codex-update-confirmation" data-portal-dialog aria-labelledby="codex-update-confirmation-title">
        <header class="panel-header">
            <?= $icon('terminal') ?>
            <h2 id="codex-update-confirmation-title">Atualizar Codex CLI</h2>
        </header>
        <div class="portal-dialog-body">
            <dl class="detail-list" data-codex-update-plan hidden>
                <div class="detail-row" data-codex-update-row="current_path" hidden>
                    <dt>Executável configurado</dt>
                    <dd></dd>
                </div>
                <div class="detail-row" data-codex-update-row="current_version" hidden>
                    <dt>Versão configurada</dt>
                    <dd></dd>
                </div>
                <div class="detail-row" data-codex-update-row="target_path" hidden>
                    <dt>Executável após a atualização</dt>
                    <dd></dd>
                </div>
                <div class="detail-row" data-codex-update-row="target_version" hidden>
                    <dt>Versão disponível</dt>
                    <dd></dd>
                </div>
            </dl>
            <p class="codex-settings-status codex-confirm-status" data-codex-update-status role="status"></p>
        </div>
        <form class="form-footer" method="dialog">
            <button class="primary-button secondary-button" value="cancel" type="submit" autofocus>Cancelar</button>
            <button class="primary-button" value="update" type="submit" data-codex-update-submit
                    data-portal-busy-button="keep-label" disabled>
                <span data-portal-busy-label aria-hidden="true"></span>Confirmar atualização
            </button>
        </form>
    </dialog>
    <?php
});

$renderContentPanel('codex-defaults', 'sliders', 'Padrões para novas conversas', static function (): void {
    ?>
    <form data-codex-defaults>
        <div class="form-fields codex-settings-fields codex-defaults-fields">
            <label class="form-field">
                <span>Modelo padrão</span>
                <select name="model" disabled>
                    <option value="">Padrão do Codex CLI</option>
                </select>
            </label>
            <label class="form-field">
                <span>Esforço de raciocínio padrão</span>
                <select name="reasoning_effort" disabled>
                    <option value="">Padrão do modelo</option>
                </select>
            </label>
            <label class="form-field">
                <span>Velocidade padrão</span>
                <select name="service_tier" disabled>
                    <option value="">Padrão</option>
                </select>
                <small data-codex-speed-note hidden>Velocidades mais altas podem usar mais franquia.</small>
            </label>
            <label class="form-field">
                <span>Comentários</span>
                <select name="show_comments" disabled>
                    <option value="false">Desativados</option>
                    <option value="true">Ativados</option>
                </select>
            </label>
            <label class="form-field">
                <span>Raciocínio</span>
                <select name="reasoning_summary" disabled>
                    <option value="none">Desativado</option>
                    <option value="auto">Automático</option>
                    <option value="concise">Conciso</option>
                    <option value="detailed">Detalhado</option>
                </select>
            </label>
            <label class="form-field">
                <span>Execução</span>
                <select name="show_execution" disabled>
                    <option value="false">Desativada</option>
                    <option value="true">Ativada</option>
                </select>
            </label>
            <p class="codex-settings-status" data-codex-defaults-status role="status">Consultando modelos…</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" type="button" data-codex-retry hidden>Tentar novamente</button>
            <button class="primary-button" type="submit" disabled>Salvar padrões</button>
        </footer>
    </form>
    <?php
});
