<?php

declare(strict_types=1);

$instructionsUrl = $sectionUrl('developer-instructions');
$scope = array_filter(array_intersect_key($_GET, array_flip(['channel', 'scenario', 'project', 'conversation', 'query', 'participant'])),
    static fn ($value): bool => is_string($value) && strlen($value) <= 480);
$returnUrl = $instructionsUrl . ($scope === [] ? '' : '&' . http_build_query($scope));
$renderPageHeader('file', 'Developer Instructions');
?>
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('developer-instructions.css')) ?>">
<?php if ($instructionSource !== '') : ?>
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor-tools.css')) ?>">
<?php endif; ?>

<div id="developer-instructions" class="workspace-panels instructions-workspace" data-developer-instructions
     data-module="<?= $escape('/' . $versionedAsset('developer-instructions.js')) ?>"
     data-csrf="<?= $escape($csrf) ?>" data-file="<?= $escape($instructionSource) ?>">
<?php if ($instructionSource !== '') : ?>
    <?php $renderContentPanel('instructions-editor', 'file', 'Editar Markdown', static function () use ($escape, $returnUrl): void { ?>
        <div class="form-fields instructions-editor-body">
            <p class="form-field-hint instructions-path" data-instructions-path></p>
            <div class="skills-editor-modes instructions-toolbar" role="group" aria-label="Modo do editor" hidden>
                <button type="button" class="skills-tool-button" data-instructions-mode="md" aria-pressed="true">Markdown</button>
                <button type="button" class="skills-tool-button" data-instructions-mode="raw" aria-pressed="false">Bruto</button>
                <button type="button" class="skills-tool-button" data-instructions-find>Localizar</button>
            </div>
            <div class="skills-format-toolbar" data-instructions-format role="group" aria-label="Formatação Markdown" hidden></div>
            <div class="skills-code-surface" data-instructions-editor></div>
            <p class="skills-editor-notice" data-instructions-status role="status">Carregando arquivo…</p>
        </div>
        <footer class="form-footer">
            <a class="primary-button secondary-button" href="<?= $escape($returnUrl) ?>">Voltar à composição</a>
            <button class="primary-button secondary-button" type="button" data-instructions-reload hidden>Recarregar arquivo</button>
            <button class="primary-button" type="button" data-instructions-save disabled>Revisar e salvar</button>
        </footer>
    <?php }); ?>
<?php else : ?>
    <?php $renderContentPanel('instructions-composition', 'file', 'Composição por canal', static function () use ($renderDataTable, $instructionsUrl, $escape): void { ?>
        <form class="form-fields instructions-filters" data-instructions-scope>
            <label class="form-field"><span>Canal</span>
                <select name="channel">
                    <option value="web">Web</option>
                    <option value="telegram">Telegram</option>
                    <option value="console">Console Onmyōji</option>
                    <option value="event">Notificações</option>
                </select>
            </label>
            <label class="form-field" data-instructions-field="project" hidden><span>Projeto</span>
                <select name="project"><option value="">Sem projeto selecionado</option></select>
            </label>
            <label class="form-field" data-instructions-field="conversation" hidden><span>Conversa</span>
                <select name="conversation"><option value="">Sem conversa selecionada</option></select>
            </label>
            <label class="form-field" data-instructions-field="participant" hidden><span>Especialista e trabalho opcional</span>
                <select name="participant"><option value="">Shikigami da instância</option></select>
            </label>
            <label class="form-field" data-instructions-field="query" hidden><span>Buscar conversa</span>
                <input type="search" name="query" maxlength="120" autocomplete="off">
            </label>
            <label class="form-field" data-instructions-field="scenario" hidden><span>Cenário</span>
                <select name="scenario">
                    <option value="conversation" data-channel="telegram">Conversa comum</option>
                    <option value="telegram-event" data-channel="telegram">Evento no Telegram</option>
                    <option value="event" data-channel="event">Evento genérico</option>
                    <option value="mail-restricted" data-channel="event">Monitor de e-mail · análise restrita</option>
                    <option value="mail-full" data-channel="event">Monitor de e-mail · turno completo</option>
                </select>
            </label>
            <div class="instructions-toolbar">
                <button class="primary-button secondary-button" type="submit">Atualizar</button>
                <button class="primary-button" type="button" data-instructions-preview disabled>Visualizar composição</button>
            </div>
        </form>
        <p class="instructions-status form-field-hint" data-instructions-status role="status">Carregando composição…</p>
        <div class="instructions-steps" data-instructions-steps hidden>
            <?php $renderDataTable(['Ordem', 'Etapa e fonte', 'Estado', 'Ações'], static function (): void {},
                headingId: 'instructions-composition-title', classes: 'instructions-table', mobileCards: true); ?>
        </div>
        <div class="form-footer instructions-recovery" data-instructions-recovery hidden>
            <?php foreach (['onmyoji' => 'onmyoji.md', 'shikigami' => 'instructions.md', 'telegram-mcp' => 'telegram-mcp.md', 'telegram-contract' => 'telegram.md'] as $key => $file) : ?>
                <a class="primary-button secondary-button" href="<?= $escape($instructionsUrl . '&file=' . $key) ?>">Editar <?= $escape($file) ?></a>
            <?php endforeach; ?>
        </div>
    <?php }); ?>
    <dialog class="panel instructions-dialog" data-portal-dialog aria-labelledby="instructions-dialog-title">
        <?php $renderPanelHeading('instructions-dialog-title', 'file', 'Composição'); ?>
        <div class="portal-dialog-body form-fields">
            <p class="form-field-hint" data-instructions-dialog-detail></p>
            <ul class="instructions-checks" data-instructions-checks hidden></ul>
            <label class="form-field" data-instructions-jump hidden><span>Ir para etapa</span><select></select></label>
            <pre class="instructions-raw" data-instructions-raw tabindex="0" aria-label="Texto das instruções"></pre>
        </div>
        <footer class="form-footer">
            <span class="form-field-hint" data-instructions-copy-status role="status"></span>
            <button class="primary-button secondary-button" type="button" data-portal-close-dialog>Fechar</button>
            <button class="primary-button" type="button" data-instructions-copy>Copiar texto</button>
        </footer>
    </dialog>
<?php endif; ?>
</div>
