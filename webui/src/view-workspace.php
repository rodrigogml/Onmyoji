<?php

declare(strict_types=1);

$recoveryNotice = ($updateNotice['kind'] ?? null) === 'pending' ? $updateNotice['text'] : '';
$recoveryForm = null;
if ($recoveryNotice !== '') {
    foreach ($forms as $candidate) {
        if (in_array($candidate['id'], ['update:resume', 'update:restore-local', 'update:keep-backup'], true)) {
            $recoveryForm = $candidate['id'];
            break;
        }
    }
}
?>
<div id="portal-view" data-portal-view="<?= $escape($section) ?>" data-portal-fragment="portal-view"<?= $isChat ? ' data-portal-chat="' . (($chatLive ?? false) ? 'live' : 'preview') . '"' : '' ?>>
<?php
if ($message !== null && $message['kind'] !== 'pending') {
    $refresh = ($message['retry'] ?? false) === true;
    renderPortalMessage(
        $message['kind'], $message['text'], $refresh ? 'update:refresh' : '',
        retry: $refresh ? 'form-update:refresh-controls' : ''
    );
}
?>
<?php if ($isChat) : ?>
    <?php require __DIR__ . '/chat-view.php'; ?>
<?php else : ?>
<div class="workspace-header">
    <span class="section-icon"><?= $icon($current['icon']) ?></span>
    <h1><?= $escape($current['label']) ?></h1>
    <?php if (!$enabled) : ?>
        <span class="planned-status"><?= $icon('clock') ?>Planejado</span>
    <?php endif; ?>
</div>

<?php $hasSettingsPanel = $isGit || $section === 'skills'; ?>
<?php if ($hasSettingsPanel) : ?>
    <div id="portal-settings-panel" data-portal-fragment="portal-settings-panel">
    <?php if ($isGit && isset($update['job'])) : ?>
        <?php $job = $update['job']; ?>
        <p class="portal-recovery-notice" role="status" data-update-job="<?= $escape($job['status']) ?>">
            <?= $escape($job['message'] ?? 'Atualização em andamento.') ?>
        </p>
    <?php endif; ?>
    <?php if ($recoveryNotice !== '' && $recoveryForm === null) : ?>
        <p class="portal-recovery-notice" role="status"><?= $escape($recoveryNotice) ?></p>
    <?php elseif ($updateNotice !== null && $updateNotice['kind'] !== 'pending') : ?>
        <?php
        $refresh = ($updateNotice['retry'] ?? false) === true;
        renderPortalMessage(
            $updateNotice['kind'], $updateNotice['text'], $refresh ? 'update:refresh' : 'update:status',
            retry: $refresh ? 'form-update:refresh-controls' : ''
        );
        ?>
    <?php endif; ?>
<?php endif; ?>

<?php if ($enabled && $summary !== []) : ?>
    <dl class="summary-grid" aria-label="Resumo">
        <?php foreach ($summary as $entry) : ?>
            <div class="summary-card">
                <dt><span class="summary-icon"><?= $icon($entry['icon'] ?? 'activity') ?></span><?= $escape($entry['label']) ?></dt>
                <dd><?= $escape($entry['value']) ?></dd>
            </div>
        <?php endforeach; ?>
    </dl>
<?php endif; ?>

