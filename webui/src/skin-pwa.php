<?php

declare(strict_types=1);

const SKIN_PWA_DEFAULT_BACKGROUND = '#0b101c';
const SKIN_PWA_DEFAULT_ICON = __DIR__ . '/../public/assets/pwa-icon-512.png';
const SKIN_PWA_ICONS = [
    'pwa-icon-180.png' => 180,
    'pwa-icon-192.png' => 192,
    'pwa-icon-512.png' => 512,
    'pwa-icon-maskable-512.png' => 512,
];
const SKIN_PWA_STARTUP_DEVICES = [
    [375, 667, 2], [375, 812, 3], [390, 844, 3], [393, 852, 3], [402, 874, 3],
    [414, 896, 2], [414, 896, 3], [428, 926, 3], [430, 932, 3], [440, 956, 3],
    [744, 1133, 2], [768, 1024, 2], [810, 1080, 2], [820, 1180, 2], [834, 1112, 2],
    [834, 1194, 2], [1024, 1366, 2], [1032, 1376, 2],
];

function skinPwaColor(mixed $value, string $fallback): string
{
    return is_string($value) && preg_match('/\A#[0-9a-f]{6}\z/i', $value) === 1 ? strtolower($value) : $fallback;
}

function skinPwaColors(array $skin): array
{
    $background = skinPwaColor($skin['palette']['background'] ?? null, SKIN_PWA_DEFAULT_BACKGROUND);
    return [
        'theme' => skinPwaColor($skin['pwa']['theme_color'] ?? null, $background),
        'background' => skinPwaColor($skin['pwa']['background_color'] ?? null, $background),
        'icon' => skinPwaColor($skin['pwa']['icon_background'] ?? null, $background),
    ];
}

function skinPwaColorScheme(string $color): string
{
    return skinLuminance($color) > 0.179 ? 'light' : 'dark';
}

function skinPwaName(array $skin, string $instanceName): string
{
    return $skin['displayName'] ?? $instanceName;
}

function skinPwaOfflineRevision(array $skin, string $instanceName): string
{
    $template = hash_file('sha256', __DIR__ . '/offline-view.php');
    $renderer = hash_file('sha256', __FILE__);
    $parts = [$template, $renderer, $skin['revision'], $skin['palette'], skinPwaGdAvailable(), $instanceName];
    return hash('sha256', json_encode($parts, JSON_THROW_ON_ERROR));
}

function skinPwaGdAvailable(): bool
{
    return function_exists('imagecreatefrompng') && function_exists('imagepng');
}

function skinPwaIconSource(array $skin): string
{
    return $skin['iconPath'] ?? $skin['logoPath'] ?? SKIN_PWA_DEFAULT_ICON;
}

function skinPwaCustomIcon(array $skin, string $asset): bool
{
    return skinPwaGdAvailable() && (
        isset($skin['iconPath']) || isset($skin['logoPath'])
        || (($asset === 'pwa-icon-180.png' || $asset === 'pwa-icon-maskable-512.png')
            && skinPwaColors($skin)['icon'] !== SKIN_PWA_DEFAULT_BACKGROUND)
    );
}

function skinPwaAssetUrl(array $skin, string $asset): string
{
    $revision = skinPwaCustomIcon($skin, $asset) ? 'skin-1-' . $skin['revision'] : match ($asset) {
        'pwa-icon-192.png', 'pwa-icon-512.png' => '3',
        'pwa-icon-maskable-512.png' => '2',
        default => '',
    };
    return '/assets/' . $asset . ($revision === '' ? '' : '?v=' . rawurlencode($revision));
}

function skinPwaManifest(array $manifest, array $skin, string $instanceName): array
{
    $colors = skinPwaColors($skin);
    $manifest['name'] = $manifest['short_name'] = skinPwaName($skin, $instanceName);
    $manifest['theme_color'] = $colors['theme'];
    $manifest['background_color'] = $colors['background'];
    foreach ($manifest['icons'] as &$icon) {
        $asset = basename(explode('?', $icon['src'], 2)[0]);
        $icon['src'] = skinPwaAssetUrl($skin, $asset);
    }
    return $manifest;
}

