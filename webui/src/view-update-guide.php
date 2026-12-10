<?php

declare(strict_types=1);

$guideStage = $updateGuide['stage'];
$guideMessage = $updateGuide['message'] ?? '';
$guideDialogTitle = ($updateGuide['dialogTitle'] ?? '') ?: 'Atualização do sistema';
$guideDialogMessage = ($updateGuide['dialogMessage'] ?? '') ?: $guideMessage;
$guideRevision = $updateGuide['revision'] ?? '';
$guideCanRun = ($updateGuide['canRun'] ?? false) === true;
$guideJob = $updateGuide['job'] ?? null;
$guideBusy = $guideStage === 'busy';
$guideCanPublish = ($updateGuide['canPublish'] ?? false) && ($updateGuide['publishRevision'] ?? '') !== '';
$guideDialog = 'update-local-review';
$guideControl = match ($guideStage) {
    'local' => ['id' => 'update:preserve-local', 'label' => 'Preservar alterações'],
    'publish' => ['id' => 'update:retry-push', 'label' => 'Tentar push novamente'],
    'merge' => ['id' => 'update:apply', 'label' => 'Incorporar atualização'],
    'restart' => ['id' => 'update:resume', 'label' => 'Reiniciar daemon'],
    default => null,
};
$guideActions = $guideCanRun ? ($updateGuide['actions'] ?? []) : [];
if ($guideCanRun && $guideActions === [] && $guideControl !== null) {
    $guideActions = [$guideControl + ['revision' => $guideRevision]];
}
if ($guideStage === 'recovery') {
    $guideActions = array_reverse($guideActions);
}
if (is_int($guideJob['finished'] ?? null) && in_array($guideJob['status'] ?? null, ['success', 'error'], true)) {
    $kind = $guideJob['status'] === 'success' ? 'success' : (($guideJob['kind'] ?? '') === 'cancelled' ? 'warning' : 'error');
    renderPortalMessage($kind, $guideJob['message'], 'update:job:' . $guideJob['id']);
}
?>
<?php $renderContentPanel('update-guide', 'update', $updateGuide['title'] ?? 'Atualização do sistema', static function () use (
    $guideBusy, $guideMessage, $updateGuide, $guideJob, $guideDialog, $sectionUrl, $csrf, $escape, $icon
): void { ?>
    <?php if (!$guideBusy) : ?>
        <div class="form-fields update-guide-state">
            <p class="update-local-requirements" role="status" data-update-guide-message><?= $escape($guideMessage) ?></p>
            <?php if (!empty($updateGuide['detail'])) : ?>
                <p class="update-local-requirements"><?= $escape($updateGuide['detail']) ?></p>
            <?php endif; ?>
        </div>
    <?php endif; ?>
    <?php require __DIR__ . '/view-update-progress.php'; ?>
    <footer class="form-footer update-guide-footer">
        <form id="form-update:refresh-controls" method="post" action="<?= $escape($sectionUrl('git')) ?>" data-portal-form>
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="">
            <input type="hidden" name="action" value="update:refresh">
            <button class="primary-button secondary-button" type="submit" id="update-refresh-button"
                    data-portal-busy-button<?= $guideBusy ? ' disabled' : '' ?>>
                <span>Consultar upstream</span>
                <span data-portal-busy-label>Verificando…</span>
            </button>
        </form>
        <button class="primary-button" id="update-guide-trigger" type="button" data-portal-busy-button
                <?php if (isset($guideJob['status'])) : ?>data-update-job="<?= $escape($guideJob['status']) ?>"<?php endif; ?>
                <?php if (!$guideBusy && ($updateGuide['canOpen'] ?? false)) : ?>
                    data-portal-show-dialog="<?= $escape($guideDialog) ?>" aria-haspopup="dialog" aria-controls="<?= $escape($guideDialog) ?>"
                <?php else : ?>
                    disabled
                <?php endif; ?>
                <?php if ($guideBusy) : ?>
                    aria-busy="true" data-portal-busy
                    data-update-step="<?= $escape($guideJob['step'] ?? '') ?>"
                <?php endif; ?>
        >
            <span><?= $updateGuide['restartOnly'] ? 'Reiniciar daemon' : 'Atualizar Shikigami' ?></span>
            <span data-portal-busy-label><?= $updateGuide['restartOnly'] ? 'Reiniciando…' : 'Atualizando…' ?></span>
        </button>
    </footer>
<?php }, data: ['update-guide' => $guideStage]); ?>

<?php if ($guideBusy) {
    return;
} ?>

