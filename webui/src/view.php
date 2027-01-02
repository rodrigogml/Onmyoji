<?php
declare(strict_types=1);

require_once __DIR__ . '/notifications.php';

$escape = static fn (mixed $value): string => htmlspecialchars((string) ($value ?? ''), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$portalOperationProgress = static function (array $operation, string $fallback) use ($escape): void {
    $progress = is_string($operation['progress'] ?? null) ? trim($operation['progress']) : '';
    ?>
    <p class="portal-progress" data-portal-operation-progress role="status"><?= $escape($progress ?: $fallback) ?></p>
<?php };
$sectionUrl = static fn (string $id): string => '?section=' . rawurlencode($id);
if ($section === 'keepass' || $section === 'keepass-access') {
    require __DIR__ . '/keepass-screen-fields.php';
}
$versionedAsset = static function (string $name): string {
    return ltrim(panelAssetUrl('assets/' . $name), '/');
};

$icon = static function (string $name): string {
    $path = match ($name) {
        'phone' => '<rect x="5.5" y="2" width="13" height="20" rx="2.5"/><path d="M10 5h4m-3 14h2"/>',
        'applications' => '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2" transform="rotate(45 17.5 6.5)"/>',
        'download' => '<path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>',
        'overview' => '<rect x="3.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.2"/>',
        'projects' => '<circle cx="12" cy="7.5" r="2.5"/><path d="M12 2.5V5m-1.2 4.7L5 21m8.2-11.3L19 21M7.8 15.5h8.4"/>',
        'flag' => '<path d="M5 22V3.5"/><path d="M5 4c5-5 9 3 15 0v11c-6 3-10-5-15 0Z" fill="currentColor"/>',
        'instance' => '<path d="m12 3 8.5 4.7v8.6L12 21l-8.5-4.7V7.7L12 3Z"/><path d="m3.5 7.7 8.5 4.8 8.5-4.8M12 12.5V21m-4.2-15.6 8.4 4.7"/>',
        'code' => '<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-3-12-2 14"/>',
        'agent' => '<rect x="4" y="7" width="16" height="13" rx="3"/><path d="M12 4v3M2 11v5m20-5v5m-12 1h4"/><circle cx="9" cy="12" r="1.25" fill="currentColor" stroke="none"/><circle cx="15" cy="12" r="1.25" fill="currentColor" stroke="none"/>',
        'terminal' => '<rect x="3" y="4.5" width="18" height="15" rx="2"/><path d="m7 9 3 3-3 3m6 0h4"/>',
        'keyboard' => '<rect x="2" y="5" width="20" height="14" rx="2.5"/>'
            . '<path d="M6 9h.3m2.7 0h.3m2.7 0h.3m2.7 0h.3m2.7 0h.3M6 12h.3m2.7 0h.3m2.7 0h.3m2.7 0h.3m2.7 0h.3M6 15h.3m2.7 0h6m3 0h.3"/>',
        'server' => '<rect x="3.5" y="4" width="17" height="6.5" rx="1.5"/><rect x="3.5" y="13.5" width="17" height="6.5" rx="1.5"/><path d="M7 7.2h.1m0 9.6H7m4-9.6h6m-6 9.6h6"/>',
        'daemon' => '<path d="M5.2 10C3.4 8 3.2 5.6 4 3c1.1 2.3 2.7 3.6 4.8 4.1a9 9 0 0 1 6.4 0C17.3 6.6 18.9 5.3 20 3c.8 2.6.6 5-1.2 7a7.5 7.5 0 1 1-13.6 0Z"/>'
            . '<circle cx="9" cy="12.5" r="1" fill="currentColor" stroke="none"/><circle cx="15" cy="12.5" r="1" fill="currentColor" stroke="none"/>'
            . '<path d="M9.5 16q2.5 2.5 5 0"/>',
        'plug' => '<path d="M9 3.5v5m6-5v5M7 8.5h10V11a5 5 0 0 1-5 5h0a5 5 0 0 1-5-5Zm5 7.5v4.5M5 8.5h14"/>',
        'skills' => '<path d="m12 2.8 2.1 6.1 6.1 2.1-6.1 2.1-2.1 6.1-2.1-6.1L3.8 11l6.1-2.1Zm6 14.2h4m-2-2v4M3 4h4M5 2v4"/>',
        'git' => '<path fill="currentColor" stroke="none" transform="scale(0.307692308) translate(10 10) rotate(-45 29 29)"'
            . ' d="M5,58c-2.76142,0 -5,-2.23858 -5,-5v-48c0,-2.76142 2.23858,-5 5,-5h33v12.54404'
            . 'c-2.06553,0.94801 -3.5,3.03446 -3.5,5.45596c0,0.73514 0.13221,1.43941 0.37415,2.09031'
            . 'l-15.28384,15.28384c-0.6509,-0.24194 -1.35517,-0.37415 -2.09031,-0.37415c-3.31371,0 -6,2.68629 -6,6'
            . 'c0,3.31371 2.68629,6 6,6c3.31371,0 6,-2.68629 6,-6c0,-0.73514 -0.13221,-1.43941 -0.37415,-2.09031'
            . 'l14.87415,-14.87415l0,11.50851c-2.06553,0.94801 -3.5,3.03446 -3.5,5.45596c0,3.31371 2.68629,6 6,6'
            . 'c3.31371,0 6,-2.68629 6,-6c0,-2.42149 -1.43447,-4.50795 -3.5,-5.45596l0,-12.08808'
            . 'c2.06553,-0.94801 3.5,-3.03446 3.5,-5.45596c0,-2.42149 -1.43447,-4.50795 -3.5,-5.45596'
            . 'l0,-12.54404h10c2.76142,0 5,2.23858 5,5v48c0,2.76142 -2.23858,5 -5,5z"/>',
        'fork' => '<circle cx="7" cy="5" r="2"/><circle cx="7" cy="19" r="2"/><circle cx="17" cy="7" r="2"/><path d="M7 7v10m0-3a10 10 0 0 0 10-5"/>',
        'update' => '<path d="M3.5 12a8.5 8.5 0 0 1 14.5-6l2.5 2.5m0-5v5h-5"/><path d="M20.5 12a8.5 8.5 0 0 1-14.5 6l-2.5-2.5m0 5v-5h5"/>',
        'vault' => '<rect x="4.5" y="10.5" width="15" height="9.5" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5m-4 4v2"/>',
        'safe' => '<rect x="3.5" y="4" width="17" height="15" rx="2"/><circle cx="13" cy="11.5" r="3"/>'
            . '<path d="M13 8.5v3l2.6 1.5M13 11.5l-2.6 1.5M7 8.5v6M6 19v2m12-2v2"/>',
        'globe' => '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4.1" ry="9"/><path d="M3 12h18"/>',
        'database' => '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
        'cloud' => '<path d="M6.5 19h12a3.5 3.5 0 0 0 .3-7 6.2 6.2 0 0 0-12.1-1H6.5a4 4 0 0 0 0 8Z"/>',
        'cloudflare' => '<path d="M6.4 20h11.3a3.8 3.8 0 0 0 0-7.6h-1.1a5.5 5.5 0 0 0-10.5.1A3.8 3.8 0 0 0 6.4 20Z"/>'
            . '<path d="M17.5 2.4v1.5M17.5 7.7v1.5M14.1 5.8h1.5M19.4 5.8h1.5M15.1 3.4l1 1M18.9 7.2l1 1M19.9 3.4l-1 1"/>',
        'tunnel' => '<path d="M2.5 18.5v-6a9.5 9.5 0 0 1 19 0v6h-4.3v-6a5.2 5.2 0 0 0-10.4 0v6H2.5Z"/>'
            . '<path d="M12 3v4.3M3.7 7.9l3.8 2m12.8-2-3.8 2M2.5 14.5h4.3m10.4 0h4.3"/>'
            . '<path d="m10.5 14.7-2.7 7m5.7-7 2.7 7m-6.7-4.5h5m-6 2.6h7"/>',
        'mail' => '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3.5 6.5 7.3 6a1.9 1.9 0 0 0 2.4 0l7.3-6"/>',
        'telegram' => '<path d="m3 10 18-6-4 16-6-5-3 3v-5L3 10Zm5 3 13-9m-10 11 10-11"/>',
        'microphone' => '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11v1a6.5 6.5 0 0 0 13 0v-1M12 18.5V22m-3 0h6"/>',
        'paperclip' => '<path d="m9 13 6.5-6.5a2.8 2.8 0 0 1 4 4L11 19a4.5 4.5 0 0 1-6.4-6.4l8-8M8.5 14.5a1.5 1.5 0 1 0 2.1 2.1l6-6"/>',
        'schedule' => '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17m-12 4h3m2 0h3m-8 3h3"/>',
        'chat' => '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.6-3.3A7.5 7.5 0 1 1 20 11.5Z"/><path d="M9.4 11.5h.1m3 0h.1m3 0h.1"/>',
        'install' => '<path d="M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4"/>',
        'close' => '<path d="m6 6 12 12M18 6 6 18"/>',
        'plus' => '<path d="M12 5v14M5 12h14"/>',
        'archive' => '<rect x="3" y="4" width="18" height="4.5" rx="1"/><path d="M5 8.5v11h14v-11M10 13h4"/>',
        'restore' => '<path d="M4 11a8 8 0 1 1 1.6 6M4 5v6h6"/>',
        'edit' => '<path d="m15 5 4 4M4 20l1.1-5 10-10a2.8 2.8 0 0 1 4 4l-10 10L4 20Z"/>',
        'rename' => '<path d="M10 4h4m-2 0v16m-2 0h4M8 7H3v10h5m8-10h5v10h-5"/>',
        'signature' => '<path d="M3 17c4.5-3 8.5-8.2 7-11-1.8-3.3-5.7 2-4.8 7.3.8 4.3 4.8 4 7-.7 1.5 4.4 4.2 2.9 6.8.8M4 21h16"/>',
        'image' => '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="9" r="1.35"/><path d="m4 17 4.8-4.8 3.2 3.2 4.1-4.1 4.4 4.4"/>',
        'test' => '<path d="M9 3h6m-5 0v7l-4.7 7.4A2.3 2.3 0 0 0 7.2 21h9.6a2.3 2.3 0 0 0 1.9-3.6L14 10V3M8 14h8m-5 4h.1"/>',
        'stethoscope' => '<path d="M5 3H3v5a5 5 0 0 0 10 0V3h-2M8 13v2a5 5 0 0 0 10 0v-3"/><circle cx="18" cy="9.5" r="2.5"/>',
        'palette' => '<path d="M12 3a9 9 0 0 0 0 18h1.2a2 2 0 0 0 1.6-3.2 2 2 0 0 1 1.6-3.3H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3Z"/><circle cx="7.5" cy="11.5" r=".7"/><circle cx="10" cy="7.5" r=".7"/><circle cx="14.5" cy="7.5" r=".7"/><circle cx="17" cy="10.5" r=".7"/>',
        'delete' => '<path d="M4 7h16m-13 0 1 13h8l1-13m-7-3h4m-4 6v7m4-7v7"/>',
        'sliders' => '<path d="M5 5v14m7-14v14m7-14v14M3 10h4m3 5h4m3-7h4"/>',
        'settings' => '<path d="M10.2 1.75h3.6l.55 2.1 1.75.72 1.88-1.1 2.55 2.55-1.1 1.88.72 1.75 2.1.55v3.6l-2.1.55-.72 1.75 1.1 1.88-2.55 2.55-1.88-1.1-1.75.72-.55 2.1h-3.6l-.55-2.1-1.75-.72-1.88 1.1-2.55-2.55 1.1-1.88-.72-1.75-2.1-.55v-3.6l2.1-.55.72-1.75-1.1-1.88 2.55-2.55 1.88 1.1 1.75-.72z"/><circle cx="12" cy="12" r="3"/>',
        'check' => '<circle cx="12" cy="12" r="9"/><path d="m8.4 12 2.4 2.4 4.8-4.8"/>',
        'alert' => '<circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/>',
        'error' => '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6m0-6-6 6"/>',
        'activity' => '<path d="M2.5 12h4l2.7-6.5 4.1 13 2.7-6.5h5.5"/>',
        'google' => '<path fill="currentColor" stroke="none" d="M21.7 10.2H12V14h5.6c-.6 2.5-2.7 4.1-5.6 4.1a6.1 6.1 0 1 1 4.1-10.6l2.9-2.8A10.1 10.1 0 1 0 12 22.1c6 0 10.8-4.6 9.7-11.9Z"/>',
        'spotify' => '<path fill="currentColor" fill-rule="evenodd" stroke="none" d="M12 1.8a10.2 10.2 0 1 0 0 20.4 10.2 10.2 0 1 0 0-20.4Z'
            . 'M5.8 7.5c4.6-1.4 9.8-.9 13.2 1.1a1 1 0 0 1-1 1.7c-3-1.7-7.6-2.1-11.6-.9a1 1 0 1 1-.6-1.9Z'
            . 'M6.6 11.1c3.9-1.2 8.1-.7 11.2 1.2a.85.85 0 0 1-.9 1.45c-2.6-1.6-6.4-2.1-9.8-1a.85.85 0 1 1-.5-1.65Z'
            . 'M7.3 14.5c3.5-.9 6.8-.5 9.3 1a.7.7 0 0 1-.7 1.2c-2.3-1.4-5-1.6-8.3-.8a.72.72 0 1 1-.3-1.4Z"/>',
        'todoist' => '<g transform="scale(.125)">'
            . '<path stroke-width="12" d="m31 118 23.77 13.33a6 6 0 0 0 5.93 0L108 104m-77-8 23.77 13.33a6 6 0 0 0 5.93 0L108 82m-77-8 23.77 13.33a6 6 0 0 0 5.93 0L108 60"/>'
            . '<path fill="currentColor" stroke="none" d="M156 36v120H36V36h120m6.6-12H29.4a5.4 5.4 0 0 0-5.4 5.4v133.2a5.4 5.4 0 0 0 5.4 5.4h133.2a5.4 5.4 0 0 0 5.4-5.4V29.4a5.4 5.4 0 0 0-5.4-5.4Z"/>'
            . '</g>',
        'forward-email' => '<g transform="translate(2 2.3) scale(.625)">'
            . '<path stroke-width="2.2" d="M30.9 15.9c0 8.4-6.7 14-14.9 14S1.1 24.4 1.1 15.9C1.1 7.4 7.8 1.1 16 1.1s14.9 6.4 14.9 14.8Z"/>'
            . '<path transform="translate(0 .4) scale(1 .93)" fill="currentColor" fill-rule="evenodd" stroke="none"'
            . ' d="M29.114 17.27c0 6.025-5.862 11.223-13.092 11.223S2.93 23.295 2.93 17.27 8.791 6.848 16.022 6.848c7.23 0 13.092 4.397 13.092 10.422Z'
            . ' M7.7 15.7a1.8 2.4 0 1 0 3.6 0 1.8 2.4 0 1 0-3.6 0Z'
            . ' M20.4 15.7a1.8 2.4 0 1 0 3.6 0 1.8 2.4 0 1 0-3.6 0Z'
            . ' M12.7 20.1c0-1.2 1.5-.3 3.3-.3s3.3-.9 3.3.3c0 1.5-1.5 2.8-3.3 2.8s-3.3-1.3-3.3-2.8Z"/></g>',
        'notion' => '<path transform="translate(1.9 1.6) scale(.075)" fill="currentColor" fill-rule="evenodd" stroke="none"'
            . ' d="M256.5 64.266c0-8.886-3.128-13.496-11.025-18.098l-47.878-28.3c-8.887-5.107-13.662-6.256-24.189-5.764L27.628 20.99'
            . 'C18.416 21.648 12 28.395 12 37.607v157.955c0 6.581.823 9.543 4.443 15.136l27.974 44.916c4.935 7.897 10.367 10.693 19.911 10.036'
            . 'l175.721-10.693c9.544-.658 16.451-7.731 16.451-17.441z'
            . 'm-39.822-15.302c1.149.823.989 2.139-.658 2.139L68.107 60.148c-3.128.166-4.768-.325-7.239-2.304L39.15 39.254'
            . 'c-1.315-1.149-.823-2.796 1.15-2.796l134.749-8.229c3.454-.332 4.935.166 7.571 1.647z'
            . 'M62.675 88.448c0-4.775 3.453-8.395 8.228-8.72l157.623-9.71c4.769-.166 8.229 2.962 8.229 7.73l-.166 149.726'
            . 'c.166 4.769-3.454 8.389-8.229 8.721l-157.457 9.543c-4.775.332-8.228-2.962-8.228-7.73z'
            . 'm28.14 127.842c-.166 1.481.823 2.305 2.304 2.305l35.871-2.139c1.481-.166 2.47-1.149 2.304-2.63l.166-8.72'
            . 'c-.166-1.482-.989-2.631-2.47-2.471l-1.973.166c-4.277.166-6.09-1.149-5.924-5.758v-62.357l53.969 76.835'
            . 'c.989 1.315 1.972 1.973 3.785 1.813l21.061-1.315c1.481 0 2.63-1.149 2.47-2.63l.166-92.469c-.166-4.61 1.481-6.25 5.924-6.582h1.813'
            . 'c1.481-.166 2.471-1.315 2.471-2.796v-8.72c.166-1.482-.99-2.471-2.471-2.305l-35.704 2.139c-1.481.165-2.471 1.149-2.471 2.63v8.72'
            . 'c0 1.481 1.149 2.47 2.471 2.47l2.138-.166c4.277-.166 5.924 1.15 5.924 5.759v50.508l-47.712-65.319'
            . 'c-1.315-1.647-2.139-1.972-3.952-1.972l-38.667 2.47c-1.48 0-2.47.99-2.47 2.471v9.211c.166 1.482.99 2.631 2.47 2.471l3.454-.166'
            . 'c3.454-.166 5.426 2.305 5.426 5.758v74.697c.166 4.609-1.48 6.25-5.924 6.416l-2.138.166c-1.482.166-2.471 1.315-2.471 2.796l.166 8.72z"/>',
        'omie' => '<path transform="translate(1 1) scale(.183333)" fill="currentColor" stroke="none"'
            . ' d="M5.7 59.9c0 31.6 24.3 52.8 54.6 52.8 30.4 0 54.6-21.1 54.6-52.8 0-15.3-5.5-29-13.9-37.6'
            . 'C75.6-3.6 53.3 11 47.8 24c-1.1 2.6-.5 4.8 2.8 6.5l44.5 27.8c2 1.1 2 3.9 0 5l-54 26.5'
            . 'c-1.9 1-4.1-.4-4.1-2.5V41c0-17.4 2-23.7 3.5-27.9 1.1-3.2-.5-4.2-2.8-3.1C33.7 12 5.7 30.5 5.7 59.9z"/>',
        'vintem' => '<path fill="currentColor" stroke="none" d="M4.15 4.45h1.42c1.45 0 2.56.68 3.24 2.03l2.93 5.86 4.75-8.03c.76-1.29 1.86-1.95 3.3-1.95h.48c1.95 0 2.94 1.67 2.03 3.33l-3.87 7.19c-2.87 2.06-6.43 3.39-9.81 3.86 2.79.5 5.85-.34 8.75-1.89l-2.65 4.94a3.34 3.34 0 0 1-3.04 1.85c-1.32 0-2.31-.63-2.98-1.85L1.97 7.69C1.13 6.13 2.25 4.45 4.15 4.45Z"/>',
        'arrow-left' => '<path d="M20 12H4m6-6-6 6 6 6"/>',
        'arrow-right' => '<path d="M4 12h15m-6-6 6 6-6 6"/>',
        'external-link' => '<path d="M13 5h6v6m0-6-9 9m0-9H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-4"/>',
        'logout' => '<path d="M10 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h5m-1-8h12m-4-4 4 4-4 4"/>',
        'arrow-up' => '<path d="M12 20V4m-6 6 6-6 6 6"/>',
        'file' => '<path d="M6 3.5h8l4 4v13H6V3.5Zm8 0v5h4M9 12h6m-6 4h6"/>',
        'memory' => '<path d="M8 3H4a1 1 0 0 0-1 1v12m10 5H8a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v6l-8 8Z"/><path d="M13 21v-6a2 2 0 0 1 2-2h6M10 9h7"/>',
        'pdf' => '<path d="M4 9V4a2 2 0 0 1 2-2h8l5 5v2m-5-7v5h5M3 20v-7h2a2 2 0 0 1 0 4H3m7 3v-7h1a3.5 3.5 0 0 1 0 7h-1Zm8 0v-7h4m-4 3.5h3"/>',
        'ocr' => '<path d="M3 8V4a1 1 0 0 1 1-1h4m8 0h4a1 1 0 0 1 1 1v4M3 16v4a1 1 0 0 0 1 1h4m8 0h4a1 1 0 0 0 1-1v-4M8 7v2m0-2h8v2m-4-2v10m-2 0h4M2 12h6m8 0h6"/>',
        'excel' => '<path d="M9 3h11a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H9m5-18v18m0-13h7m-7 4h7m-7 4h7"/><rect x="2" y="6" width="12" height="12" rx="1.5"/><path d="m6 9 4 6m0-6-4 6"/>',
        'data-tables' => '<rect x="2.5" y="3.5" width="19" height="17" rx="2"/><path d="M2.5 9h19m-19 5.75h19M9 9v11.5M15 9v11.5"/>',
        'folder' => '<path d="M3.5 7a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2Z"/>',
        'folder-search' => '<path d="M12 18.5H5.5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2H9l2 2h7.5a2 2 0 0 1 2 2v2"/><circle cx="16.5" cy="15" r="3.5"/><path d="m19 17.5 2.5 2.5"/>',
        'clock' => '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l2.8 2"/>',
        'bell' => '<path d="M18 10a6 6 0 0 0-12 0c0 5-2 5-2 7h16c0-2-2-2-2-7ZM10 20a2.5 2.5 0 0 0 4 0M12 2v2"/>',
        'devices' => '<rect x="2.5" y="4" width="15.5" height="12" rx="2"/><path d="M10 16v4m-4 0h7"/><rect x="15" y="9" width="7" height="12" rx="1.5" fill="var(--surface)"/><path d="M18 18.5h1"/>',
        'calendar' => '<rect x="3.5" y="5.5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17"/>',
        'calendar-today' => '<rect x="3.5" y="5.5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17"/><circle cx="12" cy="15.5" r="1.5" fill="currentColor"/>',
        'calendar-week' => '<rect x="3.5" y="5.5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17m-12 5.5h7m-2.5-2.5 2.5 2.5-2.5 2.5"/>',
        'calendar-plus' => '<rect x="3.5" y="5.5" width="17" height="15" rx="2"/><path d="M7.5 3.5v4m9-4v4m-13 3h17M12 13v5.5m-2.75-2.75h5.5"/>',
        'sunrise' => '<path d="M3 17h18M5 21h14m-11-4a4 4 0 1 1 8 0M12 3v3m-6.4 2.6 2.1 2.1m10.7-2.1-2.1 2.1"/>',
        'copy' => '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
        'user' => '<circle cx="12" cy="8" r="3.5"/><path d="M5 20v-1.5a7 7 0 0 1 14 0V20"/>',
        'key' => '<circle cx="8" cy="10" r="4.5"/><path d="m11.2 13.2 7 7 2-2-2-2 1.5-1.5-2-2-1.5 1.5-2.5-2.5M8 10h.01"/>',
        'eye' => '<path d="M3 12s3.3-5.5 9-5.5 9 5.5 9 5.5-3.3 5.5-9 5.5S3 12 3 12Z"/><circle cx="12" cy="12" r="2.4"/>',
        'eye-off' => '<path d="m4 4 16 16m-2.7-4.5A13 13 0 0 0 21 12s-3.3-5.5-9-5.5a9 9 0 0 0-2.6.4M6.6 8.2A15.8 15.8 0 0 0 3 12s3.3 5.5 9 5.5a9 9 0 0 0 3.1-.5"/>',
        'search' => '<circle cx="10.6" cy="10.6" r="5.7"/><path d="m14.8 14.8 4.7 4.7"/>',
        default => '<path d="m12 3.5 9 5-9 5-9-5 9-5Zm-8.8 8.6 8.8 5 8.8-5m-17.6 4 8.8 5 8.8-5"/>',
    };

    return '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' . $path . '</svg>';
};

require __DIR__ . '/view-components.php';

$isChat = $section === 'conversas';
$isGit = $section === 'git';
$current = $sections[$section] ?? ['label' => 'Conversas', 'icon' => 'chat'];
$navigationGroups = ['main' => [], 'settings' => []];
foreach ($sections as $id => $item) {
    if (!in_array($id, ['conversas', 'tarefas', 'notas'], true) && !($item['hidden'] ?? false)) {
        $navigationGroups[$item['menu'] ?? 'main'][$item['group']][] = [$id, $item];
    }
}

$renderNavigation = static function (array $groups) use ($section, $escape, $sectionUrl, $icon): void {
    foreach ($groups as $group => $items) : ?>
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

if ($portalResponse !== null) {
    $fragments = $portalResponse['fragments'];
    if ($fragments !== []) {
        ob_start();
        if (in_array('portal-update', $fragments, true)) {
            require __DIR__ . '/view-update.php';
        }
        if (array_intersect($fragments, ['portal-view', 'portal-settings-panel'])) {
            require __DIR__ . '/view-workspace.php';
        } elseif ($isMcpDocument && in_array($section . '-diagnostics', $fragments, true)) {
            require __DIR__ . '/mcp-documents-view.php';
        } elseif ($section === 'keepass' && $keepassSettingsMode === 'real' && in_array('keepass-profiles', $fragments, true)) {
            require __DIR__ . '/keepass-view.php';
        } elseif ($section === 'keepass-access') {
            require __DIR__ . '/keepass-access-view.php';
        } elseif ($isPublicationSettings) {
            require __DIR__ . ($section === 'cloudflare' ? '/cloudflare-view.php' : '/miniapps-view.php');
        }
        $portalResponse['markup'] = ob_get_clean();
    }
    if ($portalResponse['navigation'] ?? false) {
        $portalResponse['section'] = $section;
        $portalResponse['title'] = $skin['displayName'] ?? $instance['name'];
        $portalResponse['chat'] = $isChat ? (($chatLive ?? false) ? 'live' : 'preview') : null;
    }
    portalJson($portalResponse, $portalStatus ?? ($portalResponse['ok'] ? 200 : (!empty($portalResponse['conflict']) ? 409 : 422)));
}
$showSettingsMenu = ($_GET['menu'] ?? ($current['menu'] ?? null)) === 'settings';
$menuUrl = static fn (string $menu): string => '?menu=' . $menu . '&' . substr($returnToSection, 1);
$settingsTitle = 'Configurações';
$moduleImports = [];
foreach (glob(__DIR__ . '/../public/assets/*.js') ?: [] as $file) {
    $name = basename($file);
    $moduleImports['/assets/' . $name] = '/' . $versionedAsset($name);
}
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?= $escape($skin['displayName'] ?? $instance['name']) ?></title>
    <?php require __DIR__ . '/pwa-head.php'; ?>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('app.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-diff.css')) ?>" data-skills-diff-style>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('miniapps-catalog.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-email.css')) ?>">
    <script src="<?= $escape($versionedAsset('mcp-email.js')) ?>" defer></script>
    <script src="<?= $escape($versionedAsset('keepass-entry-path.js')) ?>" defer></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-ssh.css')) ?>">
    <script src="<?= $escape($versionedAsset('mcp-ssh.js')) ?>" defer></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-browser.css')) ?>">
    <script src="<?= $escape($versionedAsset('mcp-browser.js')) ?>" type="module"></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-profile-catalog.css')) ?>">
    <script src="<?= $escape($versionedAsset('mcp-profile-catalog.js')) ?>" defer></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-documents.css')) ?>">
    <script src="<?= $escape($versionedAsset('mcp-documents.js')) ?>" defer></script>
    <script src="<?= $escape($versionedAsset('mcp-memory.js')) ?>" defer></script>
    <script src="<?= $escape($versionedAsset('mcp-email-monitor.js')) ?>" defer></script>
    <script src="<?= $escape($versionedAsset('mcp-email-signature.js')) ?>" type="module"></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('chat.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('markdown-input.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('memory-assistant.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('projects.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('tasks.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('panel-resize.css')) ?>">
    <script src="<?= $escape($versionedAsset('chat-viewport.js')) ?>" type="module"></script>
    <link rel="stylesheet" href="assets/chat-format.css">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('cloudflare.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('eccovox.css')) ?>">
    <script src="<?= $escape($versionedAsset('eccovox.js')) ?>" defer></script>
    <link rel="stylesheet" href="<?= $escape($versionedAsset('keepass.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('keepass-vault.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('portal.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-memory.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('portal-notifications.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('web-notifications.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('python-maintenance.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('android.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('codex-settings.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('execution-settings.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('specialists.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('daemon-controls.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('public-hosts.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('mcp-profile-oauth.css')) ?>">
    <link rel="stylesheet" href="<?= $escape($versionedAsset('skin.css')) ?>">
    <?php if ($skin['custom']) : ?>
        <link rel="stylesheet" href="<?= $escape(skinAssetUrl($skin, 'skin-css')) ?>">
    <?php endif; ?>
    <?php if (($skinEditor['preview'] ?? null) !== null) : ?>
        <style nonce="<?= $escape($scriptNonce) ?>"><?= skinCss($skinEditor['preview'], '.skin-preview', $skinEditor['images']['background']['url'] ?? null) ?></style>
    <?php endif; ?>
    <script type="importmap" nonce="<?= $escape($scriptNonce) ?>"><?= json_encode(['imports' => (object) $moduleImports], JSON_HEX_TAG | JSON_THROW_ON_ERROR) ?></script>
    <script src="<?= $escape($versionedAsset('portal.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('keyboard-shortcuts.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('public-hosts.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('mcp-profile-oauth.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('skin.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('keepass-vault.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('panel-resize.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('codex-usage.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('codex-settings.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('execution-settings.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('web-notifications.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('native-panel.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('python-maintenance.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('android.js')) ?>" type="module"></script>
    <?php // Ative os links somente após o portal registrar a navegação parcial e os módulos da página. ?>
    <script src="<?= $escape($versionedAsset('settings-drawer.js')) ?>" defer></script>
    <script src="<?= $escape($versionedAsset('specialists-settings.js')) ?>" type="module"></script>
    <script src="<?= $escape($versionedAsset('cloudflare.js')) ?>" type="module"></script>
</head>
<body>
<a class="skip-link" href="#main-content">Ir para o conteúdo</a>
<div class="app-shell<?= $isChat ? ' chat-shell' : '' ?>" data-settings-shell
    <?php if ($conversationsEnabled && isset($_SESSION['webAuth']['account'])) : ?>
     data-notice-scope="<?= hash_hmac('sha256', 'onmyoji/web-notifications/v1', $_SESSION['webAuth']['account']) ?>"
     data-notice-csrf="<?= $escape($csrf) ?>"
    <?php endif; ?>>
    <header class="topbar">
        <button class="brand settings-toggle" type="button" data-settings-toggle aria-controls="settings-drawer" aria-expanded="true" aria-label="<?= $escape($interfaceName . ' · Menu principal') ?>" title="Menu principal" disabled>
            <img src="<?= $escape(skinMenuLogoUrl($skin)) ?>" alt="" width="56" height="56">
            <span class="brand-name"><?= $escape($interfaceName) ?></span>
        </button>
        <div class="header-tools">
            <button class="topbar-shortcuts-button" type="button" data-keyboard-shortcuts-trigger
                    aria-label="Atalhos de teclado" aria-haspopup="dialog" aria-controls="keyboard-shortcuts" title="Atalhos de teclado">
                <?= $icon('keyboard') ?>
            </button>
            <?php require __DIR__ . '/view-topbar-codex-usage.php'; ?>
            <?php require __DIR__ . '/view-update.php'; ?>
        </div>
    </header>

    <div class="workspace">
        <aside class="sidebar" id="settings-drawer" data-settings-drawer data-settings-view="<?= $showSettingsMenu ? 'settings' : 'main' ?>" aria-labelledby="settings-drawer-title">
            <div class="sidebar-header">
                <div class="sidebar-heading">
                    <a class="sidebar-back" href="<?= $escape($menuUrl('main')) ?>" data-settings-back data-drawer-view="settings"
                       aria-label="Voltar ao menu principal" title="Voltar ao menu principal"<?= $showSettingsMenu ? '' : ' hidden' ?>><?= $icon('arrow-left') ?></a>
                    <h2 class="sidebar-title" id="settings-drawer-title" data-settings-title data-settings-main-title="<?= $escape($interfaceName) ?>"
                        data-settings-secondary-title="<?= $escape($settingsTitle) ?>"><?= $escape($showSettingsMenu ? $settingsTitle : $interfaceName) ?></h2>
                </div>
                <button class="sidebar-close" type="button" data-settings-close aria-label="Recolher menu" title="Recolher menu" hidden>
                    <?= $icon('close') ?>
                </button>
            </div>
            <nav class="sidebar-scroll" aria-label="Navegação principal" data-drawer-view="main"<?= $showSettingsMenu ? ' hidden' : '' ?>>
                <a class="section-link conversations-link" href="<?= $escape($sectionUrl('conversas')) ?>"<?= $isChat ? ' aria-current="page"' : '' ?>>
                    <?= $icon('chat') ?>
                    <span>Conversas</span>
                </a>
                <a class="section-link conversations-link" href="<?= $escape($sectionUrl('tarefas')) ?>"<?= $section === 'tarefas' ? ' aria-current="page"' : '' ?>>
                    <?= $icon('schedule') ?>
                    <span>Tarefas</span>
                </a>
                <a class="section-link conversations-link" href="<?= $escape($sectionUrl('notas')) ?>"<?= $section === 'notas' ? ' aria-current="page"' : '' ?>>
                    <?= $icon('file') ?>
                    <span>Notas</span>
                </a>
                <?php $renderNavigation($navigationGroups['main']); ?>
            </nav>
            <nav class="sidebar-scroll" aria-label="<?= $escape($settingsTitle) ?>" data-drawer-view="settings"<?= $showSettingsMenu ? '' : ' hidden' ?>>
                <?php $renderNavigation($navigationGroups['settings']); ?>
                <button class="pwa-install-menu" type="button" data-pwa-install hidden>
                    <?= $icon('install') ?>
                    <span>Instalar aplicativo</span>
                </button>
            </nav>
            <div class="sidebar-footer" data-drawer-view="main"<?= $showSettingsMenu ? ' hidden' : '' ?>>
                <a class="sidebar-settings-link" href="<?= $escape($menuUrl('settings')) ?>" data-settings-next>
                    <?= $icon('settings') ?>
                    <span><?= $escape($settingsTitle) ?></span>
                </a>
                <form class="admin-logout" method="post" action="/?auth=sair">
                    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                    <button class="sidebar-logout-button" type="submit">
                        <?= $icon('logout') ?>
                        <span>Sair deste dispositivo</span>
                    </button>
                </form>
            </div>
        </aside>
        <button class="settings-backdrop" type="button" data-settings-backdrop tabindex="-1" aria-hidden="true"></button>

        <main class="content<?= $isChat ? ' chat-content' : '' ?>" id="main-content" tabindex="-1">
            <?php require __DIR__ . '/view-workspace.php'; ?>
        </main>
    </div>
</div>
<?php require __DIR__ . '/view-keyboard-shortcuts.php'; ?>
<dialog id="portal-discard-changes" data-portal-dialog role="alertdialog"
        aria-labelledby="portal-discard-title" aria-describedby="portal-discard-description">
    <header class="panel-header"><h2 id="portal-discard-title">Descartar alterações?</h2></header>
    <p id="portal-discard-description" class="form-fields">As alterações deste formulário ainda não foram salvas.</p>
    <form class="form-footer" method="dialog">
        <button type="submit" value="keep" class="primary-button secondary-button" autofocus>Continuar editando</button>
        <button type="submit" value="discard" class="primary-button danger-button">Descartar alterações</button>
    </form>
</dialog>
<?php renderPortalNotificationStack(); ?>
</body>
</html>
