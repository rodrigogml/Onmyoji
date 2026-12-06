<?php

declare(strict_types=1);

$name = htmlspecialchars(skinPwaName($skin, $instanceName), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$colors = skinPwaColors($skin);
$palette = $skin['palette'];
$background = skinPwaColor($palette['background'] ?? null, SKIN_PWA_DEFAULT_BACKGROUND);
$text = skinPwaColor($palette['text'] ?? null, '#f1f4fc');
$border = skinPwaColor($palette['border'] ?? null, '#263246');
$surface = skinPwaColor($palette['surface'] ?? null, '#121b2a');
$primary = skinPwaColor($palette['primary'] ?? null, '#f5cf74');
$ink = skinPwaColor($palette['primary_ink'] ?? null,
    $primary === '#f5cf74' ? '#17130c' : (skinPwaColorScheme($primary) === 'light' ? '#000000' : '#ffffff'));
$logo = isset($skin['logoPath']) ? skinPwaPng($skin['logoPath'], 128, 128, 1, 1, null) : null;
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="<?= skinPwaColorScheme($background) ?>">
    <meta name="theme-color" content="<?= $colors['theme'] ?>">
    <title><?= $name ?></title>
    <style>
        body {
            display: grid;
            place-items: center;
            min-height: 100svh;
            margin: 0;
            background: <?= $background ?>;
            color: <?= $text ?>;
            font: 1rem/1.6 system-ui, sans-serif;
        }
        main {
            box-sizing: border-box;
            width: min(32rem, calc(100% - 2rem));
            padding: clamp(1.25rem, 5vw, 2.5rem);
            border: 1px solid <?= $border ?>;
            border-radius: 1rem;
            background: <?= $surface ?>;
        }
        .brand { display: flex; gap: 0.65rem; align-items: center; margin: 0; font-weight: 650; }
        .brand img { display: block; width: 2rem; height: 2rem; }
        <?php if ($primary === '#f5cf74' && $surface === '#121b2a') : ?>
        .brand { color: #f5cf74; }
        <?php endif; ?>
        h1 { margin: 0.35rem 0 0; font-size: clamp(1.5rem, 4vw, 2rem); line-height: 1.15; }
        a {
            display: inline-block;
            margin-top: 0.5rem;
            padding: 0.55rem 0.9rem;
            border-radius: 0.5rem;
            background: <?= $primary ?>;
            color: <?= $ink ?>;
            font-weight: 650;
            text-decoration: none;
        }
        a:focus-visible { outline: 2px solid <?= $primary ?>; outline-offset: 3px; }
    </style>
</head>
<body>
    <main>
        <p class="brand">
            <?php if ($logo !== null) : ?>
                <img src="data:image/png;base64,<?= base64_encode($logo) ?>" alt="" width="32" height="32">
            <?php endif; ?>
            <?= $name ?>
        </p>
        <h1>Painel indisponível</h1>
        <p>Verifique a conexão e se o painel do Shikigami está em execução.</p>
        <a href="">Tentar novamente</a>
    </main>
</body>
</html>
