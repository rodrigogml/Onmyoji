<?php

declare(strict_types=1);

$localChanges = $update['localChanges'] ?? [];
$localChangeCount = $update['localChangesCount'] ?? count($localChanges);
$localChangesUnavailable = ($update['localChangesUnavailable'] ?? false) === true;
$hasChanges = !$localChangesUnavailable && $localChangeCount > 0 && $localChanges !== [];
$updateDialogId = 'update-local-changes-review';
$updateControlsId = 'form-update:publish-local-controls';
$originRemote = $update['originRemote'] ?? '';
$originBranch = $update['originBranch'] ?? '';
$publishRevision = $update['publishRevision'] ?? '';
$guideStage = $updateGuide['stage'] ?? '';
$publishBlocked = $guideStage === 'busy' ? 'Aguarde a conclusão da atualização antes de publicar alterações.' : ($update['publishBlocked'] ?? '');
$pendingPublishRevision = in_array($guideStage, ['publish', 'busy'], true) ? '' : ($update['pendingPublish']['revision'] ?? '');
$canPublish = $publishRevision !== '' && $publishBlocked === ''
    && $originRemote !== '' && $originBranch !== '';
?>
<section class="panel settings-form" aria-labelledby="<?= $escape($updateDialogId . '-card-title') ?>">
    <header class="panel-header">
        <?= $icon('git') ?>
        <h2 id="<?= $escape($updateDialogId . '-card-title') ?>"><?= $escape($form['title']) ?></h2>
    </header>
    <div class="form-fields">
        <span data-update-local-count>
            <?= $localChangesUnavailable ? 'Não foi possível contar os arquivos locais.' : 'Arquivos com alterações locais: ' . $escape($localChangeCount) ?>
        </span>
        <?php if ($pendingPublishRevision !== '') : ?>
            <p class="update-local-requirements" id="update-push-retry-note">O commit está salvo e aguarda envio ao origin.</p>
        <?php endif; ?>
    </div>
    <footer class="form-footer">
        <button class="primary-button update-local-review-trigger" id="<?= $escape($updateDialogId . '-trigger') ?>" type="button"
            <?php if ($hasChanges) : ?>
                data-portal-show-dialog="<?= $escape($updateDialogId) ?>" aria-haspopup="dialog" aria-controls="<?= $escape($updateDialogId) ?>"
            <?php else : ?>
                disabled
            <?php endif; ?>
        ><?= $escape($form['submit']) ?></button>
        <?php if ($pendingPublishRevision !== '') : ?>
            <form id="form-update:retry-push-controls" method="post" action="<?= $escape($sectionUrl('git')) ?>"
                  data-portal-form data-portal-pending="Tentando enviar o commit ao origin…">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($pendingPublishRevision) ?>">
                <input type="hidden" name="action" value="update:retry-push">
                <button class="primary-button" type="submit" aria-describedby="update-push-retry-note">Tentar push novamente</button>
            </form>
        <?php endif; ?>
    </footer>
</section>

<?php if (!$hasChanges) {
    return;
} ?>

<dialog id="<?= $escape($updateDialogId) ?>" data-portal-dialog data-update-local-dialog
        aria-labelledby="<?= $escape($updateDialogId . '-title') ?>">
    <header class="panel-header">
        <?= $icon('git') ?>
        <h2 id="<?= $escape($updateDialogId . '-title') ?>">Revisar alterações locais</h2>
    </header>
    <div class="portal-dialog-body">
        <?php if ($canPublish) : ?>
        <form class="form-fields update-local-form" id="<?= $escape($updateControlsId) ?>" method="post"
              action="<?= $escape($sectionUrl('git')) ?>" data-portal-form data-update-worktree-form
              data-portal-pending="Salvando o commit e enviando ao origin…">
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="<?= $escape($publishRevision) ?>">
            <input type="hidden" name="action" value="update:publish-local">
        <?php else : ?>
        <div class="form-fields update-local-form">
        <?php endif; ?>
            <?php require __DIR__ . '/view-update-changes.php'; ?>
            <?php if ($canPublish) : ?>
                <div id="update-local-publish-destination" class="update-local-publish-target">
                    <p class="update-local-requirements">Destino do push <strong><?= $escape($originRemote) ?></strong> · branch <code><?= $escape($originBranch) ?></code></p>
                    <p class="update-local-requirements">O push também envia commits locais anteriores que ainda estão ausentes no destino.</p>
                </div>
                <label class="update-local-publish-message">
                    <span>Mensagem do commit</span>
                    <input name="commit_message" maxlength="240" aria-describedby="update-local-publish-destination"
                           placeholder="<?= $escape($update['defaultCommitMessage'] ?? 'Configurações do Shikigami') ?>">
                </label>
            <?php else : ?>
                <p class="update-local-requirements"><?= $escape($publishBlocked ?: 'A publicação destas alterações está indisponível. Verifique o origin e a branch de destino.') ?></p>
            <?php endif; ?>
        <?php if ($canPublish) : ?>
        </form>
        <?php else : ?>
        </div>
        <?php endif; ?>
    </div>
    <footer class="form-footer">
        <button class="primary-button update-local-cancel" type="button" data-portal-close-dialog autofocus>Fechar</button>
        <?php if ($canPublish) : ?>
            <button class="primary-button" type="submit" form="<?= $escape($updateControlsId) ?>">Commit e push</button>
        <?php endif; ?>
    </footer>
</dialog>
