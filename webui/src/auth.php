<?php

declare(strict_types=1);

const WEB_AUTH_REMEMBER_SECONDS = 30 * 86400;
const WEB_AUTH_SESSION_SECONDS = 8 * 3600;
const WEB_AUTH_ATTEMPT_SECONDS = 15 * 60;
const WEB_AUTH_ATTEMPT_LIMIT = 5;

/** Conta única por instância, armazenada fora do document root. */
function webAccountPath(string $root): string
{
    return webAuthRoot($root) . DIRECTORY_SEPARATOR . implode(DIRECTORY_SEPARATOR, ['configs', 'web-ui', 'admin-auth.json']);
}

function readWebAccount(string $root): ?array
{
    $state = webAuthRead($root);
    return $state === null ? null : ['username' => $state['username']];
}

function validateWebAccountCredentials(string $username, string $password): void
{
    if (!webAuthValidUsername($username)) {
        throw new RuntimeException('Informe um usuário com até 64 letras, números, pontos, hífens ou sublinhados, começando por letra ou número.');
    }
    if (!preg_match('/\A[^\p{C}]{12,128}\z/u', $password)) {
        throw new RuntimeException('Informe uma senha com 12 a 128 caracteres, sem caracteres de controle.');
    }
}

/** Cria a conta uma vez. Um registro inválido não é substituído automaticamente. */
function createWebAccount(string $root, string $username, string $password): void
{
    validateWebAccountCredentials($username, $password);
    webAuthLocked($root, static function () use ($root, $username, $password): void {
        if (webAuthRead($root) !== null) {
            throw new RuntimeException('A conta administrativa desta instância já foi criada.');
        }
        $id = bin2hex(random_bytes(32));
        $hash = password_hash(webAuthPasswordProof($id, $password), PASSWORD_DEFAULT);
        $directory = webAuthDirectory($root, ['configs', 'web-ui'], true);
        webAuthProtectFromGit($root, $directory);
        webAuthSave($root, [
            'version' => 1,
            'id' => $id,
            'username' => $username,
            'passwordHash' => $hash,
            'tokens' => [],
            'attempts' => [],
        ]);
    });
}

/**
 * Abre uma sessão do painel vinculada à raiz e ao transporte.
 * O chamador informa HTTPS com base no servidor local, sem aceitar cabeçalhos de proxy.
 */
function startWebSession(string $root, bool $secure): void
{
    $transport = $secure ? 'https' : 'http';
    $name = webAuthCookieName($root, $secure, 'SESSION');
    $directory = webAuthDirectory($root, ['tmp', 'web-ui', 'admin-sessions', $transport], true);
    if (session_status() !== PHP_SESSION_ACTIVE && !@session_start([
        'name' => $name,
        'save_path' => $directory,
        'use_strict_mode' => 1,
        'use_only_cookies' => 1,
        'use_trans_sid' => 0,
        'cookie_httponly' => 1,
        'cookie_secure' => (int) $secure,
        'cookie_samesite' => 'Strict',
        'cookie_lifetime' => 0,
        'cookie_path' => '/',
        'cookie_domain' => '',
        'gc_maxlifetime' => WEB_AUTH_SESSION_SECONDS,
    ])) {
        throw new RuntimeException('Não foi possível iniciar a sessão administrativa.');
    }
    webAuthRequireSession($root, $secure);
    $_SESSION['csrf'] ??= bin2hex(random_bytes(32));
}

/** Identifica a conta autenticada e aceita um token de lembrança válido. */
function currentWebUser(string $root, bool $secure): ?string
{
    webAuthRequireSession($root, $secure);
    $state = webAuthRead($root);
    if ($state === null) {
        unset($_SESSION['webAuth']);
        return null;
    }
    $now = time();
    $transport = $secure ? 'https' : 'http';
    $cookie = $_COOKIE[webAuthCookieName($root, $secure, 'REMEMBER')] ?? null;
    $hasRememberCookie = is_string($cookie) && preg_match('/\A([a-f0-9]{32})\.([a-f0-9]{64})\z/', $cookie, $matches);
    $session = $_SESSION['webAuth'] ?? null;
    if (is_array($session) && ($session['account'] ?? null) === $state['id']
        && ($session['transport'] ?? null) === $transport
        && is_int($session['expires'] ?? null) && $session['expires'] > $now) {
        $selector = $session['selector'] ?? null;
        $token = is_string($selector) ? webAuthValidToken($state, $selector, $transport, $now) : null;
        if ($selector === null || $token !== null) {
            // Atualiza a política do cookie emitido por versões anteriores quando ele ainda é apresentado.
            if ($token !== null && ($session['rememberCookieLax'] ?? false) !== true
                && $hasRememberCookie && $selector === $matches[1]
                && hash_equals($token['digest'], hash('sha256', $matches[2]))) {
                webAuthRememberCookie($root, $secure, $matches[0], $token['expires']);
            }
            $_SESSION['webAuth']['expires'] = $now + WEB_AUTH_SESSION_SECONDS;
            return $state['username'];
        }
    }
    unset($_SESSION['webAuth']);

    if (!$hasRememberCookie) {
        return null;
    }
    return webAuthLocked($root, static function () use ($root, $secure, $transport, $now, $matches): ?string {
        $current = webAuthRead($root);
        if ($current === null) {
            return null;
        }
        $token = webAuthValidToken($current, $matches[1], $transport, $now);
        if ($token === null || !hash_equals($token['digest'], hash('sha256', $matches[2]))) {
            return null;
        }
        webAuthActivate($current['id'], $transport, $matches[1]);
        webAuthRememberCookie($root, $secure, $matches[0], $token['expires']);
        return $current['username'];
    });
}

