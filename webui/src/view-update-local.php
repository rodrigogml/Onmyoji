<?php

declare(strict_types=1);

$updateReadOnly = $form['id'] === 'update:review-local';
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
<section class="panel settings-form" aria-labelledby="update-local-title">
    <header class="panel-header">
        <?= $icon('git') ?>
        <h2 id="update-local-title"><?= $escape($form['title']) ?></h2>
    </header>
    <?php if (!$updateReadOnly) : ?>
        <div class="form-fields">Arquivos com alterações locais: <?= count($update['localChanges']) ?></div>
    <?php endif; ?>
    <footer class="form-footer">
        <button class="primary-button" id="update-local-review-trigger" type="button" data-portal-show-dialog="update-local-review"
                aria-haspopup="dialog" aria-controls="update-local-review"><?= $escape($form['submit']) ?></button>
    </footer>
</section>

<dialog id="update-local-review" data-portal-dialog aria-labelledby="update-local-review-title">
    <header class="panel-header">
        <?= $icon('git') ?>
        <h2 id="update-local-review-title"><?= $updateReadOnly ? 'Revisar alterações locais' : 'Preservar alterações locais' ?></h2>
    </header>
    <div class="portal-dialog-body">
        <?php if ($updateReadOnly) : ?>
        <div class="form-fields update-local-form">
        <?php else : ?>
        <form class="form-fields update-local-form" id="form-update:apply-controls" method="post"
              action="<?= $escape($sectionUrl('git')) ?>" data-portal-form data-update-worktree-form
              data-portal-pending="Preservando alterações e atualizando Shikigami…">
            <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
            <input type="hidden" name="revision" value="<?= $escape($form['revision'] ?? $revision) ?>">
            <input type="hidden" name="action" value="update:apply">
        <?php endif; ?>
            <table data-update-local-changes class="update-local-changes">
                <caption>Alterações encontradas pelo Git</caption>
                <thead>
                    <tr><th scope="col">Caminho</th><th scope="col">Preparado</th><th scope="col">Diretório de trabalho</th></tr>
                </thead>
                <tbody>
                    <?php foreach ($update['localChanges'] as $change) : ?>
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
            <?php if (!$updateReadOnly) : ?>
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
            <?php if ($form['description'] !== null) : ?>
                <p class="update-local-requirements"><?= $escape($form['description']) ?></p>
            <?php endif; ?>
        <?php if ($updateReadOnly) : ?>
        </div>
        <?php else : ?>
        </form>
        <?php endif; ?>
    </div>
    <footer class="form-footer">
        <button class="primary-button update-local-cancel" type="button" data-portal-close-dialog autofocus><?= $updateReadOnly ? 'Fechar' : 'Cancelar' ?></button>
        <?php if (!$updateReadOnly) : ?>
            <button class="primary-button" type="submit" form="form-update:apply-controls">Preservar e atualizar</button>
        <?php endif; ?>
    </footer>
</dialog>