<div class="workspace-panels">
    <?php if ($section === 'cloudflare') : ?>
        <?php require __DIR__ . '/cloudflare-view.php'; ?>
    <?php elseif ($section === 'mini-apps') : ?>
        <?php require __DIR__ . '/miniapps-view.php'; ?>
    <?php endif; ?>
    <?php if ($details !== []) : ?>
        <section class="panel<?= $enabled ? '' : ' panel-planned' ?>" aria-labelledby="details-title">
            <header class="panel-header">
                <?= $icon($enabled ? 'file' : 'layers') ?>
                <h2 id="details-title"><?= $enabled ? 'Estado atual' : 'Operações previstas' ?></h2>
            </header>
            <?php if ($enabled) : ?>
                <dl class="detail-list">
                    <?php foreach ($details as $entry) : ?>
                        <div class="detail-row">
                            <dt><?= $escape($entry['label']) ?></dt>
                            <dd><?= $escape($entry['value']) ?></dd>
                        </div>
                    <?php endforeach; ?>
                </dl>
            <?php else : ?>
                <ul class="detail-list operation-list">
                    <?php foreach ($details as $entry) : ?>
                        <li class="detail-row"><?= $escape($entry['label']) ?></li>
                    <?php endforeach; ?>
                </ul>
            <?php endif; ?>
        </section>
    <?php endif; ?>

    <?php if ($section === 'visao-geral') : ?>
        <?php require __DIR__ . '/view-codex-usage.php'; ?>
    <?php endif; ?>

    <?php if ($enabled) : ?>
        <?php foreach ($forms as $form) : ?>
            <?php
            if ($form['id'] === 'update:review-local'
                || ($form['id'] === 'update:apply' && !empty($update['localChanges']))) {
                require __DIR__ . '/view-update-local.php';
                continue;
            }
            $formId = 'form-' . $form['id'];
            $fields = $form['fields'] ?? [];
            $description = $form['description'] ?? null;
            $showRecovery = $form['id'] === $recoveryForm;
            $isUpdateRefresh = $form['id'] === 'update:refresh';
            $updateProgress = match ($form['id']) {
                'update:refresh' => 'Consultando upstream…',
                'update:apply' => 'Atualizando Shikigami…',
                'update:resume' => 'Retomando a atualização…',
                'update:restore-local' => 'Reaplicando as alterações locais…',
                'update:keep-backup' => 'Guardando o backup no Git local…',
                default => null,
            };
            ?>
        <form class="panel settings-form" id="<?= $escape($formId . '-controls') ?>" method="post" action="<?= $escape($sectionUrl($section)) ?>" aria-labelledby="<?= $escape($formId) ?>"<?php if ($description !== null) : ?> aria-describedby="<?= $escape($formId . '-description') ?>"<?php endif; ?> data-portal-form data-portal-pending="<?= $escape($updateProgress ?? 'Salvando configuração…') ?>">
                <header class="panel-header">
                    <?= $icon('sliders') ?>
                    <h2 id="<?= $escape($formId) ?>"><?= $escape($form['title']) ?></h2>
                </header>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($form['revision'] ?? $revision) ?>">
                <input type="hidden" name="action" value="<?= $escape($form['id']) ?>">
                <?php if ($showRecovery) : ?>
                    <p class="form-fields portal-recovery-notice" role="status"><?= $escape($recoveryNotice) ?></p>
                <?php endif; ?>
                <?php if ($description !== null) : ?>
                    <div class="form-fields" id="<?= $escape($formId . '-description') ?>"><?= $escape($description) ?></div>
                <?php endif; ?>
                <?php if ($fields !== []) : ?>
                    <div class="form-fields">
                        <?php foreach ($fields as $field) : ?>
                            <?php $fieldId = $formId . '-' . $field['name']; ?>
                            <label class="switch-field" for="<?= $escape($fieldId) ?>">
                                <span><?= $escape($field['label']) ?></span>
                                <input type="checkbox" role="switch" id="<?= $escape($fieldId) ?>" name="<?= $escape($field['name']) ?>" value="1"<?= $field['value'] ? ' checked' : '' ?>>
                            </label>
                        <?php endforeach; ?>
                    </div>
                <?php endif; ?>
                <footer class="form-footer">
                    <?php if ($isUpdateRefresh) : ?>
                        <button class="primary-button" type="submit" id="update-refresh-button" data-portal-busy-button>
                            <span><?= $escape($form['submit']) ?></span>
                            <span data-portal-busy-label><?= $escape($updateProgress) ?></span>
                        </button>
                    <?php else : ?>
                        <button class="primary-button" type="submit"><?= $escape($form['submit'] ?? 'Salvar') ?></button>
                    <?php endif; ?>
                </footer>
            </form>
        <?php endforeach; ?>
    <?php endif; ?>
</div>
<?php if ($hasSettingsPanel) : ?>
    </div>
<?php endif; ?>
<?php endif; ?>
</div>
