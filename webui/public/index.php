<?php

declare(strict_types=1);

$root = dirname(__DIR__, 2);

if (PHP_SAPI !== 'cli-server' || isset($_SERVER['HTTP_FORWARDED']) || isset($_SERVER['HTTP_X_FORWARDED_FOR'])) {
    http_response_code(403);
    exit('A prévia exige conexão direta.');
}

header('Content-Type: text/html; charset=UTF-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
if (!in_array($path, ['/', '/index.php'], true)) {
    http_response_code(404);
    exit('Página não encontrada.');
}

$localUpdate = in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1', '::1'], true)
    && preg_match('/\A(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?\z/i', $_SERVER['HTTP_HOST'] ?? '') === 1;
// O lançador cria uma senha de uso temporário para a escuta em rede.
$networkPassword = getenv('ONMYOJI_WEBUI_PASSWORD', true);
if ($networkPassword !== false && $networkPassword !== '') {
    if (($_SERVER['PHP_AUTH_USER'] ?? '') !== 'onmyoji'
        || !hash_equals($networkPassword, $_SERVER['PHP_AUTH_PW'] ?? '')) {
        header('WWW-Authenticate: Basic realm="Onmyoji"');
        http_response_code(401);
        exit('Use a senha exibida pelo lançador.');
    }
} elseif (!$localUpdate) {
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
require __DIR__ . '/../src/update.php';
require __DIR__ . '/../src/cloudflare.php';
require __DIR__ . '/../src/portal.php';

$sections = [
    'visao-geral' => ['label' => 'Visão geral', 'group' => 'Instância', 'icon' => 'overview'],
    'codex' => ['label' => 'Codex CLI', 'group' => 'Instância', 'icon' => 'code'],
    'skills' => ['label' => 'Skills', 'group' => 'Instância', 'icon' => 'skills'],
    'keepass' => ['label' => 'Cofres KeePass', 'group' => 'Integrações', 'icon' => 'vault'],
    'cloudflare' => ['label' => 'Cloudflare', 'group' => 'Integrações', 'icon' => 'globe'],
    'mcp' => ['label' => 'Integrações MCP', 'group' => 'Integrações', 'icon' => 'plug'],
    'daemon' => ['label' => 'Daemon', 'group' => 'Serviços', 'icon' => 'server'],
    'telegram' => ['label' => 'Gateway Telegram', 'group' => 'Serviços', 'icon' => 'telegram'],
    'mini-apps' => ['label' => 'Mini Apps', 'group' => 'Serviços', 'icon' => 'globe'],
    'agendamentos' => ['label' => 'Eventos e agendamentos', 'group' => 'Serviços', 'icon' => 'schedule'],
    'python' => ['label' => 'Python e bibliotecas', 'group' => 'Manutenção', 'icon' => 'terminal'],
    'git' => ['label' => 'Atualização do sistema', 'group' => 'Manutenção', 'icon' => 'git'],
    'conversas' => ['label' => 'Conversas', 'group' => '', 'icon' => 'chat'],
];
$section = $_GET['section'] ?? 'visao-geral';
if ($section === 'publicacao' && $method !== 'POST') {
    header('Location: ?section=mini-apps', true, 302);
    exit;
}
if (!is_string($section) || !isset($sections[$section])) {
    http_response_code(404);
    exit('Seção não encontrada.');
}
$isPublicationSettings = in_array($section, ['cloudflare', 'mini-apps'], true);
$isPortalRequest = $isPublicationSettings && (($_SERVER['HTTP_ACCEPT'] ?? '') === 'application/json');
$cloudflareTab = $_GET['tab'] ?? 'executavel';
if (!in_array($cloudflareTab, ['executavel', 'contas', 'tuneis'], true)) {
    $cloudflareTab = 'executavel';
}
$returnToSection = '?section=' . $section . ($section === 'cloudflare' ? '&tab=' . $cloudflareTab : '');
$portalResponse = null;
$publicationSession = 'publication_results_' . $section;
$backgroundUpdate = $method === 'GET' && $section === 'git' && ($_GET['check-update'] ?? null) === '1';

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
    $operation = '';
    $revisionConflict = false;
    $submittedCsrf = $_POST['csrf'] ?? null;
    $action = $_POST['action'] ?? null;
    $revision = $_POST['revision'] ?? null;
    if (!is_string($submittedCsrf) || !hash_equals($csrf, $submittedCsrf)) {
        if ($isPortalRequest) {
            portalJson(['ok' => false, 'message' => ['kind' => 'error', 'text' => 'Sessão inválida. Abra a página novamente.']], 403);
        }
        http_response_code(403);
        exit('Sessão inválida. Recarregue a página.');
    }
    if (!is_string($action) || !is_string($revision)) {
        if ($isPortalRequest) {
            portalJson(['ok' => false, 'message' => ['kind' => 'error', 'text' => 'Operação inválida.']], 400);
        }
        http_response_code(400);
        exit('Operação inválida.');
    }
    try {
        if ($section === 'git' && $action === 'update:refresh') {
            refreshUpdate($root);
            $success = 'Consulta ao upstream concluída.';
        } elseif ($section === 'git' && in_array($action, ['update:apply', 'update:resume'], true)) {
            ignore_user_abort(true);
            set_time_limit($localUpdate && PHP_OS_FAMILY === 'Windows' ? 600 : 90);
            $success = $action === 'update:apply'
                ? applyUpdate($root, $revision, $localUpdate)
                : resumeUpdate($root, $revision, $localUpdate);
        } elseif ($isPublicationSettings && str_starts_with($action, $section . ':')) {
            $operation = substr($action, strlen($section) + 1);
            $outcome = submitCloudflare($root, $section, $operation, $_POST, $_SESSION[$publicationSession]);
            $success = $outcome['text'];
        } elseif ($section === 'skills' && str_starts_with($action, 'skill:')
            && in_array($_POST['enabled'] ?? '0', ['0', '1'], true)) {
            updateSkill($root, substr($action, 6), ($_POST['enabled'] ?? '0') === '1', $revision);
            $success = 'Estado de publicação da skill salvo para o próximo lançamento.';
        } elseif ($isPortalRequest) {
            throw new RuntimeException('Operação inválida.');
        } else {
            http_response_code(400);
            exit('Operação inválida.');
        }
        $submittedMessage = ['kind' => $outcome['kind'] ?? 'success', 'text' => $success];
    } catch (UpdateCancelled $error) {
        $submittedMessage = ['kind' => 'cancelled', 'text' => $error->getMessage()];
    } catch (RuntimeException $error) {
        $submittedMessage = ['kind' => 'error', 'text' => $error->getMessage(), 'retry' => $action === 'update:refresh'];
        $revisionConflict = $isPortalRequest && $error instanceof CloudflareWebException
            && in_array($error->reason, ['stale_config', 'stale_revision', 'stale_catalog', 'stale_preview'], true);
    }
    if ($isPortalRequest) {
        $portalResponse = [
            'ok' => isset($outcome),
            'message' => $submittedMessage,
            'fragments' => isset($outcome) || $revisionConflict ? portalPublicationFragments($section, $outcome['action'] ?? $operation) : [],
            'conflict' => $revisionConflict,
        ];
    } else {
        $_SESSION['message'] = $submittedMessage;
    }
    if ($section === 'git') {
        $checked = readUpdate($root);
        if ($_SESSION['message']['retry'] ?? false) {
            $checked = updateUnknown($checked, $_SESSION['message']['text']);
        }
        $_SESSION['update_result'] = $checked;
    }
    if ($portalResponse === null) {
        header('Location: ' . $returnToSection, true, 303);
        exit;
    }
}

$message = $backgroundUpdate ? null : ($_SESSION['message'] ?? null);
$updateResult = $backgroundUpdate ? null : ($_SESSION['update_result'] ?? null);
if (!$backgroundUpdate) {
    unset($_SESSION['message'], $_SESSION['update_result']);
}
$cloudflareResults = $isPublicationSettings ? ($_SESSION[$publicationSession] ?? []) : [];
session_write_close();

$instance = readInstance($root);
$workspaceTitle = $instance['name'];
$brandName = $instance['installed'] ? $workspaceTitle : 'Onmyōji';
$version = $instance['version'];
$updateChecked = $backgroundUpdate || $updateResult !== null;
$update = $backgroundUpdate ? checkUpdate($root) : ($updateResult ?? [
    'status' => 'unknown',
    'version' => $version,
    'available' => '',
    'missing' => 0,
    'revision' => '',
]);
$headerUpdate = isset($update['recovery'])
    ? ['label' => 'Atualização pendente de retomada', 'kind' => 'pending']
    : match ($update['status']) {
        'current' => ['label' => 'Instância atualizada', 'kind' => 'current'],
        'available' => ['label' => 'Atualização disponível', 'kind' => 'available'],
        'unknown' => isset($update['error'])
            ? ['label' => 'Consulta indisponível', 'kind' => 'error']
            : ['label' => 'Verificar atualização', 'kind' => 'pending'],
        default => ['label' => 'Consulta indisponível', 'kind' => 'error'],
    };
$installation = match (true) {
    isset($instance['error']) => 'Verificar configuração',
    $instance['installed'] => 'Instância instalada',
    default => 'Instalação pendente',
};
$details = [];
$forms = [];
$summary = [];
$updateNotice = null;
$revision = '';
$enabled = $isPublicationSettings || in_array($section, ['visao-geral', 'codex', 'skills', 'daemon', 'git'], true);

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
    case 'cloudflare':
    case 'mini-apps':
        $cloudflareState = [];
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $cloudflareState = cloudflareCall($root, $instance, $section === 'cloudflare' ? 'status' : 'miniapps_status');
            }
        } catch (RuntimeException $error) {
            $cloudflareState['error'] = $error->getMessage();
        }
        break;
    case 'git':
        $revision = $update['revision'];
        $recovery = $update['recovery'] ?? null;
        $windowsUpdateDescription = PHP_OS_FAMILY === 'Windows'
            ? 'Se for preciso parar ou iniciar o daemon, o Windows poderá solicitar a confirmação do UAC na máquina que hospeda a interface. A elevação é usada pelo sc.exe. O Git e a migração usam a conta da Web UI.'
            : null;
        $summary = [
            ['label' => 'Versão instalada', 'value' => ($update['version'] ?: $version) ?: 'Indisponível', 'icon' => 'instance'],
            ['label' => 'Versão do upstream', 'value' => $update['available'] ?: ($updateChecked ? 'Indisponível' : 'Aguardando consulta'), 'icon' => 'git'],
        ];
        $details = [['label' => 'Branch de atualização', 'value' => 'upstream/main']];
        if ($update['status'] === 'available') {
            $details[] = ['label' => 'Commits pendentes', 'value' => (string) $update['missing']];
            if (!isset($update['blocked']) && $recovery === null) {
                $forms[] = [
                    'id' => 'update:apply',
                    'title' => 'Atualização disponível',
                    'submit' => 'Atualizar Shikigami',
                    'description' => $windowsUpdateDescription === null || $localUpdate
                        ? $windowsUpdateDescription
                        : 'Se a atualização exigir parar ou iniciar o daemon, abra esta página em localhost na máquina que hospeda a interface.',
                ];
            }
        }
        if ($recovery !== null) {
            $recoveryMessage = $recovery['message'];
            if ($recovery['phase'] !== 'manual') {
                if ($localUpdate) {
                    $forms[] = [
                        'id' => 'update:resume',
                        'title' => 'Retomada da atualização',
                        'submit' => 'Retomar atualização',
                        'revision' => $recovery['revision'],
                        'description' => $windowsUpdateDescription,
                    ];
                } else {
                    $recoveryMessage .= ' Abra esta página em localhost na máquina que hospeda a interface para retomar.';
                }
            }
            if (($message['text'] ?? null) !== $recoveryMessage) {
                $updateNotice = ['kind' => $recovery['phase'] === 'manual' ? 'error' : 'pending', 'text' => $recoveryMessage];
            }
        }
        $forms[] = ['id' => 'update:refresh', 'title' => 'Verificar atualizações', 'submit' => 'Consultar upstream'];
        if ($recovery === null && isset($update['error']) && !($message['retry'] ?? false)) {
            $updateNotice = ['kind' => 'error', 'text' => $update['error'], 'retry' => true];
        } elseif ($recovery === null && isset($update['blocked'])) {
            $updateNotice = ['kind' => 'error', 'text' => $update['blocked']];
        }
        break;
    default:
        $planned = [
            'telegram' => ['Bot e credenciais', 'Pareamento e permissões', 'Mídia e preferências do agente'],
            'agendamentos' => ['Ingresso de eventos', 'Notificações do agente', 'Serviço do agendador'],
            'mcp' => ['Integrações e perfis', 'Credenciais referenciadas', 'Diagnóstico e reconciliação'],
            'keepass' => ['Cofres KDBX', 'Perfis e associação', 'Teste de acesso'],
            'python' => ['Runtime', 'Bibliotecas e componentes', 'Diagnóstico'],
            'conversas' => ['Threads', 'Mensagens e anexos'],
        ];
        foreach ($planned[$section] as $operation) {
            $details[] = ['label' => $operation, 'value' => 'Planejado'];
        }
}

require __DIR__ . '/../src/view.php';
