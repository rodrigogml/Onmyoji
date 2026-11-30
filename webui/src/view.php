<?php
declare(strict_types=1);

$escape = static fn (mixed $value): string => htmlspecialchars((string) ($value ?? ''), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$sectionUrl = static fn (string $id): string => '?section=' . rawurlencode($id);

$icon = static function (string $name): string {
    $path = match ($name) {
        'overview' => '<rect x="3.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.2"/>',
        'instance' => '<path d="m12 3 8.5 4.7v8.6L12 21l-8.5-4.7V7.7L12 3Z"/><path d="m3.5 7.7 8.5 4.8 8.5-4.8M12 12.5V21m-4.2-15.6 8.4 4.7"/>',
        'code' => '<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-3-12-2 14"/>',
        'terminal' => '<rect x="3" y="4.5" width="18" height="15" rx="2"/><path d="m7 9 3 3-3 3m6 0h4"/>',
        'server' => '<rect x="3.5" y="4" width="17" height="6.5" rx="1.5"/><rect x="3.5" y="13.5" width="17" height="6.5" rx="1.5"/><path d="M7 7.2h.1m0 9.6H7m4-9.6h6m-6 9.6h6"/>',
        'plug' => '<path d="M9 3.5v5m6-5v5M7 8.5h10V11a5 5 0 0 1-5 5h0a5 5 0 0 1-5-5Zm5 7.5v4.5M5 8.5h14"/>',
        'skills' => '<path d="m12 2.8 2.1 6.1 6.1 2.1-6.1 2.1-2.1 6.1-2.1-6.1L3.8 11l6.1-2.1Zm6 14.2h4m-2-2v4M3 4h4M5 2v4"/>',
        'git' => '<circle cx="7" cy="5" r="2"/><circle cx="7" cy="19" r="2"/><circle cx="17" cy="7" r="2"/><path d="M7 7v10m0-3a10 10 0 0 0 10-5"/>',
        'vault' => '<rect x="4.5" y="10.5" width="15" height="9.5" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5m-4 4v2"/>',
        'globe' => '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4.1" ry="9"/><path d="M3 12h18"/>',
        'telegram' => '<path d="m3 10 18-6-4 16-6-5-3 3v-5L3 10Zm5 3 13-9m-10 11 10-11"/>',
        'schedule' => '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17m-12 4h3m2 0h3m-8 3h3"/>',
        'chat' => '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.6-3.3A7.5 7.5 0 1 1 20 11.5Z"/><path d="M9.4 11.5h.1m3 0h.1m3 0h.1"/>',
        'close' => '<path d="m6 6 12 12M18 6 6 18"/>',
        'sliders' => '<path d="M5 5v14m7-14v14m7-14v14M3 10h4m3 5h4m3-7h4"/>',
        'check' => '<circle cx="12" cy="12" r="9"/><path d="m8.4 12 2.4 2.4 4.8-4.8"/>',
        'alert' => '<circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/>',
        'error' => '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6m0-6-6 6"/>',
        'activity' => '<path d="M2.5 12h4l2.7-6.5 4.1 13 2.7-6.5h5.5"/>',
        'file' => '<path d="M6 3.5h8l4 4v13H6V3.5Zm8 0v5h4M9 12h6m-6 4h6"/>',
        'clock' => '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l2.8 2"/>',
        default => '<path d="m12 3.5 9 5-9 5-9-5 9-5Zm-8.8 8.6 8.8 5 8.8-5m-17.6 4 8.8 5 8.8-5"/>',
    };

    return '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' . $path . '</svg>';
};

$isChat = $section === 'conversas';
$isGit = $section === 'git';
$current = $sections[$section] ?? ['label' => 'Conversas', 'icon' => 'chat'];
$updateIcon = match ($headerUpdate['kind']) {
    'current' => 'check',
    'available' => 'alert',
    'error' => 'error',
    default => 'clock',
};
$navigationGroups = [];
foreach ($sections as $id => $item) {
    if ($id !== 'conversas') {
        $navigationGroups[$item['group']][] = [$id, $item];
    }
}

$renderNavigation = static function () use ($navigationGroups, $section, $escape, $sectionUrl, $icon): void {
    foreach ($navigationGroups as $group => $items) : ?>
        <div class="navigation-group">
            <p><?= $escape($group) ?></p>
            <ul>
                <?php foreach ($items as [$id, $item]) : ?>
                    <li>
                        <a class="section-link" href="<?= $escape($sectionUrl($id)) ?>"<?= $id === $section ? ' aria-current="page"' : '' ?>>
                            <?= $icon($item['icon']) ?>
                            <span><?= $escape($item['label']) ?></span>
                        </a>
                    </li>
                <?php endforeach; ?>
            </ul>
        </div>
    <?php endforeach;
};

$renderUpdateProgress = static function (string $label) use ($escape): void { ?>
    <span data-update-progress class="update-progress" role="status" hidden>
        <span class="update-progress-spinner" aria-hidden="true"></span>
        <span data-update-progress-label><?= $escape($label) ?></span>
    </span>
<?php };

$renderNotice = static function (array $notice, bool $isFlash) use ($escape, $sectionUrl, $icon, $csrf, $revision, $renderUpdateProgress): void {
    $isError = $notice['kind'] === 'error';
    $style = match ($notice['kind']) {
        'error' => ' notice-error',
        'success' => ' notice-success',
        default => '',
    };
    $noticeIcon = match ($notice['kind']) {
        'error' => 'alert',
        'success' => 'check',
        default => 'clock',
    };
    $canRetry = ($notice['retry'] ?? false) === true;
    $marker = $isFlash ? ($canRetry ? ' data-update-flash-retry' : '') : ' data-update-status-notice';
    ?>
    <div class="notice<?= $style ?>" role="<?= $isError ? 'alert' : 'status' ?>"<?= $marker ?>>
        <?= $icon($noticeIcon) ?>
        <span class="notice-text"><?= $escape($notice['text']) ?></span>
        <?php if ($canRetry) : ?>
            <form class="notice-retry" method="post" action="<?= $escape($sectionUrl('git')) ?>" data-update-form>
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="revision" value="<?= $escape($revision) ?>">
                <input type="hidden" name="action" value="update:refresh">
                <?php $renderUpdateProgress('Consultando upstream…'); ?>
                <button class="primary-button" type="submit">Tentar novamente</button>
            </form>
        <?php endif; ?>
    </div>
<?php };
if ($portalResponse !== null) {
    if ($portalResponse['fragments'] !== []) {
        ob_start();
        require __DIR__ . ($section === 'cloudflare' ? '/cloudflare-view.php' : '/miniapps-view.php');
        $portalResponse['markup'] = ob_get_clean();
    }
    portalJson($portalResponse, $portalResponse['ok'] ? 200 : ($portalResponse['conflict'] ? 409 : 422));
}
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="dark">
    <meta name="theme-color" content="#0b101c">
    <title><?= $escape($current['label']) ?> · <?= $escape($brandName) ?></title>
    <link rel="icon" type="image/png" href="?asset=logo">
    <link rel="stylesheet" href="assets/app.css">
    <?php if ($isChat) : ?>
        <link rel="stylesheet" href="assets/chat.css">
        <script src="assets/<?= $chatLive ? 'chat-live.js' : 'chat.js' ?>" defer></script>
    <?php endif; ?>
    <?php if ($isPublicationSettings) : ?>
        <link rel="stylesheet" href="assets/cloudflare.css">
        <link rel="stylesheet" href="assets/portal.css">
        <script src="assets/portal.js" defer></script>
        <?php if ($section === 'cloudflare') : ?>
            <script src="assets/cloudflare.js" defer></script>
        <?php endif; ?>
    <?php endif; ?>
    <script src="assets/settings-drawer.js" defer></script>
    <script src="assets/update-progress.js" defer></script>
</head>
<body>
<a class="skip-link" href="#main-content">Ir para o conteúdo</a>
<div class="app-shell<?= $isChat ? ' chat-shell' : '' ?>" data-settings-shell>
    <header class="topbar">
        <button class="brand settings-toggle" type="button" data-settings-toggle aria-controls="settings-drawer" aria-expanded="true" aria-label="<?= $escape($brandName . ' · Menu de configurações') ?>" title="Menu de configurações" disabled>
            <img src="?asset=logo" alt="" width="56" height="56">
            <span class="brand-name"><?= $escape($brandName) ?></span>
        </button>
        <div class="header-tools">
            <?php if ($version !== '') : ?>
                <span class="header-version" title="Versão instalada">v<?= $escape($version) ?></span>
            <?php endif; ?>
            <a class="updates-link updates-link--<?= $escape($headerUpdate['kind']) ?>" href="<?= $escape($sectionUrl('git')) ?>" aria-label="<?= $escape($headerUpdate['label'] . ' · Atualização do sistema') ?>" title="<?= $escape($headerUpdate['label']) ?>" data-update-indicator<?= ($updateChecked ?? false) ? ' data-update-checked' : '' ?><?= $isGit ? ' aria-current="page"' : '' ?>>
                <?= $icon($updateIcon) ?>
            </a>
        </div>
    </header>

    <div class="workspace">
        <aside class="sidebar" id="settings-drawer" data-settings-drawer aria-labelledby="settings-drawer-title">
            <div class="sidebar-header">
                <h2 class="sidebar-title" id="settings-drawer-title">Configurações</h2>
                <button class="sidebar-close" type="button" data-settings-close aria-label="Recolher menu de configurações" title="Recolher menu de configurações" hidden>
                    <?= $icon('close') ?>
                </button>
            </div>
            <nav class="sidebar-scroll" aria-label="Navegação principal">
                <a class="section-link conversations-link" href="<?= $escape($sectionUrl('conversas')) ?>"<?= $isChat ? ' aria-current="page"' : '' ?>>
                    <?= $icon('chat') ?>
                    <span>Conversas</span>
                </a>
                <?php $renderNavigation(); ?>
            </nav>
            <form class="admin-logout" method="post" action="/?auth=sair">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <button type="submit">Sair deste dispositivo</button>
            </form>
        </aside>
        <button class="settings-backdrop" type="button" data-settings-backdrop tabindex="-1" aria-hidden="true"></button>

        <main class="content<?= $isChat ? ' chat-content' : '' ?>" id="main-content" tabindex="-1">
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

            <?php if ($message !== null) : ?>
                <?php $renderNotice($message, true); ?>
            <?php endif; ?>
            <?php if ($isPublicationSettings) : ?>
                <div data-portal-messages aria-live="polite"></div>
            <?php endif; ?>

            <?php if ($isGit) : ?>
                <div data-update-panel>
                <?php if ($updateNotice !== null) : ?>
                    <?php $renderNotice($updateNotice, false); ?>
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

                <?php if ($enabled) : ?>
                    <?php foreach ($forms as $form) : ?>
                        <?php
                        $formId = 'form-' . $form['id'];
                        $fields = $form['fields'] ?? [];
                        $description = $form['description'] ?? null;
                        $updateProgress = match ($form['id']) {
                            'update:refresh' => 'Consultando upstream…',
                            'update:apply' => 'Atualizando Shikigami…',
                            'update:resume' => 'Retomando a atualização…',
                            default => null,
                        };
                        ?>
                        <form class="panel settings-form" method="post" action="<?= $escape($sectionUrl($section)) ?>" aria-labelledby="<?= $escape($formId) ?>"<?php if ($description !== null) : ?> aria-describedby="<?= $escape($formId . '-description') ?>"<?php endif; ?><?= $updateProgress !== null ? ' data-update-form' : '' ?>>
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
                                <?php if ($updateProgress !== null) : ?>
                                    <?php $renderUpdateProgress($updateProgress); ?>
                                <?php endif; ?>
                                <button class="primary-button" type="submit"><?= $escape($form['submit'] ?? 'Salvar') ?></button>
                            </footer>
                        </form>
                    <?php endforeach; ?>
                <?php endif; ?>
            </div>
            <?php if ($isGit) : ?>
                </div>
            <?php endif; ?>
            <?php endif; ?>
        </main>
    </div>
</div>
</body>
</html>
