<?php

declare(strict_types=1);

require_once __DIR__ . '/skin.php';
require_once __DIR__ . '/skin-pwa.php';

/** Somente os dados visuais da Skin salva. Os PNGs já passaram por skinLocalImage. */
function androidSkin(string $root, array $instance): array
{
    $skin = skinLoad($root);
    $pwa = skinPwaColors($skin);
    $image = static fn (string $key): string => isset($skin[$key . 'Path'])
        ? 'configs/web-ui/logos/' . basename($skin[$key . 'Path']) : '';
    return [
        'name' => skinPwaName($skin, $instance['installed'] ? $instance['name'] : 'Onmyōji'),
        'icon' => $image('icon'),
        'logo' => $image('logo'),
        'splash' => $image('splash'),
        'background' => $skin['palette']['background'],
        'splashBackground' => $pwa['background'],
        'iconBackground' => $pwa['icon'],
        'bar' => $pwa['theme'],
        'invalid' => ($skin['notices'] !== [] && $skin['config'] === skinEmptyConfig())
            || (isset($skin['config']['brand']['logo']) && !isset($skin['logoPath']))
            || (isset($skin['config']['pwa']['icon']) && !isset($skin['iconPath']))
            || (isset($skin['config']['pwa']['splash']) && !isset($skin['splashPath'])),
        'primary' => $skin['palette']['primary'],
        'text' => $skin['palette']['text'],
        'muted' => $skin['palette']['text_muted'],
        'revision' => $skin['revision'],
    ];
}