function skinPwaStartupLinks(array $skin): array
{
    if (!skinPwaGdAvailable()) {
        return [];
    }
    $links = [];
    foreach (SKIN_PWA_STARTUP_DEVICES as $index => [$width, $height, $ratio]) {
        foreach (['portrait', 'landscape'] as $orientation) {
            $links[] = [
                'media' => "(device-width: {$width}px) and (device-height: {$height}px)"
                    . " and (-webkit-device-pixel-ratio: $ratio) and (orientation: $orientation)",
                'url' => '/assets/pwa-startup.png?device=' . $index . '&orientation=' . $orientation
                    . '&v=skin-1-' . rawurlencode($skin['revision']),
            ];
        }
    }
    return $links;
}

function skinPwaStartupDimensions(mixed $device, mixed $orientation): ?array
{
    if (!is_string($device) || !isset(SKIN_PWA_STARTUP_DEVICES[$device])
        || !in_array($orientation, ['portrait', 'landscape'], true)) {
        return null;
    }
    [$width, $height, $ratio] = SKIN_PWA_STARTUP_DEVICES[$device];
    return $orientation === 'portrait' ? [$width * $ratio, $height * $ratio] : [$height * $ratio, $width * $ratio];
}

/** Compõe uma variante com proporção preservada e margem adequada ao recorte do dispositivo. */
function skinPwaPng(string $file, int $width, int $height, float $maxWidth, float $maxHeight, ?string $background): ?string
{
    if (!skinPwaGdAvailable() || ($source = @imagecreatefrompng($file)) === false) {
        return null;
    }
    $canvas = @imagecreatetruecolor($width, $height);
    if ($canvas === false) {
        return null;
    }
    $sourceWidth = imagesx($source);
    $sourceHeight = imagesy($source);
    $scale = min($width * $maxWidth / $sourceWidth, $height * $maxHeight / $sourceHeight);
    $contentWidth = max(1, (int) floor($sourceWidth * $scale));
    $contentHeight = max(1, (int) floor($sourceHeight * $scale));

    if ($background === null) {
        imagealphablending($canvas, false);
        imagesavealpha($canvas, true);
        $fill = imagecolorallocatealpha($canvas, 0, 0, 0, 127);
    } else {
        $fill = imagecolorallocate($canvas, hexdec(substr($background, 1, 2)),
            hexdec(substr($background, 3, 2)), hexdec(substr($background, 5, 2)));
    }
    imagefill($canvas, 0, 0, $fill);
    imagecopyresampled($canvas, $source, intdiv($width - $contentWidth, 2), intdiv($height - $contentHeight, 2),
        0, 0, $contentWidth, $contentHeight, $sourceWidth, $sourceHeight);
    ob_start();
    $encoded = imagepng($canvas, null, 6);
    $bytes = ob_get_clean();
    return $encoded && is_string($bytes) ? $bytes : null;
}

function skinPwaRenderIcon(array $skin, string $asset): ?string
{
    if (!skinPwaCustomIcon($skin, $asset)) {
        return null;
    }
    $size = SKIN_PWA_ICONS[$asset];
    $maskable = $asset === 'pwa-icon-maskable-512.png';
    $opaque = $maskable || $asset === 'pwa-icon-180.png';
    $content = $maskable ? 0.55 : 0.82;
    $background = $opaque ? skinPwaColors($skin)['icon'] : null;
    $source = skinPwaIconSource($skin);
    $png = skinPwaPng($source, $size, $size, $content, $content, $background);
    if ($png === null && $source !== SKIN_PWA_DEFAULT_ICON) {
        $png = skinPwaPng(SKIN_PWA_DEFAULT_ICON, $size, $size, $content, $content, $background);
    }
    return $png;
}

function skinPwaRenderStartup(array $skin, int $width, int $height): ?string
{
    $background = skinPwaColors($skin)['background'];
    if (isset($skin['splashPath'])) {
        $splash = skinPwaPng($skin['splashPath'], $width, $height, 0.88, 0.75, $background);
        if ($splash !== null) {
            return $splash;
        }
    }
    $size = min($width, $height) * 0.36;
    $source = skinPwaIconSource($skin);
    $png = skinPwaPng($source, $width, $height, $size / $width, $size / $height, $background);
    if ($png === null && $source !== SKIN_PWA_DEFAULT_ICON) {
        $png = skinPwaPng(SKIN_PWA_DEFAULT_ICON, $width, $height, $size / $width, $size / $height, $background);
    }
    return $png;
}