<dialog id="<?= $escape($guideDialog) ?>" data-portal-dialog data-update-local-dialog data-update-guide-dialog
        data-update-guide-stage="<?= $escape($guideStage) ?>" aria-labelledby="update-guide-dialog-title">
    <?php $renderPanelHeading('update-guide-dialog-title', 'update', $guideDialogTitle); ?>
    <div class="portal-dialog-body">
        <div class="form-fields update-guide-state">
            <p class="update-local-requirements" data-update-guide-message><?= $escape($guideDialogMessage) ?></p>
            <?php if (!empty($updateGuide['detail'])) : ?>
                <p class="update-local-requirements"><?= $escape($updateGuide['detail']) ?></p>
            <?php endif; ?>
        </div>
        <?php foreach ($guideActions as $guideAction) : ?>
            <form class="form-fields update-local-form<?= in_array($guideStage, ['local', 'merge'], true) || isset($guideAction['description']) ? '' : ' update-guide-empty-form' ?>"
                  id="<?= $escape('form-' . $guideAction['id'] . '-controls') ?>" method="post"
                  action="<?= $escape($sectionUrl('git')) ?>" data-portal-form data-update-worktree-form
                  data-portal-pending="<?= $escape(match ($guideStage) {
                      'gitignore' => 'Sincronizando exclusões…',
                      'local' => 'Preservando alterações locais…',
                      'publish' => 'Enviando o commit ao origin…',
                      'merge' => 'Preparando a atualização…',
                      'restart' => 'Solicitando reinício do daemon…',
                      default => 'Retomando a atualização…',
                  }) ?>">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($guideAction['revision']) ?>">
                <input type="hidden" name="action" value="<?= $escape($guideAction['id']) ?>">
                <?php if ($guideStage === 'local') : ?>
                    <?php if (!empty($update['localChanges'])) : ?>
                        <?php require __DIR__ . '/view-update-changes.php'; ?>
                    <?php endif; ?>
                    <fieldset class="update-local-options">
                        <legend>Como preservar as alterações</legend>
                        <?php if ($guideCanPublish) : ?>
                            <input type="hidden" name="publish_revision" value="<?= $escape($updateGuide['publishRevision']) ?>">
                            <label>
                                <input type="radio" name="preservation" value="publish" checked>
                                <span><strong>Commit e push</strong><small>
                                    Envia as alterações e os commits locais pendentes para <strong><?= $escape($update['originRemote'] ?? 'origin') ?></strong>
                                    na branch <code><?= $escape($update['originBranch'] ?? '') ?></code>.
                                </small></span>
                            </label>
                        <?php elseif (!empty($updateGuide['publishBlocked'])) : ?>
                            <p class="update-local-requirements"><?= $escape($updateGuide['publishBlocked']) ?></p>
                        <?php endif; ?>
                        <label>
                            <input type="radio" name="preservation" value="commit">
                            <span><strong>Commit</strong><small>Grava as alterações no histórico Git local.</small></span>
                        </label>
                        <label>
                            <input type="radio" name="preservation" value="stash"<?= $guideCanPublish ? '' : ' checked' ?>>
                            <span><strong>Stash</strong><small>Guarda as alterações para reaplicar depois de incorporar a atualização.</small></span>
                        </label>
                        <label class="form-field update-local-commit-message">
                            <span>Mensagem do commit</span>
                            <input type="text" name="commit_message" maxlength="240"
                                   placeholder="<?= $escape($updateGuide['commitMessage'] ?? 'Configurações do Shikigami') ?>">
                        </label>
                    </fieldset>
                <?php elseif ($guideStage === 'merge') : ?>
                    <label class="form-field">
                        <span>Mensagem do merge</span>
                        <input type="text" name="merge_message" maxlength="240"
                               value="<?= $escape($updateGuide['mergeMessage'] ?? WEBUI_UPDATE_MERGE_MESSAGE) ?>">
                    </label>
                <?php endif; ?>
                <?php if (isset($guideAction['description'])) : ?>
                    <p class="update-local-requirements"><?= $escape($guideAction['description']) ?></p>
                <?php endif; ?>
            </form>
        <?php endforeach; ?>
    </div>
    <footer class="form-footer">
        <button class="primary-button secondary-button" type="button" data-portal-close-dialog autofocus><?= $guideStage === 'restart' ? 'Adiar' : 'Fechar' ?></button>
        <?php foreach ($guideActions as $guideAction) : ?>
            <?php
            $actionId = $guideAction['id'];
            $startsJob = in_array($actionId, ['update:apply', 'update:resume', 'update:restart-daemon'], true);
            $keepsBackup = $actionId === 'update:keep-backup' && count($guideActions) > 1;
            $buttonId = $startsJob ? 'update-guide-submit' : 'update-guide-submit-' . str_replace(':', '-', $actionId);
            ?>
            <button class="primary-button<?= $keepsBackup ? ' secondary-button' : '' ?>" type="submit"
                    form="<?= $escape('form-' . $actionId . '-controls') ?>" id="<?= $escape($buttonId) ?>"
                    <?= $startsJob ? 'data-portal-busy-button' : 'data-portal-busy-button="keep-label"' ?>>
                <?php if ($startsJob) : ?>
                    <span><?= $escape($guideAction['label']) ?></span>
                    <span data-portal-busy-label><?= $escape(WEBUI_UPDATE_JOB_STEPS['queued']) ?></span>
                <?php else : ?>
                    <span data-portal-busy-label aria-hidden="true"></span><?= $escape($guideAction['label']) ?>
                <?php endif; ?>
            </button>
        <?php endforeach; ?>
    </footer>
</dialog>