/** Retorna authenticated, invalid ou limited. O chamador valida CSRF antes do POST. */
function loginWebAccount(
    string $root, bool $secure, string $username, string $password, bool $remember, string $clientAddress,
): string {
    webAuthRequireSession($root, $secure);
    $transport = $secure ? 'https' : 'http';
    $client = hash('sha256', inet_pton($clientAddress) ?: 'unknown');
    $now = time();
    return webAuthLocked($root, static function () use ($root, $secure, $transport, $username, $password, $remember, $client, $now): string {
        $state = webAuthRead($root);
        if ($state === null) {
            return 'invalid';
        }
        $state['tokens'] = array_filter($state['tokens'], static fn (array $token): bool => $token['expires'] > $now);
        $state['attempts'] = array_filter($state['attempts'], static fn (array $entry): bool => $entry['expires'] > $now);
        $attempt = $state['attempts'][$client] ?? ['count' => 0, 'expires' => $now + WEB_AUTH_ATTEMPT_SECONDS];
        if ($attempt['count'] >= WEB_AUTH_ATTEMPT_LIMIT) {
            return 'limited';
        }
        $verified = strlen($password) <= 512
            && password_verify(webAuthPasswordProof($state['id'], $password), $state['passwordHash']);
        if (!$verified || !hash_equals($state['username'], $username)) {
            $attempt['count']++;
            $state['attempts'][$client] = $attempt;
            webAuthSave($root, $state);
            return $attempt['count'] >= WEB_AUTH_ATTEMPT_LIMIT ? 'limited' : 'invalid';
        }

        unset($state['attempts'][$client]);
        $selector = null;
        if ($remember) {
            $selector = bin2hex(random_bytes(16));
            $secret = bin2hex(random_bytes(32));
            $expiration = $now + WEB_AUTH_REMEMBER_SECONDS;
            $state['tokens'][$selector] = ['digest' => hash('sha256', $secret), 'expires' => $expiration, 'transport' => $transport];
        }
        webAuthSave($root, $state);
        webAuthActivate($state['id'], $transport, $selector);
        if ($selector !== null) {
            webAuthRememberCookie($root, $secure, $selector . '.' . $secret, $expiration);
        } else {
            webAuthRememberCookie($root, $secure, '', $now - 3600);
        }
        return 'authenticated';
    });
}

/** Revoga a lembrança associada a esta sessão e descarta a sessão autenticada. */
function logoutWebAccount(string $root, bool $secure): void
{
    webAuthRequireSession($root, $secure);
    $selector = $_SESSION['webAuth']['selector'] ?? null;
    $account = $_SESSION['webAuth']['account'] ?? null;
    $transport = $secure ? 'https' : 'http';
    if (is_string($selector) && is_string($account)) {
        webAuthLocked($root, static function () use ($root, $selector, $account, $transport): void {
            $state = webAuthRead($root);
            if ($state !== null && $state['id'] === $account && ($state['tokens'][$selector]['transport'] ?? null) === $transport) {
                unset($state['tokens'][$selector]);
                webAuthSave($root, $state);
            }
        });
    }
    $_SESSION = [];
    if (!session_regenerate_id(true)) {
        throw new RuntimeException('Não foi possível encerrar a sessão administrativa.');
    }
    $_SESSION['csrf'] = bin2hex(random_bytes(32));
    webAuthRememberCookie($root, $secure, '', time() - 3600);
}

