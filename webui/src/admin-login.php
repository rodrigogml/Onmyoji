<?php

declare(strict_types=1);

$escape = static fn (string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="theme-color" content="#0b101c">
    <title>Acesso administrativo · Onmyōji</title>
    <link rel="stylesheet" href="/assets/app.css">
</head>
<body>
<main class="admin-login">
    <section class="panel admin-login-panel" aria-labelledby="admin-login-title">
        <div class="brand">
            <img src="/?asset=logo" alt="" width="48" height="48">
            <span>Onmyōji</span>
        </div>
        <h1 id="admin-login-title">Acesso administrativo</h1>
        <?php if ($unavailable) : ?>
            <p role="alert">A autenticação administrativa está indisponível. Verifique a configuração local da instância.</p>
        <?php elseif (!$configured) : ?>
            <p>Crie a conta de administrador no assistente web, na máquina do Shikigami.</p>
            <p>Na raiz da instância, execute <code>python -B webui/start_setup.py</code>.</p>
        <?php else : ?>
            <?php if ($loginError !== '') : ?>
                <p class="admin-login-error" role="alert"><?= $escape($loginError) ?></p>
            <?php endif; ?>
            <form method="post" action="/?auth=entrar">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <label for="admin-username">Usuário</label>
                <input type="text" name="username" id="admin-username" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="64" required>
                <label for="admin-password">Senha</label>
                <input type="password" name="password" id="admin-password" autocomplete="current-password" required>
                <label class="admin-remember">
                    <input type="checkbox" name="remember" value="1">
                    Manter conectado neste dispositivo
                </label>
                <button class="primary-button" type="submit">Entrar</button>
            </form>
        <?php endif; ?>
    </section>
</main>
</body>
</html>
