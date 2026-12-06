<?php

declare(strict_types=1);

require_once __DIR__ . '/notifications.php';
require_once __DIR__ . '/instance.php';
require_once __DIR__ . '/skin.php';

$escape = static fn (string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$instanceName = readInstance($root)['name'];
$skin = skinLoad($root);
$loginStyleHash = hash_file('sha256', __DIR__ . '/../public/assets/app.css');
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title><?= $escape($skin['displayName'] ?? $instanceName) ?></title>
    <?php require __DIR__ . '/pwa-head.php'; ?>
    <link rel="stylesheet" href="/assets/app.css?v=<?= $escape(substr((string) $loginStyleHash, 0, 16)) ?>">
    <link rel="stylesheet" href="/assets/portal-notifications.css">
    <?php if ($skin['custom']) : ?>
        <link rel="stylesheet" href="<?= $escape(skinAssetUrl($skin, 'skin-css')) ?>">
    <?php endif; ?>
    <script type="module" src="/assets/portal-notifications.js"></script>
</head>
<body>
<main id="main-content" class="admin-login" tabindex="-1">
    <div class="admin-login-layout">
        <img class="admin-login-logo" src="<?= $escape(skinLoginLogoUrl($skin)) ?>" alt="">
        <section class="panel admin-login-panel" aria-labelledby="admin-login-title">
            <h1 id="admin-login-title">Acesso administrativo</h1>
            <?php if ($unavailable) : ?>
                <?php renderPortalMessage('error', 'A autenticação administrativa está indisponível. Verifique a configuração local da instância.', 'admin:login'); ?>
                <a class="primary-button" href="<?= $escape($loginAction) ?>">Verificar novamente</a>
            <?php elseif (!$configured) : ?>
                <p>Crie a conta de administrador no assistente web, na máquina do Shikigami.</p>
                <p>Na raiz da instância, execute <code>python -B webui/start_setup.py</code>.</p>
            <?php else : ?>
                <?php renderPortalMessage('error', $loginError, 'admin:login'); ?>
                <form method="post" action="<?= $escape($loginAction) ?>">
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
            <button class="primary-button secondary-button pwa-install-login" type="button" data-pwa-install hidden>
                <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                     stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4"/>
                </svg>
                Instalar aplicativo
            </button>
        </section>
    </div>
</main>
<?php renderPortalNotificationStack(true); ?>
</body>
</html>
