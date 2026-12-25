<?php

declare(strict_types=1);

function webUiUsesHttps(): bool
{
    foreach (array_keys($_SERVER) as $key) {
        if ($key === 'HTTP_FORWARDED' || str_starts_with($key, 'HTTP_X_FORWARDED_')) {
            http_response_code(403);
            exit('Origem da conexão inválida.');
        }
    }
    $address = $_SERVER['REMOTE_ADDR'] ?? '';
    $proxyToken = getenv('ONMYOJI_WEBUI_PROXY_TOKEN', true);
    if (PHP_SAPI === 'cli-server') {
        if ($proxyToken !== false && $proxyToken !== '') {
            if ($address === '127.0.0.1' && hash_equals($proxyToken, $_SERVER['HTTP_X_ONMYOJI_PROXY_TOKEN'] ?? '')) {
                return getenv('ONMYOJI_WEBUI_PROXY_SCHEME', true) !== 'http';
            }
        } elseif (in_array($address, ['127.0.0.1', '::1'], true)
            && !isset($_SERVER['HTTP_X_ONMYOJI_PROXY_TOKEN'])
            && preg_match('/\A(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?\z/i', $_SERVER['HTTP_HOST'] ?? '') === 1) {
            return false;
        }
    }
    http_response_code(403);
    exit('Abra o painel pelo endereço informado pelo lançador.');
}

function requireWebAdministrator(string $root, bool $secure, string $method, bool $json = false, ?string $miniAppPath = null): void
{
    $loginDestination = $miniAppPath ?? '/';
    $loginAction = $loginDestination . '?auth=entrar';
    $shareToken = $_GET['share'] ?? null;
    if (!$json && $miniAppPath === null && is_string($shareToken)
        && preg_match('/\A(?:[a-f0-9-]{36}|empty|limit|unavailable)\z/D', $shareToken) === 1) {
        $loginAction .= '&share=' . $shareToken;
        $loginDestination .= '?share=' . $shareToken;
    } elseif (!$json && $miniAppPath === null && ($_GET['section'] ?? null) === 'conversas'
        && is_string($_GET['conversation'] ?? null) && preg_match('/\A[A-Za-z0-9_-]{16,64}\z/D', $_GET['conversation']) === 1) {
        // O destino é sempre local. O Gateway verifica o proprietário após a autenticação.
        $target = 'section=conversas&conversation=' . $_GET['conversation'];
        $loginAction .= '&' . $target;
        $loginDestination .= '?' . $target;
    } elseif (!$json && $miniAppPath === null && ($_GET['section'] ?? null) === 'notificacoes') {
        $loginAction .= '&section=notificacoes';
        $loginDestination .= '?section=notificacoes';
    }
    $action = $json ? null : ($_GET['auth'] ?? null);
    if ($action !== null && !in_array($action, ['entrar', 'sair'], true)) {
        http_response_code(404);
        exit('Página não encontrada.');
    }
    $configured = false;
    $unavailable = false;
    $loginError = '';
    try {
        $configured = readWebAccount($root) !== null;
        if ($configured) {
            startWebSession($root, $secure);
            $administrator = currentWebUser($root, $secure);
            if ($method === 'POST' && $action !== null) {
                $submittedCsrf = $_POST['csrf'] ?? null;
                if (!is_string($submittedCsrf) || !hash_equals($_SESSION['csrf'], $submittedCsrf)) {
                    http_response_code(403);
                    $csrf = $_SESSION['csrf'];
                    $loginError = 'Sessão inválida. Recarregue a página.';
                    require __DIR__ . '/admin-login.php';
                    exit;
                }
                if ($action === 'sair') {
                    if ($administrator !== null && isset($_POST['notice_device'])) {
                        require_once __DIR__ . '/instance.php';
                        disconnectWebNotifications($root, $_SESSION['webAuth']['account'] ?? null, $_POST['notice_device']);
                    }
                    logoutWebAccount($root, $secure);
                    header('Location: /?auth=entrar', true, 303);
                    exit;
                }
                $username = $_POST['username'] ?? '';
                $password = $_POST['password'] ?? '';
                $client = $secure ? ($_SERVER['HTTP_X_ONMYOJI_CLIENT'] ?? '') : ($_SERVER['REMOTE_ADDR'] ?? '');
                $client = filter_var($client, FILTER_VALIDATE_IP) ?: '';
                $result = $administrator !== null ? 'authenticated' : loginWebAccount(
                    $root, $secure, is_string($username) ? $username : '', is_string($password) ? $password : '',
                    ($_POST['remember'] ?? '') === '1', $client
                );
                if ($result === 'authenticated') {
                    header('Location: ' . $loginDestination, true, 303);
                    exit;
                }
                $loginError = $result === 'limited'
                    ? 'Muitas tentativas de acesso. Aguarde alguns minutos e tente novamente.'
                    : 'Usuário ou senha inválidos.';
            }
            if ($administrator !== null) {
                if ($action !== null) {
                    header('Location: ' . $loginDestination, true, 303);
                    exit;
                }
                return;
            }
        }
    } catch (RuntimeException) {
        $unavailable = true;
    }

    http_response_code(!$configured || $unavailable ? 503 : (($result ?? null) === 'limited' ? 429 : 401));
    if ($json || ($_SERVER['HTTP_ACCEPT'] ?? '') === 'application/json') {
        header('Content-Type: application/json; charset=UTF-8');
        $message = $unavailable ? 'A autenticação administrativa está indisponível.' : ($configured
            ? 'Entre no painel novamente.' : 'Crie a conta no assistente web local.');
        echo json_encode(['ok' => false, 'message' => ['kind' => 'error', 'text' => $message]], JSON_UNESCAPED_UNICODE);
    } elseif ($method !== 'HEAD') {
        $csrf = $_SESSION['csrf'] ?? '';
        require __DIR__ . '/admin-login.php';
    }
    exit;
}
