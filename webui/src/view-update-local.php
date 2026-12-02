<?php

declare(strict_types=1);

$updateReview = $form['id'] === 'update:review-local';
$localChanges = $update['localChanges'] ?? [];
$localChangeCount = $update['localChangesCount'] ?? count($localChanges);
$localChangesUnavailable = ($update['localChangesUnavailable'] ?? false) === true;
$hasChanges = !$localChangesUnavailable && $localChangeCount > 0 && $localChanges !== [];
$updateDialogId = $updateReview ? 'update-local-changes-review' : 'update-local-review';
$updateControlsId = $updateReview ? 'form-update:publish-local-controls' : 'form-update:apply-controls';
$originRemote = $update['originRemote'] ?? '';
$originBranch = $update['originBranch'] ?? '';
$publishRevision = $update['publishRevision'] ?? '';
$publishBlocked = $update['publishBlocked'] ?? '';
$pendingPublishRevision = $updateReview ? ($update['pendingPublish']['revision'] ?? '') : '';
$canPublish = $updateReview && $publishRevision !== '' && $publishBlocked === ''
    && $originRemote !== '' && $originBranch !== '';
$hasUpdateForm = !$updateReview || $canPublish;
$updateDescription = $form['description'] ?? null;
$updateChangeLabel = static fn (string $flag): string => match ($flag) {
    'M' => 'Modificado',
    'A' => 'Adicionado',
    'D' => 'Excluído',
    'R' => 'Renomeado',
    'C' => 'Copiado',
    'T' => 'Tipo alterado',
    'U' => 'Em conflito',
    '?' => 'Não rastreado',
    '', ' ' => '—',
    default => $flag,
};
?>
<section class="panel settings-form" aria-labelledby="<?= $escape($updateDialogId . '-card-title') ?>">
    <header class="panel-header">
        <?= $icon('git') ?>
        <h2 id="<?= $escape($updateDialogId . '-card-title') ?>"><?= $escape($form['title']) ?></h2>
    </header>
    <?php if ($updateReview) : ?>
        <div class="form-fields">
            <span data-update-local-count>
                <?= $localChangesUnavailable ? 'Não foi possível contar os arquivos locais.' : 'Arquivos com alterações locais: ' . $escape($localChangeCount) ?>
            </span>
            <?php if ($pendingPublishRevision !== '') : ?>
                <p class="update-local-requirements" id="update-push-retry-note">O commit está salvo e aguarda envio ao origin.</p>
            <?php endif; ?>
        </div>
    <?php endif; ?>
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
        <h2 id="<?= $escape($updateDialogId . '-title') ?>"><?= $updateReview ? 'Revisar alterações locais' : 'Preservar alterações locais' ?></h2>
    </header>
    <div class="portal-dialog-body">
        <?php if ($hasUpdateForm) : ?>
        <form class="form-fields update-local-form" id="<?= $escape($updateControlsId) ?>" method="post"
              action="<?= $escape($sectionUrl('git')) ?>" data-portal-form data-update-worktree-form
              data-portal-pending="<?= $updateReview ? 'Salvando o commit e enviando ao origin…' : 'Preservando alterações e atualizando Shikigami…' ?>">
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="<?= $escape($updateReview ? $publishRevision : ($form['revision'] ?? $revision)) ?>">
            <input type="hidden" name="action" value="<?= $updateReview ? 'update:publish-local' : 'update:apply' ?>">
        <?php else : ?>
        <div class="form-fields update-local-form">
        <?php endif; ?>
            <table data-update-local-changes class="update-local-changes">
                <caption>Alterações encontradas pelo Git</caption>
                <thead>
                    <tr><th scope="col">Caminho</th><th scope="col">Preparado</th><th scope="col">Diretório de trabalho</th></tr>
                </thead>
                <tbody>
                    <?php foreach ($localChanges as $change) : ?>
                        <tr data-update-local-path>
                            <th scope="row">
                                <code><?= $escape($change['path']) ?></code>
                                <?php if (!empty($change['originalPath'])) : ?>
                                    <small>Origem <code><?= $escape($change['originalPath']) ?></code></small>
                                <?php endif; ?>
                            </th>
                            <td><?= $escape($updateChangeLabel($change['staged'])) ?></td>
                            <td><?= $escape($updateChangeLabel($change['untracked'] ? '?' : $change['unstaged'])) ?></td>
                        </tr>
                    <?php endforeach; ?>
                </tbody>
            </table>
            <?php if ($updateReview) : ?>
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
            <?php else : ?>
            <fieldset class="update-local-options">
                <legend>Como preservar as alterações</legend>
                <label>
                    <input type="radio" name="preservation" value="stash" checked>
                    <span><strong>Stash temporário</strong><small>Reaplica as alterações após atualizar, incluindo a área de preparação.</small></span>
                </label>
                <label>
                    <input type="radio" name="preservation" value="commit">
                    <span><strong>Commit local de backup</strong><small>Salva as alterações no histórico Git desta instância, sem publicar em um remoto.</small></span>
                </label>
                <label class="update-local-commit-message">
                    <span>Mensagem do commit</span>
                    <input name="commit_message" maxlength="240" placeholder="<?= $escape($update['defaultCommitMessage'] ?? 'Preserva alterações locais antes da atualização') ?>">
                </label>
            </fieldset>
            <?php endif; ?>
            <?php if ($updateDescription !== null) : ?>
                <p class="update-local-requirements"><?= $escape($updateDescription) ?></p>
            <?php endif; ?>
        <?php if ($hasUpdateForm) : ?>
        </form>
        <?php else : ?>
        </div>
        <?php endif; ?>
    </div>
    <footer class="form-footer">
        <button class="primary-button update-local-cancel" type="button" data-portal-close-dialog autofocus><?= $updateReview ? 'Fechar' : 'Cancelar' ?></button>
        <?php if ($canPublish) : ?>
            <button class="primary-button" type="submit" form="<?= $escape($updateControlsId) ?>">Commit e push</button>
        <?php elseif (!$updateReview) : ?>
            <button class="primary-button" type="submit" form="form-update:apply-controls">Preservar e atualizar</button>
        <?php endif; ?>
    </footer>
</dialog>
