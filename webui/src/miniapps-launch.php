<?php

declare(strict_types=1);

$escape = static fn (string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?= $escape($title) ?></title>
    <link rel="stylesheet" href="/assets/app.css">
    <link rel="stylesheet" href="/assets/miniapps-catalog.css">
</head>
<body class="miniapps-launch">
<main class="miniapps-launch-main">
    <header class="miniapps-launch-header">
        <a class="primary-button secondary-button" href="/?section=apps">Voltar ao catálogo</a>
        <h1><?= $escape($title) ?></h1>
    </header>
    <?php if ($error === null) : ?>
        <iframe class="miniapps-frame" src="<?= $escape($path) ?>" title="<?= $escape($title) ?>"
                sandbox="allow-scripts allow-forms" referrerpolicy="no-referrer"></iframe>
    <?php else : ?>
        <p class="miniapps-launch-error" role="alert"><?= $escape($error) ?></p>
    <?php endif; ?>
</main>
</body>
</html>
