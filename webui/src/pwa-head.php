<?php
require_once __DIR__ . '/skin.php';
require_once __DIR__ . '/skin-pwa.php';
$pwaSkin = $skin ?? skinLoad($root);
$pwaColors = skinPwaColors($pwaSkin);
$pwaPageBackground = skinPwaColor($pwaSkin['palette']['background'] ?? null, SKIN_PWA_DEFAULT_BACKGROUND);
?>
    <meta name="color-scheme" content="<?= skinPwaColorScheme($pwaPageBackground) ?>">
    <meta name="theme-color" content="<?= $pwaColors['theme'] ?>">
    <link rel="manifest" href="/manifest.webmanifest">
    <link rel="icon" type="image/png" sizes="192x192" href="<?= $escape(skinPwaAssetUrl($pwaSkin, 'pwa-icon-192.png')) ?>">
    <link rel="apple-touch-icon" sizes="180x180" href="<?= $escape(skinPwaAssetUrl($pwaSkin, 'pwa-icon-180.png')) ?>">
    <?php foreach (skinPwaStartupLinks($pwaSkin) as $startup) : ?>
        <link rel="apple-touch-startup-image" media="<?= $escape($startup['media']) ?>" href="<?= $escape($startup['url']) ?>">
    <?php endforeach; ?>
    <script src="<?= $escape(panelAssetUrl('assets/pwa.js')) ?>" data-pwa-worker="<?= $escape(panelAssetUrl('service-worker.js')) ?>" defer></script>
