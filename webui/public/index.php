<?php

declare(strict_types=1);

$root = dirname(__DIR__, 2);

require __DIR__ . '/../src/admin-access.php';
$secure = webUiUsesHttps();
$localUpdate = !$secure;

header('Content-Type: text/html; charset=UTF-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self'; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
require __DIR__ . '/../src/conversations.php';
$conversationApi = preg_match(WEB_CONVERSATIONS_PATH, $path) === 1;
if (!$conversationApi && !in_array($path, ['/', '/index.php'], true)) {
    http_response_code(404);
    exit('Página não encontrada.');
}

$method = $_SERVER['REQUEST_METHOD'];
if (!$conversationApi && !in_array($method, ['GET', 'HEAD', 'POST'], true)) {
    header('Allow: GET, HEAD, POST');
    http_response_code(405);
    exit;
}

if (!$conversationApi && isset($_GET['asset'])) {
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

require __DIR__ . '/../src/auth.php';
requireWebAdministrator($root, $secure, $method, $conversationApi);

require __DIR__ . '/../src/instance.php';
if ($conversationApi) {
    handleWebConversations($root, $path, $method, $secure);
}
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
$chatLive = $section === 'conversas' && webConversationsConfigured($root);
$isPublicationSettings = in_array($section, ['cloudflare', 'mini-apps'], true);
$isPortalRequest = ($_SERVER['HTTP_ACCEPT'] ?? '') === 'application/json';
$cloudflareTab = $_GET['tab'] ?? 'executavel';
if (!in_array($cloudflareTab, ['executavel', 'contas', 'tuneis'], true)) {
    $cloudflareTab = 'executavel';
}
$returnToSection = '?section=' . $section . ($section === 'cloudflare' ? '&tab=' . $cloudflareTab : '');
$portalResponse = null;
$publicationSession = 'publication_results_' . $section;
$backgroundUpdate = $method === 'GET' && $section === 'git' && ($_GET['check-update'] ?? null) === '1';
if ($isPortalRequest && $method === 'GET') {
    $portalResponse = $backgroundUpdate
        ? ['ok' => true, 'fragments' => ['portal-update', 'portal-settings-panel']]
        : ['ok' => true, 'navigation' => true, 'fragments' => ['portal-view']];
}

$csrf = $_SESSION['csrf'];
$requestError = null;
if ($method === 'POST') {
    $submittedCsrf = $_POST['csrf'] ?? null;
    $action = $_POST['action'] ?? null;
    $revision = $_POST['revision'] ?? null;
    if (!is_string($submittedCsrf) || !hash_equals($csrf, $submittedCsrf)) {
        http_response_code(403);
        $requestError = ['kind' => 'error', 'text' => 'Sessão inválida. Recarregue a página.'];
    } elseif (!is_string($action) || !is_string($revision)) {
        http_response_code(400);
        $requestError = ['kind' => 'error', 'text' => 'Operação inválida.'];
    }
    if ($requestError !== null && $isPortalRequest) {
        portalJson(['ok' => false, 'message' => $requestError], http_response_code());
    }
}
if ($method === 'POST' && $requestError === null) {
    $operation = '';
    $revisionConflict = false;
    $accountConfirmation = null;
    $errorCode = null;
    $updateResult = null;
    $settingsAction = false;
    try {
        if ($section === 'git' && $action === 'update:refresh') {
            $settingsAction = true;
            refreshUpdate($root);
            $success = 'Consulta ao upstream concluída.';
        } elseif ($section === 'git' && in_array($action, ['update:publish-local', 'update:retry-push'], true)) {
            $settingsAction = true;
            ignore_user_abort(true);
            set_time_limit(600);
            $commitMessage = $_POST['commit_message'] ?? '';
            if (!is_string($commitMessage)) {
                throw new RuntimeException('Informe uma mensagem de commit válida.');
            }
            $published = $action === 'update:publish-local'
                ? applyLocalUpdate($root, $revision, $commitMessage)
                : retryLocalUpdate($root, $revision);
            if ($published['status'] === 'push_failed') {
                throw new RuntimeException($published['message']);
            }
            $success = $published['message'];
        } elseif ($section === 'git' && in_array($action, ['update:apply', 'update:resume', 'update:restore-local', 'update:keep-backup'], true)) {
            $settingsAction = true;
            ignore_user_abort(true);
            set_time_limit(600);
            $preservation = $_POST['preservation'] ?? '';
            $commitMessage = $_POST['commit_message'] ?? '';
            if (!is_string($preservation) || !is_string($commitMessage)) {
                throw new RuntimeException('Estratégia de preservação ou mensagem do commit inválida.');
            }
            $success = match ($action) {
                'update:apply' => updateStartJob($root, $revision, $localUpdate, $preservation, $commitMessage),
                'update:resume' => resumeUpdate($root, $revision, $localUpdate),
                'update:restore-local' => resumeLocalUpdate($root, $revision),
                'update:keep-backup' => keepLocalUpdateBackup($root, $revision),
            };
        } elseif ($isPublicationSettings && str_starts_with($action, $section . ':')) {
            $operation = substr($action, strlen($section) + 1);
            $outcome = submitCloudflare($root, $section, $operation, $_POST, $_SESSION[$publicationSession]);
            $success = $outcome['text'];
        } elseif ($section === 'skills' && str_starts_with($action, 'skill:')
            && in_array($_POST['enabled'] ?? '0', ['0', '1'], true)) {
            $settingsAction = true;
            updateSkill($root, substr($action, 6), ($_POST['enabled'] ?? '0') === '1', $revision);
            $success = 'Estado de publicação da skill salvo para o próximo lançamento.';
        } else {
            throw new RuntimeException('Operação inválida.', 400);
        }
        $submittedMessage = ['kind' => $outcome['kind'] ?? 'success', 'text' => $success];
    } catch (UpdateCancelled $error) {
        $submittedMessage = ['kind' => 'cancelled', 'text' => $error->getMessage()];
    } catch (RuntimeException $error) {
        $submittedMessage = ['kind' => 'error', 'text' => $error->getMessage(), 'retry' => $action === 'update:refresh'];
        if (!$isPortalRequest && $error->getCode() === 400) {
            http_response_code(400);
            $requestError = $submittedMessage;
        }
        $revisionConflict = $isPortalRequest && $error instanceof CloudflareWebException
            && in_array($error->reason, ['stale_config', 'stale_revision', 'stale_catalog', 'stale_preview'], true);
        if ($error instanceof CloudflareWebException) {
            $errorCode = $error->reason;
        }
        if ($isPortalRequest && $operation === 'save_account' && $error instanceof CloudflareWebException && $error->confirmationTicket !== null) {
            $accountConfirmation = ['ticket' => $error->confirmationTicket, 'reason' => $error->getMessage()];
        }
    }
    if ($section === 'git' && $settingsAction) {
        $updateResult = readUpdate($root);
        if ($submittedMessage['retry'] ?? false) {
            $updateResult = updateUnknown($updateResult, $submittedMessage['text']);
        }
    }
    if ($isPortalRequest) {
        $portalResponse = [
            'ok' => $submittedMessage['kind'] !== 'error',
            'message' => $submittedMessage,
            'fragments' => isset($outcome) || $revisionConflict ? portalPublicationFragments($section, $outcome['action'] ?? $operation) : [],
            'conflict' => $revisionConflict || $accountConfirmation !== null,
        ];
        if ($accountConfirmation !== null) {
            $portalResponse['accountConfirmation'] = $accountConfirmation;
        }
        if ($errorCode !== null) {
            $portalResponse['errorCode'] = $errorCode;
        }
        if (isset($outcome['accountKeepass'])) {
            $portalResponse['accountKeepass'] = $outcome['accountKeepass'];
        }
        if ($revisionConflict && in_array($operation, ['validate_account_keepass', 'test_account_credentials', 'test_saved_account'], true)) {
            $portalResponse['fragments'] = ['cloudflare-contas', 'cloudflare-tuneis'];
        }
        if ($settingsAction) {
            $portalResponse['fragments'] = $section === 'git' ? ['portal-update', 'portal-settings-panel'] : ['portal-settings-panel'];
        }
    } elseif ($requestError === null) {
        $_SESSION['message'] = $submittedMessage;
        if ($updateResult !== null) {
            $_SESSION['update_result'] = $updateResult;
        }
        header('Location: ' . $returnToSection, true, 303);
        exit;
    }
}

$message = $requestError ?? ($backgroundUpdate || $isPortalRequest ? null : ($_SESSION['message'] ?? null));
$updateResult ??= $backgroundUpdate ? null : ($_SESSION['update_result'] ?? null);
if (!$backgroundUpdate && !$isPortalRequest) {
    unset($_SESSION['message'], $_SESSION['update_result']);
}
$cloudflareResults = $isPublicationSettings ? ($_SESSION[$publicationSession] ?? []) : [];
session_write_close();

$instance = readInstance($root);
$workspaceTitle = $instance['name'];
$brandName = $instance['installed'] ? $workspaceTitle : 'Onmyōji';
$version = $instance['version'];
$updateChecked = $backgroundUpdate || $updateResult !== null;
$activeUpdateJob = $section === 'git' ? updateReadJob($root) : null;
$update = match (true) {
    $backgroundUpdate && !in_array($activeUpdateJob['status'] ?? null, ['queued', 'running'], true) => checkUpdate($root),
    $updateResult !== null => $updateResult,
    $section === 'git' => readUpdate($root),
    default => ['status' => 'unknown', 'version' => $version, 'available' => '', 'missing' => 0, 'revision' => ''],
};
$update['job'] = $activeUpdateJob;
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
            $message ??= ['kind' => 'error', 'text' => $instance['error']];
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
            $message ??= ['kind' => 'error', 'text' => $instance['error']];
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
        $localRecovery = $update['localRecovery'] ?? null;
        $windowsUpdateDescription = PHP_OS_FAMILY === 'Windows'
            ? 'Se for preciso parar ou iniciar o daemon, o Windows poderá solicitar a confirmação do UAC na máquina que hospeda a interface. A elevação é usada pelo sc.exe. O Git e a migração usam a conta da Web UI.'
            : null;
        $summary = [
            ['label' => 'Versão instalada', 'value' => ($update['version'] ?: $version) ?: 'Indisponível', 'icon' => 'instance'],
            ['label' => 'Versão do upstream', 'value' => $update['available'] ?: ($updateChecked ? 'Indisponível' : 'Aguardando consulta'), 'icon' => 'git'],
        ];
        $originRemote = $update['originRemote'] ?? '';
        $originBranch = $update['originBranch'] ?? '';
        $details = [
            ['label' => 'Branch de atualização', 'value' => 'upstream/main'],
            ['label' => 'Origem Remoto', 'value' => $originRemote === '' ? 'Não configurado' : $originRemote],
            ['label' => 'Origem Branch', 'value' => $originBranch === '' ? 'Não configurada' : $originBranch],
        ];
        if ($update['status'] === 'available') {
            $details[] = ['label' => 'Commits pendentes', 'value' => (string) $update['missing']];
            if (!isset($update['blocked']) && $recovery === null && !in_array($activeUpdateJob['status'] ?? null, ['queued', 'running'], true)) {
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
        $forms[] = ['id' => 'update:review-local', 'title' => 'Alterações locais', 'submit' => 'Revisar alterações'];
        if ($recovery !== null) {
            $recoveryMessage = $recovery['message'];
            if ($recovery['phase'] !== 'manual') {
                if (PHP_OS_FAMILY !== 'Windows' || $localUpdate) {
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
        if ($recovery === null && $localRecovery !== null) {
            $updateNotice = ['kind' => $localRecovery['phase'] === 'restore' ? 'pending' : 'error', 'text' => $localRecovery['message']];
            if (!empty($localRecovery['canRestore'])) {
                $forms[] = ['id' => 'update:restore-local', 'title' => 'Restaurar alterações locais', 'submit' => 'Reaplicar alterações',
                            'revision' => $localRecovery['revision']];
            }
            if (!empty($localRecovery['canKeep'])) {
                $forms[] = ['id' => 'update:keep-backup', 'title' => 'Manter backup local', 'submit' => 'Guardar backup no Git',
                            'revision' => $localRecovery['revision'], 'description' => 'Mantém as alterações guardadas numa referência Git local e encerra a recuperação desta atualização.'];
            }
        }
        $forms[] = ['id' => 'update:refresh', 'title' => 'Verificar atualizações', 'submit' => 'Consultar upstream'];
        if ($recovery === null && $localRecovery === null && isset($update['error']) && !($message['retry'] ?? false)) {
            $updateNotice = ['kind' => 'error', 'text' => $update['error'], 'retry' => true];
        } elseif ($recovery === null && $localRecovery === null && isset($update['blocked'])) {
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
