<?php

declare(strict_types=1);

?>
<div id="portal-view" data-portal-view="<?= $escape($section) ?>" data-portal-fragment="portal-view"<?= $isChat ? ' data-portal-chat="' . (($chatLive ?? false) ? 'live' : 'preview') . '" data-portal-chat-module="/' . $escape($versionedAsset(($chatLive ?? false) ? 'chat-live.js' : 'chat.js')) . '"' : '' ?>
     <?php if ($section === 'skills' && is_string($selectedSkillId) && $selectedSkillId !== '') : ?>
         data-portal-skill="<?= $escape($selectedSkillId) ?>"
     <?php endif; ?>
     <?php if ($section === 'mcp-nfse' && $nfseVault !== null) : ?>
         data-portal-nfse-vault="<?= $escape($nfseVault) ?>"
     <?php endif; ?>
     <?php if ($section === 'eccovox') : ?>
         data-portal-eccovox-channel="<?= $escape($eccovoxChannel) ?>"
     <?php endif; ?>
     <?php if ($section === 'agendamentos') : ?>
         data-schedules-location="<?= $escape($schedulerTab ? 'service' : $schedules['page'] . ':' . ($schedules['id'] ?? '')) ?>"
     <?php endif; ?>
     <?php if ($keepassGrant !== null) : ?>
         data-keepass-scope="<?= $escape($keepassScope) ?>" data-keepass-grant="<?= $escape($keepassGrant['grant']) ?>"
         data-keepass-expires="<?= $escape($keepassGrant['expiresAt']) ?>" data-keepass-server-time="<?= time() ?>"
         data-keepass-csrf="<?= $escape($csrf) ?>"
     <?php endif; ?>>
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
<?php elseif ($section === 'projetos') : ?>
    <?php require __DIR__ . '/view-projects.php'; ?>
<?php elseif ($section === 'tarefas') : ?>
    <?php require __DIR__ . '/view-tasks.php'; ?>
<?php elseif ($section === 'skills') : ?>
    <?php require __DIR__ . '/view-skills.php'; ?>
<?php elseif ($section === 'notas') : ?>
    <?php require __DIR__ . '/view-notes.php'; ?>
<?php elseif ($section === 'execucao') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-execution-settings.php'; ?>
<?php elseif ($section === 'python') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-python.php'; ?>
<?php elseif ($section === 'android') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-android.php'; ?>
<?php elseif ($section === 'aplicativos') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-applications.php'; ?>
<?php elseif ($section === 'notificacoes') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-web-notifications.php'; ?>
<?php elseif ($section === 'especialistas') : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
    <?php require __DIR__ . '/view-specialists.php'; ?>
<?php elseif ($section === 'developer-instructions') : ?>
    <?php require __DIR__ . '/view-developer-instructions.php'; ?>
<?php else : ?>
<?php if ($isChannelMedia || $isMcpProfileSection || $isMcpDocument || $isMcpDataTables || in_array($section, ['visao-geral', 'skin', 'codex', 'apps', 'cloudflare', 'hosts', 'keepass', 'keepass-access', 'mcp-email', 'mcp-ssh', 'mcp-browser', 'mcp-memory', 'mcp-vintem', 'mcp-nfse', 'git', 'daemon', 'agendamentos', 'eccovox'], true)) : ?>
    <?php $renderPageHeader($current['icon'], $current['label']); ?>
<?php else : ?>
<div class="workspace-header">
    <span class="section-icon"><?= $icon($current['icon']) ?></span>
    <h1><?= $escape($current['label']) ?></h1>
    <?php if (!$enabled) : ?>
        <span class="planned-status"><?= $icon('clock') ?>Planejado</span>
    <?php endif; ?>
</div>
<?php endif; ?>

<?php $hasSettingsPanel = $isGit; ?>
<?php if ($hasSettingsPanel) : ?>
    <div id="portal-settings-panel" data-portal-fragment="portal-settings-panel">
    <?php if ($updateNotice !== null && $updateNotice['kind'] !== 'pending') : ?>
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
            <?php if ($section === 'visao-geral' || $isGit) : ?>
                <?php $renderKpiCard($entry['icon'] ?? 'activity', $entry['label'], $entry['value'], $entry['increaseLabel'] ?? null); ?>
            <?php else : ?>
                <div class="summary-card">
                    <dt><span class="summary-icon"><?= $icon($entry['icon'] ?? 'activity') ?></span><?= $escape($entry['label']) ?></dt>
                    <dd><?= $escape($entry['value']) ?></dd>
                </div>
            <?php endif; ?>
        <?php endforeach; ?>
        <?php if ($section === 'visao-geral') : ?>
            <?php $renderKpiCard(
                'update',
                'Sistema',
                $version ?: 'Indisponível',
                renderStatus: static function () use ($icon, $escape, $sectionUrl, $headerUpdate): void {
                    $label = $headerUpdate['kind'] === 'available' ? $headerUpdate['label'] : 'Atualização do sistema'; ?>
                    <span class="kpi-system-status" data-system-update="current" role="img" aria-label="Sistema atualizado"
                          title="Sistema atualizado"><?= $icon('check') ?></span>
                    <a class="kpi-system-status" data-system-update="available" href="<?= $escape($sectionUrl('git')) ?>"
                       aria-label="<?= $escape($label . '. Abrir atualização do sistema') ?>"
                       title="<?= $escape($label) ?>"><?= $icon('alert') ?></a>
                <?php },
                id: 'system-kpi',
            ); ?>
        <?php endif; ?>
    </dl>