function webAuthRoot(string $root): string
{
    $real = realpath($root);
    if ($real === false || !is_dir($real)) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }
    return rtrim($real, DIRECTORY_SEPARATOR);
}

function webAuthCookieName(string $root, bool $secure, string $kind): string
{
    $path = webAuthRoot($root);
    $instance = substr(hash('sha256', PHP_OS_FAMILY === 'Windows' ? strtolower($path) : $path), 0, 24);
    return 'ONMYOJI_ADMIN_' . $kind . '_' . ($secure ? 'HTTPS' : 'HTTP') . '_' . $instance;
}

function webAuthRequireSession(string $root, bool $secure): void
{
    if (session_status() !== PHP_SESSION_ACTIVE || session_name() !== webAuthCookieName($root, $secure, 'SESSION')) {
        throw new RuntimeException('A sessão administrativa desta instância não está disponível.');
    }
}

function webAuthActivate(string $account, string $transport, ?string $selector): void
{
    if (!session_regenerate_id(true)) {
        throw new RuntimeException('Não foi possível proteger a nova sessão administrativa.');
    }
    $_SESSION = [
        'csrf' => bin2hex(random_bytes(32)),
        'webAuth' => [
            'account' => $account, 'transport' => $transport,
            'selector' => $selector, 'expires' => time() + WEB_AUTH_SESSION_SECONDS,
        ],
    ];
}

/**
 * Emite ou remove a lembrança persistente. A política Lax permite enviar o token
 * em uma navegação de primeiro nível iniciada fora do painel.
 *
 * @throws RuntimeException Se o cabeçalho do cookie não puder ser enviado.
 */
function webAuthRememberCookie(string $root, bool $secure, string $value, int $expires): void
{
    if (!setcookie(webAuthCookieName($root, $secure, 'REMEMBER'), $value, [
        'expires' => $expires, 'path' => '/', 'secure' => $secure, 'httponly' => true, 'samesite' => 'Lax',
    ])) {
        throw new RuntimeException('Não foi possível atualizar a lembrança desta sessão.');
    }
    if ($value !== '') {
        $_SESSION['webAuth']['rememberCookieLax'] = true;
    }
}

function webAuthValidUsername(string $username): bool
{
    return preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z/', $username) === 1;
}

function webAuthPasswordProof(string $account, string $password): string
{
    // Um valor de 64 bytes evita o truncamento do bcrypt para senhas Unicode longas.
    return hash_hmac('sha256', "onmyoji-web-admin\0" . $password, $account);
}

function webAuthValidToken(array $state, string $selector, string $transport, int $now): ?array
{
    $token = $state['tokens'][$selector] ?? null;
    return $token !== null && $token['transport'] === $transport && $token['expires'] > $now ? $token : null;
}

/** Verifica cada ancestral antes de ler ou criar um diretório do painel. */
function webAuthDirectory(string $root, array $parts, bool $create): ?string
{
    $path = webAuthRoot($root);
    foreach ($parts as $part) {
        $path .= DIRECTORY_SEPARATOR . $part;
        clearstatcache(true, $path);
        if (!file_exists($path) && !is_link($path)) {
            if (!$create) {
                return null;
            }
            @mkdir($path, 0700);
        }
        $expected = realpath($path);
        $matches = $expected !== false && (PHP_OS_FAMILY === 'Windows'
            ? strcasecmp($expected, $path) === 0 : $expected === $path);
        if (!$matches || !is_dir($path) || is_link($path) || !is_readable($path)
            || (PHP_OS_FAMILY !== 'Windows' && !is_executable($path))) {
            throw new RuntimeException('O diretório privado do painel está indisponível.');
        }
    }
    return $path;
}

