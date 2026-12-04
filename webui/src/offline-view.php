<?php

declare(strict_types=1);

$name = htmlspecialchars($instanceName, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="dark">
    <meta name="theme-color" content="#0b101c">
    <title><?= $name ?></title>
    <style>
        body {
            display: grid;
            place-items: center;
            min-height: 100svh;
            margin: 0;
            background: #0b101c;
            color: #f1f4fc;
            font: 1rem/1.6 system-ui, sans-serif;
        }
        main {
            box-sizing: border-box;
            width: min(32rem, calc(100% - 2rem));
            padding: clamp(1.25rem, 5vw, 2.5rem);
            border: 1px solid #263246;
            border-radius: 1rem;
            background: #121b2a;
        }
        .brand { margin: 0; color: #f5cf74; font-weight: 650; }
        h1 { margin: 0.35rem 0 0; font-size: clamp(1.5rem, 4vw, 2rem); line-height: 1.15; }
        a {
            display: inline-block;
            margin-top: 0.5rem;
            padding: 0.55rem 0.9rem;
            border-radius: 0.5rem;
            background: #f5cf74;
            color: #17130c;
            font-weight: 650;
            text-decoration: none;
        }
        a:focus-visible { outline: 2px solid #f5cf74; outline-offset: 3px; }
    </style>
</head>
<body>
    <main>
        <p class="brand"><?= $name ?></p>
        <h1>Painel indisponível</h1>
        <p>Verifique a conexão e se o painel do Shikigami está em execução.</p>
        <a href="">Tentar novamente</a>
    </main>
</body>
</html>
