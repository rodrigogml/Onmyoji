<?php

declare(strict_types=1);

$root = dirname(__DIR__, 2);
$password = getenv('ONMYOJI_SETUP_PASSWORD', true);
$port = (string) ($_SERVER['SERVER_PORT'] ?? '');
$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];

header('Content-Type: text/html; charset=UTF-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

if ($password === false || $password === '' || $path !== '/setup.php') {
    http_response_code(404);
    exit('Assistente indisponível.');
}
if (PHP_SAPI !== 'cli-server' || ($_SERVER['REMOTE_ADDR'] ?? '') !== '127.0.0.1'
    || ($_SERVER['HTTP_HOST'] ?? '') !== '127.0.0.1:' . $port
    || isset($_SERVER['HTTP_FORWARDED']) || isset($_SERVER['HTTP_X_FORWARDED_FOR'])) {
    http_response_code(403);
    exit('O assistente exige conexão local direta.');
}
if (($_SERVER['PHP_AUTH_USER'] ?? '') !== 'onmyoji' || !hash_equals($password, $_SERVER['PHP_AUTH_PW'] ?? '')) {
    header('WWW-Authenticate: Basic realm="Onmyoji Setup"');
    http_response_code(401);
    exit('Use a senha exibida pelo bootstrap.');
}
$method = $_SERVER['REQUEST_METHOD'] ?? '';
if (!in_array($method, ['GET', 'HEAD', 'POST'], true)) {
    header('Allow: GET, HEAD, POST');
    http_response_code(405);
    exit;
}
if ($method !== 'POST' && ($_GET['health'] ?? '') === '1') {
    $healthToken = getenv('ONMYOJI_SETUP_HEALTH_TOKEN', true);
    if ($healthToken === false || $healthToken === '') {
        http_response_code(503);
        exit;
    }
    header('Content-Type: text/plain; charset=UTF-8');
    if ($method === 'GET') {
        echo $healthToken;
    }
    exit;
}
if ($method !== 'POST' && ($_GET['logo'] ?? '') === '1') {
    $logo = $root . '/etc/ID Visual/logo_small.png';
    if (!is_file($logo)) {
        http_response_code(404);
        exit;
    }
    header('Content-Type: image/png');
    if ($method === 'GET') {
        readfile($logo);
    }
    exit;
}
if ($method === 'HEAD') {
    exit;
}

require __DIR__ . '/../src/setup.php';
require_once __DIR__ . '/../src/auth.php';

try {
    $directory = initialSetupDirectory($root);
} catch (RuntimeException $error) {
    http_response_code(503);
    exit($error->getMessage());
}
if (!@session_start([
    'save_path' => $directory,
    'use_strict_mode' => 1,
    'use_only_cookies' => 1,
    'use_trans_sid' => 0,
    'cookie_httponly' => 1,
    'cookie_samesite' => 'Strict',
    'cookie_path' => '/setup.php',
    'name' => 'ONMYOJISETUP' . substr(hash('sha256', $password), 0, 16),
])) {
    http_response_code(503);
    exit('Não foi possível iniciar a sessão do assistente.');
}

$csrf = $_SESSION['csrf'] ??= bin2hex(random_bytes(32));
$turn = $_SESSION['turn'] ??= bin2hex(random_bytes(16));
$wizard = &$_SESSION['wizard'];
$wizard ??= ['step' => 'environment', 'choices' => []];
$stopRequested = null;
$job = null;
$accountUnavailable = false;
try {
    $accountRequired = readWebAccount($root) === null;
} catch (RuntimeException) {
    $accountRequired = true;
    $accountUnavailable = true;
}

if ($method === 'GET' && ($_GET['job'] ?? '') === '1') {
    header('Content-Type: application/json; charset=UTF-8');
    if ($accountRequired) {
        http_response_code(403);
        session_write_close();
        exit('{"ok":false}');
    }
    try {
        $job = initialSetupJob($root, $directory, 'job_status');
        initialSetupSyncJob($wizard, $job);
        echo json_encode(['ok' => true, 'job' => $job], JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    } catch (InitialSetupError) {
        http_response_code(503);
        echo '{"ok":false}';
    }
    session_write_close();
    exit;
}

$submittedCsrf = $_POST['csrf'] ?? null;
if ($method === 'POST' && (!is_string($submittedCsrf) || !hash_equals($csrf, $submittedCsrf))) {
    http_response_code(403);
    $requestError = 'Sessão inválida. Recarregue a página.';
} elseif ($method === 'POST') {
    if (!is_string($_POST['turn'] ?? null) || !hash_equals($turn, $_POST['turn'])) {
        $wizard['message'] = 'Esta página já mudou. Revise a etapa atual antes de tentar novamente.';
        initialSetupRedirect();
    }
    $turn = $_SESSION['turn'] = bin2hex(random_bytes(16));
    $inspect = $wizard['inspect'] ?? [];
    $step = $wizard['step'];
    $choices = &$wizard['choices'];
    $activeJob = initialSetupJobActive($wizard['job_status'] ?? '');
    try {
        $action = initialSetupPosted('action');
        if ($action === 'create_account') {
            if (!$accountRequired || $accountUnavailable) {
                throw new InitialSetupError('account_unavailable', 'A criação da conta administrativa já não está disponível.');
            }
            $username = initialSetupPosted('username');
            $secret = initialSetupPosted('password');
            if (!hash_equals($secret, initialSetupPosted('password_confirmation'))) {
                throw new InitialSetupError('password_mismatch', 'A confirmação deve ser igual à senha.');
            }
            try {
                createWebAccount($root, $username, $secret);
            } catch (RuntimeException $error) {
                throw new InitialSetupError('account_creation_failed', $error->getMessage());
            }
            initialSetupRedirect();
        } elseif ($accountRequired && !in_array($action, ['cancel', 'console'], true)) {
            throw new InitialSetupError('account_required', 'Crie a conta administrativa para continuar a instalação pelo navegador.');
        } elseif ($action === 'job_check') {
            initialSetupRedirect();
        } elseif ($action === 'job_cancel' && $activeJob) {
            $job = initialSetupJob($root, $directory, 'job_cancel');
            initialSetupSyncJob($wizard, $job);
        } elseif ($activeJob) {
            throw new InitialSetupError('setup_busy', 'Aguarde ou cancele a operação em andamento antes de continuar.');
        } elseif ($action === 'cancel' || $action === 'console' || $action === 'finish') {
            $installed = !$accountRequired && ($inspect['status'] ?? '') === 'installed';
            if (($action === 'finish') !== $installed || isset($wizard['outcome'])) {
                throw new InitialSetupError('invalid_choice', 'A ação já não está disponível.');
            }
            $stopRequested = match ($action) {
                'finish' => 'installed',
                'console' => 'console',
                default => 'cancelled',
            };
            $wizard['outcome'] = $stopRequested;
        } elseif ($action === 'refresh') {
            if ($step === 'environment' && ($inspect['status'] ?? '') === 'pending') {
                $pythonMode = $_POST['python_mode'] ?? null;
                if ($pythonMode === 'global' || ($pythonMode === 'isolated' && ($inspect['python']['isolated_available'] ?? false))) {
                    $choices['python_mode'] = $pythonMode;
                }
                $codex = initialSetupRecord($inspect['codex'] ?? [], initialSetupPosted('codex_id'));
                if ($codex !== null && ($choices['codex_id'] ?? '') !== $codex['id']) {
                    $choices['codex_id'] = $codex['id'];
                    unset($choices['model'], $choices['effort']);
                }
            }
            unset($wizard['inspect'], $wizard['catalog']);
            $wizard['step'] = 'environment';
        } elseif ($action === 'back') {
            $wizard['step'] = match ($step) {
                'review' => 'settings',
                'settings' => 'model',
                default => 'environment',
            };
        } elseif (in_array($action, ['catalog', 'install_start', 'login_start'], true)
            && $step === 'environment' && ($inspect['status'] ?? '') === 'pending') {
            if ($action === 'install_start' && !($inspect['codex_install_supported'] ?? true)) {
                throw new InitialSetupError('codex_install_unavailable', 'A instalação web do Codex CLI está indisponível nesta plataforma. Continue pelo console.');
            }
            $pythonOptions = ($inspect['python']['isolated_available'] ?? false) ? ['isolated', 'global'] : ['global'];
            $choices['python_mode'] = initialSetupOption($_POST['python_mode'] ?? null, $pythonOptions);
            $input = ['revision' => $inspect['revision']];
            if ($action !== 'install_start') {
                $codex = initialSetupRecord($inspect['codex'] ?? [], initialSetupPosted('codex_id'));
                if ($codex === null) {
                    throw new InitialSetupError('invalid_choice', 'Selecione um executável Codex CLI da lista.');
                }
                if (($choices['codex_id'] ?? '') !== $codex['id']) {
                    unset($choices['model'], $choices['effort']);
                }
                $choices['codex_id'] = $codex['id'];
                $input['codex_id'] = $codex['id'];
            }
            if ($action === 'catalog') {
                $wizard['catalog'] = initialSetupCall($root, $directory, 'catalog', $input);
                $wizard['step'] = 'model';
            } else {
                $job = initialSetupJob($root, $directory, $action, $input);
                unset($wizard['job_status'], $wizard['announced_job']);
                initialSetupSyncJob($wizard, $job);
            }
        } elseif ($action === 'model' && $step === 'model') {
            $model = initialSetupRecord($wizard['catalog']['models'] ?? [], initialSetupPosted('model'));
            if ($model === null) {
                throw new InitialSetupError('invalid_choice', 'Selecione um modelo do catálogo.');
            }
            if (($choices['model'] ?? '') !== $model['id']) {
                unset($choices['effort']);
            }
            $choices['model'] = $model['id'];
            $wizard['step'] = 'settings';
        } elseif ($action === 'review' && $step === 'settings') {
            $model = initialSetupRecord($wizard['catalog']['models'] ?? [], $choices['model'] ?? '');
            $options = [
                'effort' => $model['efforts'] ?? [],
                'sandbox' => $inspect['sandbox']['options'] ?? [],
                'approval' => $inspect['approval']['options'] ?? [],
            ];
            foreach ($options as $field => $values) {
                $choices[$field] = initialSetupOption($_POST[$field] ?? null, $values);
            }
            $wizard['step'] = 'review';
        } elseif ($action === 'complete' && $step === 'review' && ($inspect['status'] ?? '') === 'pending') {
            initialSetupCall($root, $directory, 'complete', ['revision' => $inspect['revision']] + $choices);
            $wizard['inspect']['status'] = 'installed';
        } else {
            throw new InitialSetupError('invalid_choice', 'A ação já não está disponível.');
        }
    } catch (InitialSetupError $error) {
        $wizard['message'] = $error->errorCode === 'codex_login_required'
            ? 'O Codex ainda precisa de autenticação. Selecione Entrar no Codex para continuar.'
            : $error->getMessage();
        if (in_array($error->errorCode, ['setup_changed', 'already_installed', 'terminal_required', 'setup_timeout', 'setup_unavailable'], true)) {
            unset($wizard['inspect'], $wizard['catalog']);
            $wizard['step'] = 'environment';
        } elseif (in_array($error->errorCode, ['codex_login_required', 'codex_unavailable', 'codex_catalog_unavailable'], true)) {
            $wizard['step'] = 'environment';
        } elseif ($error->errorCode === 'invalid_model') {
            $wizard['step'] = 'model';
        }
    }
    if ($stopRequested === null) {
        initialSetupRedirect();
    }
}

if (!$accountRequired && $wizard['step'] === 'environment' && !isset($wizard['outcome'])
    && ($wizard['inspect']['status'] ?? 'pending') === 'pending') {
    try {
        $job = initialSetupJob($root, $directory, 'job_status');
        initialSetupSyncJob($wizard, $job);
    } catch (InitialSetupError $error) {
        $wizard['message'] ??= $error->getMessage();
    }
}
if (!$accountRequired && !isset($wizard['inspect']) && !isset($wizard['outcome'])) {
    try {
        $wizard['inspect'] = initialSetupCall($root, $directory, 'inspect');
    } catch (InitialSetupError $error) {
        $wizard['message'] ??= $error->getMessage();
    }
}
if ($stopRequested !== null && @file_put_contents($directory . '/stop', $stopRequested, LOCK_EX) === false) {
    unset($wizard['outcome']);
    $wizard['message'] = 'O servidor local ainda está aberto. Tente novamente ou encerre pelo terminal com Ctrl+C.';
}
$message = $requestError ?? $wizard['message'] ?? '';
unset($wizard['message']);
$inspect = $wizard['inspect'] ?? [];
$choices = $wizard['choices'];
$catalog = $wizard['catalog'] ?? [];
$step = $wizard['step'];
$status = $inspect['status'] ?? '';
$outcome = $wizard['outcome'] ?? '';
$announceJob = $job !== null && ($wizard['announced_job'] ?? null) !== $job;
if ($announceJob && !initialSetupJobActive($job['status'])) {
    $wizard['announced_job'] = $job;
}
session_write_close();

require __DIR__ . '/../src/setup-view.php';
