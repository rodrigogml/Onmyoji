<?php

declare(strict_types=1);

$root = dirname(__DIR__, 2);

if (PHP_SAPI !== 'cli-server' || isset($_SERVER['HTTP_FORWARDED']) || isset($_SERVER['HTTP_X_FORWARDED_FOR'])) {
    http_response_code(403);
    exit('A prévia exige conexão direta.');
}

header('Content-Type: text/html; charset=UTF-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
if (!in_array($path, ['/', '/index.php'], true)) {
    http_response_code(404);
    exit('Página não encontrada.');
}

// O lançador cria uma senha de uso temporário para a escuta em rede.
$networkPassword = getenv('ONMYOJI_WEBUI_PASSWORD', true);
if ($networkPassword !== false && $networkPassword !== '') {
    if (($_SERVER['PHP_AUTH_USER'] ?? '') !== 'onmyoji'
        || !hash_equals($networkPassword, $_SERVER['PHP_AUTH_PW'] ?? '')) {
        header('WWW-Authenticate: Basic realm="Onmyoji"');
        http_response_code(401);
        exit('Use a senha exibida pelo lançador.');
    }
} elseif (!in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1', '::1'], true)
    || !preg_match('/\A(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?\z/i', $_SERVER['HTTP_HOST'] ?? '')) {
    http_response_code(403);
    exit('Acesso restrito à prévia local.');
}

$method = $_SERVER['REQUEST_METHOD'];
if (!in_array($method, ['GET', 'HEAD', 'POST'], true)) {
    header('Allow: GET, HEAD, POST');
    http_response_code(405);
    exit;
}

if (isset($_GET['asset'])) {
    $logo = $root . '/etc/ID Visual/logo_small.png';
    if ($_GET['asset'] !== 'logo' || $method === 'POST' || !is_file($logo)) {
        http_response_code(404);
        exit;
    }
    header('Content-Type: image/png');
    header('Cache-Control: private, max-age=3600');
    if ($method === 'GET') {
        readfile($logo);
    }
    exit;
}

require __DIR__ . '/../src/instance.php';
require __DIR__ . '/../src/skills.php';
require __DIR__ . '/../src/daemon.php';

$sections = [
    'visao-geral' => ['label' => 'Visão geral', 'group' => 'Instância', 'icon' => 'overview'],
    'codex' => ['label' => 'Codex CLI', 'group' => 'Instância', 'icon' => 'code'],
    'skills' => ['label' => 'Skills', 'group' => 'Instância', 'icon' => 'skills'],
    'daemon' => ['label' => 'Daemon', 'group' => 'Serviços', 'icon' => 'server'],
    'telegram' => ['label' => 'Gateway Telegram', 'group' => 'Serviços', 'icon' => 'telegram'],
    'publicacao' => ['label' => 'Publicação externa', 'group' => 'Serviços', 'icon' => 'globe'],
    'agendamentos' => ['label' => 'Eventos e agendamentos', 'group' => 'Serviços', 'icon' => 'schedule'],
    'mcp' => ['label' => 'Integrações MCP', 'group' => 'Integrações', 'icon' => 'plug'],
    'keepass' => ['label' => 'Cofres KeePass', 'group' => 'Integrações', 'icon' => 'vault'],
    'python' => ['label' => 'Python e bibliotecas', 'group' => 'Manutenção', 'icon' => 'terminal'],
    'git' => ['label' => 'Git e atualizações', 'group' => 'Manutenção', 'icon' => 'git'],
    'conversas' => ['label' => 'Conversas', 'group' => '', 'icon' => 'chat'],
];
$section = $_GET['section'] ?? 'visao-geral';
if (!is_string($section) || !isset($sections[$section])) {
    http_response_code(404);
    exit('Seção não encontrada.');
}

$sessionDirectory = $root . '/tmp/web-ui/sessions';
if (!is_dir($sessionDirectory) && !@mkdir($sessionDirectory, 0700, true) && !is_dir($sessionDirectory)) {
    http_response_code(500);
    exit('Não foi possível iniciar a sessão da interface.');
}

if (!@session_start([
    'save_path' => $sessionDirectory,
    'use_strict_mode' => 1,
    'use_only_cookies' => 1,
    'use_trans_sid' => 0,
    'cookie_httponly' => 1,
    'cookie_samesite' => 'Strict',
    'name' => 'ONMYOJI_WEB',
])) {
    http_response_code(500);
    exit('Não foi possível iniciar a sessão da interface.');
}

$csrf = $_SESSION['csrf'] ??= bin2hex(random_bytes(32));
if ($method === 'POST') {
    $submittedCsrf = $_POST['csrf'] ?? null;
    $action = $_POST['action'] ?? null;
    $revision = $_POST['revision'] ?? null;
    $enabledValue = $_POST['enabled'] ?? '0';
    if (!is_string($submittedCsrf) || !hash_equals($csrf, $submittedCsrf)) {
        http_response_code(403);
        exit('Sessão inválida. Recarregue a página.');
    }
    if ($section !== 'skills' || !is_string($action) || !str_starts_with($action, 'skill:')
        || !is_string($revision) || !in_array($enabledValue, ['0', '1'], true)) {
        http_response_code(400);
        exit('Operação inválida.');
    }
    try {
        updateSkill($root, substr($action, 6), $enabledValue === '1', $revision);
        $_SESSION['message'] = ['kind' => 'success', 'text' => 'Estado de publicação da skill salvo para o próximo lançamento.'];
    } catch (RuntimeException $error) {
        $_SESSION['message'] = ['kind' => 'error', 'text' => $error->getMessage()];
    }
    header('Location: ?section=skills', true, 303);
    exit;
}

$message = $_SESSION['message'] ?? null;
unset($_SESSION['message']);
session_write_close();

$instance = readInstance($root);
$workspaceTitle = $instance['name'];
$version = $instance['version'];
$installation = match (true) {
    isset($instance['error']) => 'Verificar configuração',
    $instance['installed'] => 'Instância instalada',
    default => 'Instalação pendente',
};
$details = [];
$forms = [];
$summary = [];
$revision = '';
$enabled = in_array($section, ['visao-geral', 'codex', 'skills', 'daemon'], true);

switch ($section) {
    case 'visao-geral':
        $daemon = readDaemon($root);
        $skillState = readSkills($root);
        $summary = [
            ['label' => 'Instância', 'value' => $installation, 'icon' => 'instance'],
            ['label' => 'Daemon', 'value' => $daemon['status'], 'icon' => 'activity'],
            ['label' => 'Skills registradas', 'value' => isset($skillState['error']) ? 'Indisponível' : (string) count($skillState['skills']), 'icon' => 'skills'],
        ];
        $details = [
            ['label' => 'Identidade', 'value' => $workspaceTitle],
            ['label' => 'Workspace', 'value' => $instance['workspace'] ?: 'Não configurado'],
            ['label' => 'Modelo Codex', 'value' => $instance['model'] ?: 'Não configurado'],
            ['label' => 'Runtime Python', 'value' => $instance['pythonMode'] ?: 'Não configurado'],
        ];
        if (isset($instance['error'])) {
            $message = ['kind' => 'error', 'text' => $instance['error']];
        }
        break;
    case 'codex':
        $details = [
            ['label' => 'Executável', 'value' => $instance['executable'] ?: 'Não configurado'],
            ['label' => 'Workspace', 'value' => $instance['workspace'] ?: 'Não configurado'],
            ['label' => 'Modelo', 'value' => $instance['model'] ?: 'Não configurado'],
            ['label' => 'Esforço de raciocínio', 'value' => $instance['reasoning'] ?: 'Não configurado'],
            ['label' => 'Sandbox', 'value' => $instance['sandbox'] ?: 'Não configurado'],
            ['label' => 'Política de aprovação', 'value' => $instance['approval'] ?: 'Não configurada'],
        ];
        foreach ($instance['writableDirectories'] as $directory) {
            $details[] = ['label' => 'Diretório adicional de escrita', 'value' => $directory];
        }
        if (isset($instance['error'])) {
            $message = ['kind' => 'error', 'text' => $instance['error']];
        }
        break;
    case 'skills':
        $skillState = readSkills($root);
        $revision = $skillState['revision'];
        foreach ($skillState['skills'] as $skill) {
            $forms[] = [
                'id' => 'skill:' . $skill['id'],
                'title' => $skill['id'],
                'fields' => [
                    ['name' => 'enabled', 'label' => 'Publicar no workspace', 'type' => 'checkbox', 'value' => $skill['enabled']],
                ],
            ];
        }
        if (isset($skillState['error'])) {
            $message ??= ['kind' => 'error', 'text' => $skillState['error']];
        } elseif ($forms === []) {
            $details = [['label' => 'Catálogo', 'value' => 'Nenhuma skill registrada']];
        }
        break;
    case 'daemon':
        $daemon = readDaemon($root);
        $summary = [['label' => 'Supervisor', 'value' => $daemon['status'], 'icon' => 'activity']];
        $details = $daemon['services'];
        break;
    default:
        $planned = [
            'telegram' => ['Bot e credenciais', 'Pareamento e permissões', 'Mídia e preferências do agente'],
            'publicacao' => ['Mini Apps e OAuth', 'Gateway HTTPS', 'Cloudflare Tunnel'],
            'agendamentos' => ['Ingresso de eventos', 'Notificações do agente', 'Serviço do agendador'],
            'mcp' => ['Integrações e perfis', 'Credenciais referenciadas', 'Diagnóstico e reconciliação'],
            'keepass' => ['Cofres KDBX', 'Perfis e associação', 'Teste de acesso'],
            'python' => ['Runtime', 'Bibliotecas e componentes', 'Diagnóstico'],
            'git' => ['Remotos e credenciais', 'Sincronização', 'Atualização do Onmyōji'],
            'conversas' => ['Threads', 'Mensagens e anexos'],
        ];
        foreach ($planned[$section] as $operation) {
            $details[] = ['label' => $operation, 'value' => 'Planejado'];
        }
}

require __DIR__ . '/../src/view.php';