<?php endif; ?>

<div class="workspace-panels<?= $section === 'codex' ? ' codex-settings-panels' : '' ?>">
    <?php if ($section === 'skin') : ?>
        <?php require __DIR__ . '/skin-view.php'; ?>
    <?php elseif ($isChannelMedia) : ?>
        <?php require __DIR__ . '/view-channel-media.php'; ?>
    <?php elseif ($section === 'daemon') : ?>
        <?php require __DIR__ . '/daemon-view.php'; ?>
    <?php elseif ($section === 'cloudflare') : ?>
        <?php require __DIR__ . '/cloudflare-view.php'; ?>
    <?php elseif ($section === 'eccovox') : ?>
        <?php require __DIR__ . '/eccovox-view.php'; ?>
    <?php elseif ($section === 'hosts') : ?>
        <?php require __DIR__ . '/public-hosts-view.php'; ?>
    <?php elseif ($section === 'mcp-email') : ?>
        <?php require __DIR__ . '/mcp-email-view.php'; ?>
    <?php elseif ($section === 'mcp-ssh') : ?>
        <?php require __DIR__ . '/mcp-ssh-view.php'; ?>
    <?php elseif ($section === 'mcp-browser') : ?>
        <?php require __DIR__ . '/mcp-browser-view.php'; ?>
    <?php elseif ($section === 'mcp-memory') : ?>
        <?php require __DIR__ . '/mcp-memory-view.php'; ?>
    <?php elseif ($isMcpDocument) : ?>
        <?php require __DIR__ . '/mcp-documents-view.php'; ?>
    <?php elseif ($isMcpDataTables) : ?>
        <?php require __DIR__ . '/mcp-data-tables-view.php'; ?>
    <?php elseif ($isMcpProfileSection) : ?>
        <?php require __DIR__ . '/mcp-profile-catalog-view.php'; ?>
    <?php elseif (in_array($section, ['mcp-nfse', 'mcp-vintem'], true) && ($portalResponse['navigation'] ?? false)
        && ($_GET['keepass_entry_path'] ?? null) !== '1') : ?>
        <?php $renderContentPanel('keepass-entry-reload', 'vault', 'Atualizar página', static function () use ($escape, $returnToSection): void { ?>
            <div class="form-fields"><p>Atualize esta página para carregar os controles da entrada KeePass.</p></div>
            <footer class="form-footer">
                <a class="primary-button" href="<?= $escape('/' . $returnToSection) ?>">Atualizar página</a>
            </footer>
        <?php }); ?>
    <?php elseif ($section === 'mcp-vintem') : ?>
        <?php require __DIR__ . '/mcp-vintem-view.php'; ?>
    <?php elseif ($section === 'mcp-nfse') : ?>
        <?php require __DIR__ . '/mcp-nfse-view.php'; ?>
    <?php elseif ($section === 'agendamentos') : ?>
        <div class="scheduler-tabset">
            <nav class="scheduler-tabs" aria-label="Eventos e agendamentos">
                <a id="scheduler-tab-list" href="<?= $escape($sectionUrl('agendamentos')) ?>"<?= !$schedulerTab ? ' aria-current="page"' : '' ?>>Agendamentos</a>
                <a id="scheduler-tab-service" href="<?= $escape($sectionUrl('agendamentos') . '&schedules_tab=service') ?>"<?= $schedulerTab ? ' aria-current="page"' : '' ?>>Agendador</a>
            </nav>
            <section class="scheduler-tab-content<?= $schedulerTab ? ' workspace-panels' : '' ?>"
                     aria-labelledby="<?= $schedulerTab ? 'scheduler-tab-service' : 'scheduler-tab-list' ?>">
                <?php require __DIR__ . ($schedulerTab ? '/scheduler-service-view.php' : '/schedules-view.php'); ?>
            </section>
        </div>
    <?php elseif ($section === 'keepass') : ?>
        <?php if ($keepassSettingsMode === 'real') : ?>
            <?php require __DIR__ . '/keepass-view.php'; ?>
        <?php endif; ?>
        <?php if (($selectedProfile ?? null) === null) : ?>
            <?php require __DIR__ . '/keepass-unlock-view.php'; ?>
        <?php endif; ?>
    <?php elseif ($section === 'keepass-access') : ?>
        <?php require __DIR__ . '/keepass-access-view.php'; ?>
    <?php elseif ($section === 'apps') : ?>
        <?php require __DIR__ . '/miniapps-catalog-view.php'; ?>
    <?php elseif ($section === 'mini-apps') : ?>
        <?php require __DIR__ . '/miniapps-view.php'; ?>
    <?php endif; ?>
    <?php if ($details !== []) :
        $renderDetails = static function () use ($details, $enabled, $escape, $section, $isGit, $csrf, $icon): void { ?>
            <?php if ($enabled) : ?>
                <dl class="detail-list<?= $section === 'codex' || $isGit ? ' detail-list-plain' : '' ?>">
                    <?php if ($section === 'codex') : ?>
                        <div class="detail-row">
                            <dt>Conta do Codex</dt>
                            <dd class="codex-account-details">
                                <span data-codex-account-email aria-live="polite">Consultando…</span>
                                <span class="codex-account-actions">
                                    <button class="primary-button secondary-button" type="button" data-codex-account-action
                                            aria-haspopup="dialog" aria-controls="codex-account-login" hidden>Fazer login</button>
                                    <button class="primary-button danger-button" type="button" data-codex-account-disconnect
                                            aria-label="Desconectar conta do Codex" aria-haspopup="dialog"
                                            aria-controls="codex-account-logout" hidden>Desconectar</button>
                                </span>
                            </dd>
                        </div>
                    <?php endif; ?>
                    <?php foreach ($details as $entry) : ?>
                        <div class="detail-row">
                            <dt><?= $escape($entry['label']) ?></dt>
                            <dd><?= $escape($entry['value']) ?></dd>
                        </div>
                    <?php endforeach; ?>
                </dl>
                <?php if ($section === 'codex') : ?>
                    <?php require __DIR__ . '/view-codex-diagnostics.php'; ?>
                    <?php require __DIR__ . '/view-codex-login.php'; ?>
                <?php endif; ?>
            <?php else : ?>
                <ul class="detail-list operation-list">
                    <?php foreach ($details as $entry) : ?>
                        <li class="detail-row"><?= $escape($entry['label']) ?></li>
                    <?php endforeach; ?>
                </ul>
            <?php endif; ?>
        <?php };
        if ($section === 'codex' || $isGit) : ?>
            <?php $renderContentPanel('details', 'file', 'Estado atual', $renderDetails); ?>
        <?php else : ?>
            <section class="panel<?= $enabled ? '' : ' panel-planned' ?>" aria-labelledby="details-title">
                <header class="panel-header">
                    <?= $icon($enabled ? 'file' : 'layers') ?>
                    <h2 id="details-title"><?= $enabled ? 'Estado atual' : 'Operações previstas' ?></h2>
                </header>
                <?php $renderDetails(); ?>
            </section>
        <?php endif; ?>
    <?php endif; ?>

    <?php if (in_array($section, ['visao-geral', 'codex'], true)) : ?>
        <?php require __DIR__ . '/view-codex-usage.php'; ?>
    <?php endif; ?>
    <?php if ($section === 'codex') : ?>
        <?php require __DIR__ . '/view-codex-settings.php'; ?>
        <?php require __DIR__ . '/view-codex-permissions.php'; ?>
    <?php endif; ?>

    <?php if ($isGit && isset($updateGuide)) : ?>
        <?php require __DIR__ . '/view-update-guide.php'; ?>
    <?php endif; ?>

    <?php if ($enabled) : ?>
        <?php foreach ($forms as $form) : ?>
            <?php
            if ($isGit) {
                if ($form['id'] === 'update:review-local') {
                    require __DIR__ . '/view-update-local.php';
                }
                continue;
            }
            $formId = 'form-' . $form['id'];
            $fields = $form['fields'] ?? [];
            $description = $form['description'] ?? null;
            ?>
        <form class="panel settings-form" id="<?= $escape($formId . '-controls') ?>" method="post" action="<?= $escape($sectionUrl($section)) ?>" aria-labelledby="<?= $escape($formId) ?>"<?php if ($description !== null) : ?> aria-describedby="<?= $escape($formId . '-description') ?>"<?php endif; ?> data-portal-form data-portal-pending="Salvando configuração…">
                <header class="panel-header">
                    <?= $icon('sliders') ?>
                    <h2 id="<?= $escape($formId) ?>"><?= $escape($form['title']) ?></h2>
                </header>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($form['revision'] ?? $revision) ?>">
                <input type="hidden" name="action" value="<?= $escape($form['id']) ?>">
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
                    <button class="primary-button" type="submit"><?= $escape($form['submit'] ?? 'Salvar') ?></button>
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