function webAuthRead(string $root): ?array
{
    $directory = webAuthDirectory($root, ['configs', 'web-ui'], false);
    if ($directory === null) {
        return null;
    }
    $path = webAccountPath($root);
    clearstatcache(true, $path);
    if (!file_exists($path) && !is_link($path)) {
        return null;
    }
    $contents = is_file($path) && !is_link($path) ? @file_get_contents($path, false, null, 0, 1048577) : false;
    try {
        $state = $contents === false || strlen($contents) > 1048576 ? null : json_decode($contents, true, 8, JSON_THROW_ON_ERROR);
        if (!is_array($state) || ($state['version'] ?? null) !== 1
            || !is_string($state['id'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $state['id'])
            || !is_string($state['username'] ?? null) || !webAuthValidUsername($state['username'])
            || !is_string($state['passwordHash'] ?? null) || password_get_info($state['passwordHash'])['algoName'] === 'unknown'
            || !is_array($state['tokens'] ?? null) || !is_array($state['attempts'] ?? null)) {
            throw new RuntimeException('O registro da conta administrativa está inválido ou indisponível.');
        }
        foreach ($state['tokens'] as $selector => $token) {
            if (!preg_match('/\A[a-f0-9]{32}\z/', (string) $selector) || !is_array($token)
                || !is_string($token['digest'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $token['digest'])
                || !is_int($token['expires'] ?? null) || !in_array($token['transport'] ?? '', ['http', 'https'], true)) {
                throw new RuntimeException('O registro da conta administrativa está inválido ou indisponível.');
            }
        }
        foreach ($state['attempts'] as $client => $attempt) {
            if (!preg_match('/\A[a-f0-9]{64}\z/', (string) $client) || !is_array($attempt)
                || !is_int($attempt['count'] ?? null) || $attempt['count'] < 1
                || !is_int($attempt['expires'] ?? null)) {
                throw new RuntimeException('O registro da conta administrativa está inválido ou indisponível.');
            }
        }
        return $state;
    } catch (JsonException $error) {
        throw new RuntimeException('O registro da conta administrativa está inválido ou indisponível.', 0, $error);
    }
}

function webAuthLocked(string $root, callable $operation): mixed
{
    $directory = webAuthDirectory($root, ['tmp', 'web-ui'], true);
    $lockPath = $directory . DIRECTORY_SEPARATOR . 'admin-account.lock';
    $lock = !is_link($lockPath) ? @fopen($lockPath, 'c+b') : false;
    if ($lock === false) {
        throw new RuntimeException('Não foi possível bloquear a conta administrativa.');
    }
    try {
        if (!flock($lock, LOCK_EX)) {
            throw new RuntimeException('Não foi possível bloquear a conta administrativa.');
        }
        return $operation();
    } finally {
        fclose($lock);
    }
}

function webAuthProtectFromGit(string $root, string $directory): void
{
    $ignorePath = $directory . DIRECTORY_SEPARATOR . '.gitignore';
    if (is_link($ignorePath)) {
        throw new RuntimeException('Não foi possível proteger o registro local do versionamento.');
    }
    $ignore = is_file($ignorePath) ? @file_get_contents($ignorePath) : '';
    if ($ignore === false) {
        throw new RuntimeException('Não foi possível proteger o registro local do versionamento.');
    }
    $ignore = rtrim($ignore);
    $rules = "/.gitignore\n/admin-auth.json";
    if ($ignore !== $rules && !str_ends_with($ignore, "\n" . $rules)) {
        webAuthPublishFile($root, $ignorePath, ($ignore === '' ? '' : $ignore . "\n") . $rules . "\n");
    }
}

function webAuthSave(string $root, array $state): void
{
    try {
        $contents = json_encode($state, JSON_THROW_ON_ERROR);
    } catch (JsonException $error) {
        throw new RuntimeException('Não foi possível gravar a conta administrativa.', 0, $error);
    }
    if (strlen($contents) >= 1048576) {
        throw new RuntimeException('O registro da conta administrativa excedeu o tamanho permitido.');
    }
    webAuthPublishFile($root, webAccountPath($root), $contents . "\n");
}

/** Publica sob lock, com preparação em tmp e substituição no mesmo volume. */
function webAuthPublishFile(string $root, string $path, string $contents): void
{
    $staging = webAuthDirectory($root, ['tmp', 'web-ui', 'admin-auth-staging'], true);
    $temporaryPath = $staging . DIRECTORY_SEPARATOR . bin2hex(random_bytes(16)) . '.tmp';
    $file = @fopen($temporaryPath, 'x+b');
    if ($file === false) {
        throw new RuntimeException('Não foi possível preparar a gravação da conta administrativa.');
    }
    try {
        try {
            if ((PHP_OS_FAMILY !== 'Windows' && !@chmod($temporaryPath, 0600))
                || @fwrite($file, $contents) !== strlen($contents) || !@fflush($file) || !@fsync($file)) {
                throw new RuntimeException('Não foi possível preparar a gravação da conta administrativa.');
            }
        } finally {
            fclose($file);
        }
        $destination = @stat(dirname($path));
        $source = @stat($temporaryPath);
        if ($source === false || $destination === false || $source['dev'] !== $destination['dev']
            || is_link($path) || !@rename($temporaryPath, $path)) {
            throw new RuntimeException('Não foi possível publicar o registro da conta administrativa.');
        }
    } finally {
        if (is_file($temporaryPath)) {
            @unlink($temporaryPath);
        }
    }
}
