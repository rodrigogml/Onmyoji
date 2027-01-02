<?php

declare(strict_types=1);

$root = dirname(__DIR__, 2);

require __DIR__ . '/../src/admin-access.php';
$secure = webUiUsesHttps();
$localUpdate = !$secure;
$scriptNonce = bin2hex(random_bytes(16));

header('Content-Type: text/html; charset=UTF-8');
header('Cache-Control: no-store');
header("Content-Security-Policy: default-src 'none'; script-src 'self' 'nonce-$scriptNonce'; connect-src 'self'; style-src 'self' 'nonce-$scriptNonce'; img-src 'self' blob:; media-src 'self' blob:; manifest-src 'self'; worker-src 'self'; frame-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
if (in_array($path, ['/api/applications/android', '/api/applications/instance/apk', '/api/applications/instance/manifest'], true)) {
    require __DIR__ . '/../src/auth.php';
    requireWebAdministrator($root, $secure, $_SERVER['REQUEST_METHOD'], true);
    session_write_close();
    require_once __DIR__ . '/../src/instance.php';
    require __DIR__ . '/../src/applications.php';
    downloadAndroidPackage($root, $path);
}
require __DIR__ . '/../src/conversations.php';
require __DIR__ . '/../src/miniapps-catalog.php';
$miniAppLaunch = [];
preg_match('~\A/apps/(' . WEB_MINI_APP_SLUG . ')/?\z~D', $path, $miniAppLaunch);
$opensMiniApp = webMiniAppSlug($miniAppLaunch[1] ?? null);
$taskPanelRoute = $path === '/' && array_key_exists('tasks-api', $_GET);
$browserPanelRoute = $path === '/' && array_key_exists('browser-api', $_GET);
$conversationApi = $taskPanelRoute || $browserPanelRoute || preg_match(WEB_CONVERSATIONS_PATH, $path) === 1 || preg_match(WEB_TASKS_PATH, $path) === 1;
$skillsApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'skills' && array_key_exists('api', $_GET);
$notesApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'notas' && array_key_exists('api', $_GET);
$daemonApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'daemon' && ($_GET['api'] ?? null) === 'daemon';
$pythonApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'python' && ($_GET['api'] ?? null) === 'python';
$androidApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'android' && ($_GET['api'] ?? null) === 'android';
$memoryApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'mcp-memory' && ($_GET['api'] ?? null) === 'memory';
$instructionsApi = !$opensMiniApp && ($_GET['section'] ?? null) === 'developer-instructions' && array_key_exists('api', $_GET);
$signaturePrepare = !$opensMiniApp && ($_GET['section'] ?? null) === 'mcp-email' && ($_GET['signature_prepare'] ?? null) === '1';
$emailMonitorEditor = !$opensMiniApp && ($_GET['section'] ?? null) === 'mcp-email' && array_key_exists('monitor_editor', $_GET);
if (!$conversationApi && !$opensMiniApp && !in_array($path, ['/', '/index.php'], true)) {
    http_response_code(404);
    exit('Página não encontrada.');
}

$method = $_SERVER['REQUEST_METHOD'];
if (!$conversationApi && !$memoryApi && !in_array($method, ['GET', 'HEAD', 'POST'], true)) {
    header('Allow: GET, HEAD, POST');
    http_response_code(405);
    exit;
}

if (!$conversationApi && !$skillsApi && !$notesApi && !$memoryApi && !$instructionsApi && !$opensMiniApp && isset($_GET['asset'])) {
    require_once __DIR__ . '/../src/skin.php';
    skinPublicAsset($root, skinLoad($root), $_GET['asset'], $method);
}

require __DIR__ . '/../src/auth.php';
requireWebAdministrator(
    $root, $secure, $method, $conversationApi || $skillsApi || $notesApi || $daemonApi || $pythonApi || $androidApi || $memoryApi || $instructionsApi || $signaturePrepare || $emailMonitorEditor,
    $opensMiniApp ? '/apps/' . $miniAppLaunch[1] : null,
);

if (!$conversationApi && !$memoryApi && !$opensMiniApp && isset($_GET['skin-preview'])) {
    require_once __DIR__ . '/../src/skin-editor.php';
    skinPreviewAsset($root, $_GET['skin-preview'], $_GET['image'] ?? null, $method);
}

require_once __DIR__ . '/../src/instance.php';
require __DIR__ . '/../src/daemon.php';
if ($opensMiniApp) {
    session_write_close();
    webMiniAppLaunch($root, $miniAppLaunch[1], $method);
}
if ($conversationApi) {
    if ($browserPanelRoute) {
        handleWebBrowserPanelRoute($root, $method, $secure);
    }
    if ($taskPanelRoute) {
        handleWebTasksPanelRoute($root, $method, $secure);
    }
    handleWebConversations($root, $path, $method, $secure);
}
require __DIR__ . '/../src/skills.php';
require __DIR__ . '/../src/portal.php';
if ($instructionsApi) {
    require __DIR__ . '/../src/developer-instructions.php';
    handleDeveloperInstructions($root, $method, $secure, $_GET['api']);
}
if ($memoryApi) {
    require __DIR__ . '/../src/mcp-memory.php';
    handleMcpMemoryApi($root, $method, $secure);
}
if ($skillsApi) {
    require __DIR__ . '/../src/skills-api.php';
    handleSkillsApi($root, $method, $secure, $_GET['api']);
}
if ($notesApi) {
    require __DIR__ . '/../src/notes-api.php';
    handleNotesApi($root, $method, $secure, $_GET['api']);
}
require __DIR__ . '/../src/update.php';
require_once __DIR__ . '/../src/daemon-control.php';
if ($androidApi) {
    require __DIR__ . '/../src/android.php';
    handleAndroidApi($root, $method, $secure);
}
if ($pythonApi) {
    require __DIR__ . '/../src/python-maintenance.php';
    handlePythonMaintenance($root, $method, $secure);
}
if ($daemonApi) {
    handleDaemonApi($root, $method, $secure);
}
require __DIR__ . '/../src/update-guide.php';
require __DIR__ . '/../src/cloudflare.php';
require __DIR__ . '/../src/public-hosts.php';
require __DIR__ . '/../src/keepass.php';
require __DIR__ . '/../src/keepass-access.php';
require __DIR__ . '/../src/keepass-vault.php';
require __DIR__ . '/../src/mcp-email.php';
require __DIR__ . '/../src/mcp-ssh.php';
require __DIR__ . '/../src/mcp-profile-catalog.php';
require __DIR__ . '/../src/mcp-documents.php';
require __DIR__ . '/../src/mcp-data-tables.php';
require __DIR__ . '/../src/mcp-vintem.php';
require __DIR__ . '/../src/mcp-nfse.php';
require __DIR__ . '/../src/schedules.php';
require __DIR__ . '/../src/channel-media.php';
require __DIR__ . '/../src/eccovox.php';
if ($emailMonitorEditor) {
    mcpEmailMonitorEditor($root, $method, $_GET['monitor_editor']);
}
if ($signaturePrepare) {
    mcpEmailPrepareSignatureImage($root, $method, $secure);
}
if (($_GET['section'] ?? null) === 'mcp-email' && array_key_exists('signature_image', $_GET)) {
    mcpEmailSignatureImage($root, $method, $_GET['signature_image']);
}

$sections = [
    'visao-geral' => ['label' => 'Visão geral', 'group' => 'Instância', 'icon' => 'overview'],
    'projetos' => ['label' => 'Projetos', 'group' => 'Instância', 'icon' => 'projects'],
    'apps' => ['label' => 'Mini Apps', 'group' => 'Instância', 'icon' => 'code'],
    'keepass-access' => ['label' => 'Cofre & 2FA', 'group' => 'Ferramentas', 'icon' => 'safe'],
    'aplicativos' => ['label' => 'Aplicativos', 'group' => 'Ferramentas', 'icon' => 'applications'],
    'daemon' => ['label' => 'Daemon', 'group' => 'Serviços', 'icon' => 'daemon'],
    'mini-apps' => ['label' => 'Publicação de Mini Apps', 'group' => 'Serviços', 'icon' => 'globe', 'hidden' => true],
    'agendamentos' => ['label' => 'Eventos e agendamentos', 'group' => 'Serviços', 'icon' => 'schedule'],
    'skin' => ['label' => 'Skin', 'group' => 'Geral', 'icon' => 'palette', 'menu' => 'settings'],
    'android' => ['label' => 'Aplicativo Android', 'group' => 'Geral', 'icon' => 'phone', 'menu' => 'settings'],
    'anexos' => ['label' => 'Anexos', 'group' => 'Geral', 'icon' => 'paperclip', 'menu' => 'settings'],
    'audio' => ['label' => 'Áudio', 'group' => 'Geral', 'icon' => 'microphone', 'menu' => 'settings'],
    'keepass' => ['label' => 'Cofres KeePass', 'group' => 'Geral', 'icon' => 'safe', 'menu' => 'settings'],
    'codex' => ['label' => 'Codex CLI', 'group' => 'Geral', 'icon' => 'agent', 'menu' => 'settings'],
    'execucao' => ['label' => 'Execução das conversas', 'group' => 'Geral', 'icon' => 'clock', 'menu' => 'settings'],
    'notificacoes' => ['label' => 'Notificações', 'group' => 'Geral', 'icon' => 'bell', 'menu' => 'settings'],
    'especialistas' => ['label' => 'Especialistas', 'group' => 'Geral', 'icon' => 'agent', 'menu' => 'settings'],
    'developer-instructions' => ['label' => 'Developer Instructions', 'group' => 'Geral', 'icon' => 'file', 'menu' => 'settings'],
    'cloudflare' => ['label' => 'Cloudflare', 'group' => 'Geral', 'icon' => 'cloudflare', 'menu' => 'settings'],
    'hosts' => ['label' => 'Hosts da aplicação', 'group' => 'Geral', 'icon' => 'globe', 'menu' => 'settings'],
    'skills' => ['label' => 'Skills', 'group' => 'Geral', 'icon' => 'skills', 'menu' => 'settings'],
    'python' => ['label' => 'Python e bibliotecas', 'group' => 'Geral', 'icon' => 'terminal', 'menu' => 'settings'],
    'git' => ['label' => 'Atualização do sistema', 'group' => 'Geral', 'icon' => 'update', 'menu' => 'settings'],
    'telegram' => ['label' => 'Telegram', 'group' => 'Canais de comunicação', 'icon' => 'telegram', 'menu' => 'settings'],
    'mcp-email' => ['label' => 'E-mail', 'group' => 'MCP: Ferramentas', 'icon' => 'mail', 'menu' => 'settings'],
    'mcp-ssh' => ['label' => 'SSH', 'group' => 'MCP: Ferramentas', 'icon' => 'terminal', 'menu' => 'settings'],
    'mcp-browser' => ['label' => 'Navegador', 'group' => 'MCP: Ferramentas', 'icon' => 'globe', 'menu' => 'settings'],
    'mcp-memory' => ['label' => 'Memória', 'group' => 'MCP: Ferramentas', 'icon' => 'memory', 'menu' => 'settings'],
    'mcp-pdf' => ['label' => 'PDF', 'group' => 'MCP: Ferramentas', 'icon' => 'pdf', 'menu' => 'settings'],
    'mcp-ocr' => ['label' => 'OCR', 'group' => 'MCP: Ferramentas', 'icon' => 'ocr', 'menu' => 'settings'],
    'mcp-excel' => ['label' => 'Excel', 'group' => 'MCP: Ferramentas', 'icon' => 'excel', 'menu' => 'settings'],
    'mcp-data-tables' => ['label' => 'Tabelas de dados', 'group' => 'MCP: Ferramentas', 'icon' => 'data-tables', 'menu' => 'settings'],
    'mcp-todoist' => ['label' => 'Todoist', 'group' => 'MCP: Integrações', 'icon' => 'todoist', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-forward-email' => ['label' => 'Forward Email', 'group' => 'MCP: Integrações', 'icon' => 'forward-email', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-omie' => ['label' => 'Omie', 'group' => 'MCP: Integrações', 'icon' => 'omie', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-notion' => ['label' => 'Notion', 'group' => 'MCP: Integrações', 'icon' => 'notion', 'menu' => 'settings', 'profile_catalog' => true],
    'eccovox' => ['label' => 'EccoVox', 'group' => 'MCP: Integrações', 'icon' => 'microphone', 'menu' => 'settings'],
    'mcp-mysql' => ['label' => 'MySQL', 'group' => 'MCP: Integrações', 'icon' => 'database', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-aws' => ['label' => 'AWS', 'group' => 'MCP: Integrações', 'icon' => 'cloud', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-bis2cmd' => ['label' => 'BIS2CMD', 'group' => 'MCP: Integrações', 'icon' => 'server', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-bis10cmd' => ['label' => 'BIS10CMD', 'group' => 'MCP: Integrações', 'icon' => 'server', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-google' => ['label' => 'Google', 'group' => 'MCP: Integrações', 'icon' => 'google', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-spotify' => ['label' => 'Spotify', 'group' => 'MCP: Integrações', 'icon' => 'spotify', 'menu' => 'settings', 'profile_catalog' => true],
    'mcp-vintem' => ['label' => 'Vintém', 'group' => 'MCP: Integrações', 'icon' => 'vintem', 'menu' => 'settings'],
    'mcp-nfse' => ['label' => 'NFS-e Nacional', 'group' => 'MCP: Integrações', 'icon' => 'file', 'menu' => 'settings'],
    'conversas' => ['label' => 'Conversas', 'group' => '', 'icon' => 'chat'],
    'tarefas' => ['label' => 'Tarefas', 'group' => '', 'icon' => 'schedule'],
    'notas' => ['label' => 'Notas', 'group' => '', 'icon' => 'file'],
];
$section = $_GET['section'] ?? 'conversas';
if ($section === 'tuneis' && $method !== 'POST') {
    header('Location: ?section=cloudflare&tab=tuneis', true, 302);
    exit;
}
if ($section === 'publicacao' && $method !== 'POST') {
    header('Location: ?section=mini-apps', true, 302);
    exit;
}
if (!is_string($section) || !isset($sections[$section])) {
    http_response_code(404);
    exit('Seção não encontrada.');
}
$conversationsEnabled = webConversationsConfigured($root);
$chatLive = $section === 'conversas' && $conversationsEnabled;
$isChannelMedia = in_array($section, ['anexos', 'audio', 'telegram'], true);
$isEccovox = $section === 'eccovox';
$chatStartsInList = $section === 'conversas' && (!isset($_GET['section']) || isset($_GET['project']));
$isPublicationSettings = $section === 'cloudflare';
$isMcpProfileSection = $sections[$section]['profile_catalog'] ?? false;
$isMcpDocument = in_array($section, MCP_DOCUMENT_SECTIONS, true);
$isMcpDataTables = $section === 'mcp-data-tables';
$isPortalRequest = ($_SERVER['HTTP_ACCEPT'] ?? '') === 'application/json';
$keepassScope = keepassScreenScope($section);
if ($method === 'GET') {
    keepassScreenLeave($root, $keepassScope, $_SERVER['HTTP_X_ONMYOJI_KEEPASS_LEAVING'] ?? null);
}
$cloudflareTab = $_GET['tab'] ?? 'executavel';
if (!in_array($cloudflareTab, ['executavel', 'contas', 'tuneis', 'consultas', 'mcp'], true)) {
    $cloudflareTab = 'executavel';
}
$keepassProfile = $_GET['profile'] ?? '';
if ($section !== 'keepass' || !is_string($keepassProfile) || preg_match('/\A[A-Za-z0-9_-]{1,1024}\z/', $keepassProfile) !== 1) {
    $keepassProfile = '';
}
$eccovoxTab = $_GET['tab'] ?? 'integracao';
if (!in_array($eccovoxTab, ['integracao', 'gateway', 'mcp'], true)) {
    $eccovoxTab = 'integracao';
}
$eccovoxChannel = ($_GET['channel'] ?? '') === 'telegram' ? 'telegram' : 'web';
$documentTab = in_array($_GET['tab'] ?? '', ['limites', 'diagnostico'], true) ? $_GET['tab'] : 'perfis';
$pythonTab = in_array($_GET['tab'] ?? '', ['bibliotecas', 'diagnostico'], true) ? $_GET['tab'] : 'ambiente';
$dataTablesTab = ($_GET['tab'] ?? '') === 'autoria' ? 'autoria' : 'schemas';
$documentReport = null;
$returnToSection = '?section=' . $section . match ($section) {
    'cloudflare' => '&tab=' . $cloudflareTab,
    'eccovox' => '&tab=' . $eccovoxTab . '&channel=' . $eccovoxChannel,
    'mcp-pdf', 'mcp-ocr', 'mcp-excel' => '&tab=' . $documentTab,
    'python' => '&tab=' . $pythonTab,
    'mcp-data-tables' => '&tab=' . $dataTablesTab,
    default => '',
};
$memoryTab = in_array($_GET['tab'] ?? null, ['memorias', 'aprendizado', 'assistente', 'diagnostico'], true) ? $_GET['tab'] : 'configuracoes';
if ($section === 'mcp-memory' && $memoryTab !== 'configuracoes') {
    $returnToSection .= '&tab=' . $memoryTab;
}
$schedulerTab = $section === 'agendamentos' && ($_GET['schedules_tab'] ?? '') === 'service';
if ($schedulerTab) {
    $returnToSection .= '&schedules_tab=service';
}
$selectedSkillId = $section === 'skills' ? ($_GET['skill'] ?? null) : null;
$selectedNote = '';
$notesTrash = false;
if ($section === 'notas') {
    $notesTrash = ($_GET['notas_view'] ?? null) === 'lixeira';
    $note = $_GET['nota'] ?? '';
    if (!$notesTrash && is_string($note) && preg_match('/\A[0-9a-f]{32}\z/', $note)) {
        $selectedNote = $note;
        $returnToSection .= '&nota=' . $selectedNote;
    } elseif ($notesTrash) {
        $returnToSection .= '&notas_view=lixeira';
    }
}
if (is_string($selectedSkillId) && $selectedSkillId !== '') {
    $returnToSection .= '&skill=' . rawurlencode($selectedSkillId);
}
if ($keepassProfile !== '') {
    $returnToSection .= '&profile=' . rawurlencode($keepassProfile);
}
$nfseVault = $section === 'mcp-nfse' && keepassUnlockProfileName($_GET['vault_profile'] ?? null) ? $_GET['vault_profile'] : null;
if ($nfseVault !== null) {
    $returnToSection .= '&vault_profile=' . rawurlencode($nfseVault);
}
$portalResponse = null;
$keepassVaultInitial = null;
$publicationSession = 'publication_results_cloudflare';
$backgroundUpdate = $method === 'GET' && $section === 'git' && ($_GET['check-update'] ?? null) === '1';
if ($isPortalRequest && $method === 'GET') {
    $portalResponse = match (true) {
        $backgroundUpdate => ['ok' => true, 'fragments' => ['portal-update', 'portal-settings-panel']],
        $isPublicationSettings && $cloudflareTab === 'tuneis' && ($_GET['tunnel-health'] ?? null) === '1'
            => ['ok' => true, 'fragments' => ['cloudflare-tunnels']],
        default => ['ok' => true, 'navigation' => true, 'fragments' => ['portal-view']],
    };
}

$csrf = $_SESSION['csrf'];
$requestError = null;
$skinEditor = null;
if ($method === 'POST') {
    $isJson = ($_SERVER['CONTENT_TYPE'] ?? '') === 'application/json';
    $nfseJson = $section === 'mcp-nfse' && $isJson;
    try {
        $post = match (true) {
            $nfseJson => mcpNfseReadImport(),
            $section === 'mcp-ssh' && $isJson => mcpSshReadJson(),
            default => $_POST,
        };
    } catch (RuntimeException $error) {
        http_response_code($error->getCode());
        $requestError = ['kind' => 'error', 'text' => $error->getMessage()];
    }
    $submittedCsrf = $post['csrf'] ?? null;
    $action = $post['action'] ?? null;
    $revision = $post['revision'] ?? null;
    if ($requestError === null && (!is_string($submittedCsrf) || !hash_equals($csrf, $submittedCsrf))) {
        http_response_code(403);
        $requestError = ['kind' => 'error', 'text' => 'Sessão inválida. Recarregue a página.'];
    } elseif ($requestError === null && (!is_string($action)
        || (!is_string($revision) && !($section === 'keepass-access' && $action === 'keepass-access:open')
            && !($isMcpDocument && $action === $section . ':installation')))) {
        http_response_code(400);
        $requestError = ['kind' => 'error', 'text' => 'Operação inválida.'];
    }
    if ($requestError !== null && $isPortalRequest) {
        portalJson(['ok' => false, 'message' => $requestError], http_response_code());
    }
}
if ($method === 'POST' && $requestError === null && $section === 'skin') {
    if ($isPortalRequest) {
        portalJson(['ok' => false, 'message' => ['kind' => 'error', 'text' => 'Abra a página Skin para salvar ou visualizar.']], 406);
    }
    require_once __DIR__ . '/../src/skin-editor.php';
    $skin = skinLoad($root);
    $skinEditor = skinEdit($root, $skin, $action, $revision, $_POST, $_FILES);
} elseif ($method === 'POST' && $requestError === null) {
    if (str_starts_with($action, 'keepass-vault:') && $section !== 'keepass-access') {
        keepassVaultError('Abra a ferramenta Cofre & 2FA para continuar.', 403);
    }
    if (in_array($action, ['keepass-vault:catalog', 'keepass-vault:browse', 'keepass-vault:search', 'keepass-vault:details', 'keepass-vault:reveal'], true)) {
        keepassVaultRespond($root, substr($action, strlen('keepass-vault:')), $_POST);
    }
    if ($keepassScope !== null && in_array($action, ['keepass-screen:lock', 'keepass-screen:activity'], true)) {
        $grantToken = $_POST['grant'] ?? null;
        $grant = keepassScreenGrant($root, $keepassScope, $grantToken);
        if ($action === 'keepass-screen:lock') {
            if ($grant !== null) {
                keepassUnlockClear($keepassScope);
            }
            http_response_code(204);
            exit;
        }
        if ($grant !== null) {
            try {
                keepassUnlockTouch($root, scope: $keepassScope);
                $grant = keepassScreenGrant($root, $keepassScope, $grantToken);
            } catch (RuntimeException) {
                $grant = null;
            }
        }
        if ($grant === null) {
            portalJson(['ok' => false], 403);
        }
        portalJson(['ok' => true, 'expiresAt' => $grant['expiresAt'], 'serverTime' => time()]);
    }
    $operation = '';
    $revisionConflict = false;
    $accountConfirmation = null;
    $errorCode = null;
    $updateResult = null;
    $settingsAction = false;
    $submittedKind = 'success';
    $keepassAccessFragments = [];
    try {
        if ($section === 'telegram' && $action === 'telegram:pair') {
            $status = channelMediaTelegramRpc($root, 'notification.status');
            if (($status['checks']['telegram_available'] ?? false) !== true) {
                throw new RuntimeException('O bot precisa estar conectado para gerar um PIN de pareamento.');
            }
            $pairing = channelMediaTelegramRpc($root, 'telegram.pair-request', ['ttl_seconds' => 300]);
            if (!is_string($pairing['pin'] ?? null) || preg_match('/\A[0-9]{6}\z/', $pairing['pin']) !== 1) {
                throw new RuntimeException('O daemon não retornou um PIN válido.');
            }
            $success = 'Envie /pair ' . $pairing['pin'] . ' na conversa privada com o bot em até 5 minutos.';
        } elseif ($section === 'telegram' && $action === 'telegram:receiver') {
            $result = channelMediaCall($root, readInstance($root), $section, 'read')['telegram'];
            if ($revision !== ($result['receiver_enabled'] ? 'enabled' : 'disabled')) {
                throw new RuntimeException('A configuração do recebimento mudou. Reabra a página.');
            }
            if (!$result['receiver_enabled'] && ($result['vault_profile'] === '' || $result['token_entry'] === '')) {
                throw new RuntimeException('Configure as credenciais do bot no setup da instância antes de habilitar o recebimento.');
            }
            channelMediaTelegramRpc($root, 'notification.configure', ['telegram_receiver_enabled' => !$result['receiver_enabled']]);
            $success = 'Recebimento atualizado. Reinicie o daemon para aplicar a mudança.';
        } elseif ($isChannelMedia && str_starts_with($action, 'channel-media:')) {
            $result = channelMediaCall($root, readInstance($root), $section, 'save', [
                'block' => substr($action, strlen('channel-media:')),
                'revision' => $revision,
                'fields' => $post['fields'] ?? null,
            ]);
            $success = $result['message'];
        } elseif ($isEccovox && str_starts_with($action, 'eccovox:')) {
            $operation = substr($action, strlen('eccovox:'));
            if (!in_array($operation, ['capabilities', 'test'], true)) {
                ignore_user_abort(true);
            }
            if ($isPortalRequest) {
                session_write_close();
            }
            if ($operation === 'channel') {
                $result = channelMediaCall($root, readInstance($root), 'eccovox', 'save', [
                    'block' => $post['block'] ?? null,
                    'revision' => $revision,
                    'catalog_revision' => $post['catalog_revision'] ?? null,
                    'confirm_staging' => $post['confirm_staging'] ?? '',
                    'staging_path' => $post['staging_path'] ?? null,
                    'fields' => $post['fields'] ?? null,
                ]);
            } else {
                $result = eccovoxCall($root, readInstance($root), $operation, $post);
            }
            $eccovoxOperationResult = $result;
            $success = $result['message'] ?? 'Capacidades do EccoVox consultadas.';
        } elseif ($section === 'git' && $action === 'update:refresh') {
            $settingsAction = true;
            refreshUpdate($root);
            $success = 'Consulta ao upstream concluída.';
        } elseif ($section === 'git' && $action === 'update:synchronize-gitignore') {
            $settingsAction = true;
            $success = updateRepairGitignore($root, $revision);
        } elseif ($section === 'git' && in_array($action, ['update:preserve-local', 'update:publish-local', 'update:retry-push'], true)) {
            $settingsAction = true;
            ignore_user_abort(true);
            set_time_limit(600);
            $commitMessage = $_POST['commit_message'] ?? '';
            if (!is_string($commitMessage)) {
                throw new RuntimeException('Informe uma mensagem de commit válida.');
            }
            if ($action === 'update:preserve-local') {
                $preservation = $_POST['preservation'] ?? '';
                $publishRevision = $_POST['publish_revision'] ?? '';
                if (!is_string($preservation) || !is_string($publishRevision)) {
                    throw new RuntimeException('Escolha uma forma válida de preservar as alterações locais.');
                }
                $preserved = $preservation === 'publish'
                    ? applyLocalUpdate($root, $publishRevision, $commitMessage)
                    : preserveLocalUpdate($root, $revision, $preservation, $commitMessage);
            } else {
                $preserved = $action === 'update:publish-local'
                    ? applyLocalUpdate($root, $revision, $commitMessage)
                    : retryLocalUpdate($root, $revision);
            }
            if ($preserved['status'] === 'push_failed') {
                throw new RuntimeException($preserved['message']);
            }
            $success = $preserved['message'];
        } elseif ($section === 'git' && in_array($action, ['update:apply', 'update:resume', 'update:restart-daemon', 'update:restore-local', 'update:keep-backup'], true)) {
            $settingsAction = true;
            ignore_user_abort(true);
            set_time_limit(600);
            if ($action === 'update:apply' && ($_POST['preservation'] ?? '') !== '') {
                throw new RuntimeException('Preserve as alterações locais antes de integrar o upstream.');
            }
            $success = match ($action) {
                'update:apply' => updateEnqueueJob($root, 'merge', $revision, $localUpdate, WEBUI_UPDATE_MERGE_MESSAGE),
                'update:resume' => updateStartDaemonJob($root, $revision, $localUpdate),
                'update:restart-daemon' => updateEnqueueJob($root, 'restart', $revision, $localUpdate, ''),
                'update:restore-local' => resumeLocalUpdate($root, $revision),
                'update:keep-backup' => keepLocalUpdateBackup($root, $revision),
            };
            if (in_array($action, ['update:apply', 'update:resume', 'update:restart-daemon'], true)) {
                $submittedKind = 'pending';
            }
        } elseif ($section === 'keepass' && str_starts_with($action, 'keepass:')) {
            keepassSettingsRequireReal($root);
            keepassUnlockTouch($root, scope: 'settings');
            $operation = substr($action, strlen('keepass:'));
            $success = submitKeePass($root, $operation, $_POST);
        } elseif ($section === 'keepass' && $action === 'keepass-access:configure') {
            keepassUnlockSave($root, $_POST);
            $success = 'Senhas de acesso salvas.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($keepassScope === 'settings' && $action === 'keepass-settings:unlock') {
            keepassUnlockStart($root, $_POST['password'] ?? null, 'settings');
            $success = 'Configurações desbloqueadas.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($section === 'keepass' && $action === 'keepass-settings:save-idle') {
            keepassUnlockSaveIdleMinutes($root, $_POST['idle_minutes'] ?? null);
            $success = 'Tempo de inatividade salvo.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($section === 'keepass-access' && $action === 'keepass-access:unlock') {
            keepassUnlockStart($root, $_POST['password'] ?? null);
            $success = 'Cofre desbloqueado.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($section === 'keepass-access' && $action === 'keepass-access:open') {
            $keepassVaultInitial = keepassAccessOpen($root, $_POST);
            $success = 'Cofre aberto.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($section === 'keepass-access' && $action === 'keepass-vault:select') {
            keepassVaultSelectProfile($root, $_POST);
            $success = 'Selecione um cofre para abrir.';
            $keepassAccessFragments = ['portal-view'];
        } elseif ($section === 'mcp-email' && str_starts_with($action, 'mcp-email:')) {
            $operation = substr($action, strlen('mcp-email:'));
            if ($isPortalRequest) {
                session_write_close();
            }
            $emailResult = submitMcpEmail($root, readInstance($root), $operation, $_POST);
            $success = $emailResult['text'];
            $submittedKind = $emailResult['kind'];
        } elseif ($section === 'mcp-ssh' && str_starts_with($action, 'mcp-ssh:')) {
            $operation = substr($action, strlen('mcp-ssh:'));
            try {
                $sshResult = submitMcpSsh($root, readInstance($root), $operation, $post);
            } finally {
                unset($post);
            }
            $success = $sshResult['message'];
            $mcpSshHostPreview = $sshResult['host_preview'] ?? null;
            if (!$isPortalRequest && $mcpSshHostPreview !== null && $operation === 'verify_host') {
                $_SESSION['mcp_ssh_dialog'] = ['host' => $mcpSshHostPreview];
            }
        } elseif ($isMcpDocument && str_starts_with($action, $section . ':')) {
            $operation = substr($action, strlen($section) + 1);
            if ($isPortalRequest) {
                session_write_close();
            }
            $documentResult = submitMcpDocument($root, readInstance($root), $section, $operation, $post);
            $success = $documentResult['message'] ?? 'Preparo consultado.';
            if ($operation === 'diagnose') {
                $documentReport = ['name' => $post['name'] ?? ''] + $documentResult;
                if (!$isPortalRequest) {
                    $_SESSION[$section . '-report'] = $documentReport;
                }
            }
        } elseif ($isMcpDataTables && str_starts_with($action, $section . ':')) {
            $operation = substr($action, strlen($section) + 1);
            if ($isPortalRequest) {
                session_write_close();
            }
            $success = submitMcpDataTables($root, readInstance($root), $operation, $post);
        } elseif ($isMcpProfileSection && str_starts_with($action, $section . ':')) {
            $operation = substr($action, strlen($section) + 1);
            if ($isPortalRequest) {
                session_write_close();
            }
            if ($isPortalRequest && in_array($section, MCP_OAUTH_SECTIONS, true) && str_starts_with($operation, 'oauth_')) {
                require_once __DIR__ . '/../src/mcp-oauth-operation.php';
                $oauth = submitMcpOAuth($root, readInstance($root), $section, substr($operation, 6), $post);
                portalJson(['ok' => true, 'oauth' => $oauth]);
            }
            $mcpProfileResult = submitMcpProfileCatalog($root, readInstance($root), $section, $sections[$section]['label'], $operation, $_POST);
            $success = $mcpProfileResult['message'] ?? 'Entrada KeePass consultada.';
        } elseif ($section === 'mcp-vintem' && str_starts_with($action, 'mcp-vintem:')) {
            $operation = substr($action, strlen('mcp-vintem:'));
            if ($isPortalRequest) {
                session_write_close();
            }
            $vintemResult = submitMcpVintem($root, readInstance($root), $operation, $_POST);
            $success = $vintemResult['text'];
            $mcpVintemTokenEditor = $vintemResult['tokenEditor'];
        } elseif ($section === 'mcp-nfse' && str_starts_with($action, 'mcp-nfse:')) {
            $operation = substr($action, strlen('mcp-nfse:'));
            if ($isPortalRequest && $operation === 'test') {
                session_write_close();
            }
            try {
                $success = submitMcpNfse($root, readInstance($root), $operation, $post, $nfseJson);
                if ($operation === 'save') {
                    $nfseVault = $post['vault_profile'];
                    $returnToSection = '?section=mcp-nfse&vault_profile=' . rawurlencode($nfseVault);
                }
            } finally {
                unset($post);
            }
        } elseif ($schedulerTab && str_starts_with($action, 'scheduler:')) {
            $success = submitSchedulerControl($root, substr($action, strlen('scheduler:')));
        } elseif ($section === 'agendamentos' && !$schedulerTab && $action === 'scheduler:check_email_now') {
            $checkId = $_POST['schedule_id'] ?? null;
            if (!is_string($checkId)) {
                throw new RuntimeException('Agendamento inválido.', 400);
            }
            $success = submitEmailCheckNow($root, $checkId);
        } elseif ($section === 'hosts' && str_starts_with($action, 'hosts:')) {
            $operation = substr($action, strlen('hosts:'));
            if (in_array($operation, ['oauth_test', 'oauth_external_start', 'oauth_external_confirm'], true)) {
                $testedOrigin = $_POST['origin'] ?? null;
            }
            $hostResult = submitPublicHosts($root, readInstance($root), $operation, $_POST);
            $success = $hostResult['message'];
        } elseif ($isPublicationSettings && str_starts_with($action, 'cloudflare:')) {
            $operation = substr($action, strlen('cloudflare:'));
            $outcome = submitCloudflare($root, $cloudflareTab, $operation, $_POST, $_SESSION[$publicationSession]);
            $success = $outcome['text'];
        } else {
            throw new RuntimeException('Operação inválida.', 400);
        }
        $submittedMessage = ['kind' => $outcome['kind'] ?? $submittedKind, 'text' => $success];
    } catch (UpdateCancelled $error) {
        $submittedMessage = ['kind' => 'cancelled', 'text' => $error->getMessage()];
    } catch (RuntimeException $error) {
        $submittedMessage = ['kind' => 'error', 'text' => $error->getMessage()];
        if (str_starts_with($action, 'keepass-access:') || str_starts_with($action, 'keepass-settings:')
            || str_starts_with($action, 'keepass-vault:')
            || ($section === 'keepass' && $error->getCode() === 403)) {
            if (in_array($error->getCode(), [403, 429], true)) {
                $portalStatus = $error->getCode();
                if ($section === 'keepass' && $portalStatus === 403) {
                    $keepassAccessFragments = ['portal-view'];
                } elseif (in_array($action, ['keepass-access:open', 'keepass-vault:select'], true)
                    && keepassUnlockState($root, 'access') === null) {
                    $keepassAccessFragments = ['portal-view'];
                }
            }
        } else {
            $submittedMessage['retry'] = $action === 'update:refresh';
        }
        if ($section === 'apps' && $error->getCode() === 409) {
            $portalStatus = 409;
        }
        if (!$isPortalRequest && ($error->getCode() === 400 || ($portalStatus ?? null) === 409)) {
            http_response_code($error->getCode());
            $requestError = $submittedMessage;
        }
        $revisionConflict = $isPortalRequest && $error instanceof CloudflareWebException
            && in_array($error->reason, ['stale_config', 'stale_revision', 'stale_catalog', 'stale_preview', 'stale_binary_selection'], true);
        if ($error instanceof CloudflareWebException) {
            $errorCode = $error->reason;
        }
        if (in_array($section, ['mcp-email', 'mcp-ssh', 'mcp-vintem'], true) && $error instanceof WebPythonOperationException) {
            $errorCode = $error->reason;
            $revisionConflict = in_array($errorCode, ['stale_revision', 'stale_preview'], true);
        }
        if (($isMcpProfileSection || $isMcpDocument || $isMcpDataTables) && $error instanceof WebPythonOperationException) {
            $errorCode = $error->reason;
            $revisionConflict = in_array($errorCode, ['stale_revision', 'vault_changed'], true);
        }
        if ($section === 'hosts' && $error instanceof WebPythonOperationException) {
            $errorCode = $error->reason;
            $revisionConflict = $errorCode === 'stale_revision';
        }
        if (($isChannelMedia || $isEccovox) && $error instanceof WebPythonOperationException) {
            $errorCode = $error->reason;
            $revisionConflict = in_array($errorCode, ['revision_conflict', 'stale_revision'], true);
        }
        if ($error instanceof KeePassWebException) {
            $errorCode = $error->reason;
            $revisionConflict = in_array($errorCode, ['stale_revision', 'stale_database', 'local_exists', 'vault_changed', 'vault_busy'], true);
        }
        if ($section === 'mcp-nfse' && in_array($errorCode, ['profile_exists', 'entry_occupied'], true)) {
            $portalStatus = 409;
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
            'fragments' => $isPublicationSettings && (isset($outcome) || $revisionConflict)
                ? portalPublicationFragments($outcome['action'] ?? $operation) : [],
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
        if ($revisionConflict && in_array($operation, ['validate_account_keepass', 'test_account_credentials', 'test_saved_account', 'test_zone_credentials'], true)) {
            $portalResponse['fragments'] = ['cloudflare-contas', 'cloudflare-tuneis', 'cloudflare-consultas', 'cloudflare-mcp'];
        }
        if ($settingsAction) {
            $portalResponse['fragments'] = $section === 'git' ? ['portal-update', 'portal-settings-panel'] : ['portal-settings-panel'];
        }
        $keepassCatalogChanged = $operation === 'create' && $errorCode === 'storage_failed';
        if ($section === 'keepass' && ($revisionConflict || $keepassCatalogChanged
            || ($submittedMessage['kind'] === 'success' && $operation !== '' && $operation !== 'test'))) {
            $portalResponse['fragments'] = ['keepass-profiles'];
        }
        if ($keepassAccessFragments !== []) {
            $portalResponse['fragments'] = $keepassAccessFragments;
        }
        if (in_array($section, ['mcp-email', 'mcp-ssh', 'mcp-vintem'], true)) {
            // Preserve a edição em caso de conflito e só substitua o catálogo após uma gravação.
            $portalResponse['fragments'] = $portalResponse['ok'] && $operation !== 'test' ? ['portal-view'] : [];
        }
        if ($section === 'mcp-ssh' && $operation === 'probe_host') {
            $portalResponse['fragments'] = [];
            if ($portalResponse['ok']) {
                $portalResponse['sshHostPreview'] = $mcpSshHostPreview;
            }
        }
        if ($isMcpDocument && $portalResponse['ok']) {
            $portalResponse['fragments'] = match ($operation) {
                'diagnose', 'install' => [$section . '-diagnostics'],
                'installation' => [],
                default => ['portal-view'],
            };
            $portalResponse += array_intersect_key($documentResult, array_flip(['diagnostics', 'guidance', 'links', 'installation']));
        }
        if ($isMcpDataTables && ($portalResponse['ok'] || $revisionConflict)) {
            $portalResponse['fragments'] = ['portal-view'];
        }
        if ($isMcpProfileSection && $portalResponse['ok']) {
            if ($operation === 'inspect') {
                $portalResponse['profileEntry'] = $mcpProfileResult['entry'];
                if ($section === 'mcp-todoist') {
                    $portalResponse['todoistEntry'] = $mcpProfileResult['entry'];
                }
            } elseif ($operation !== 'test') {
                $portalResponse['fragments'] = ['portal-view'];
            }
        }
        if ($section === 'mcp-nfse' && $portalResponse['ok'] && $operation === 'save') {
            $portalResponse['fragments'] = ['portal-view'];
        }
        if ($section === 'hosts') {
            $portalResponse['fragments'] = $portalResponse['ok'] || $revisionConflict || $action === 'hosts:oauth_test'
                ? ['portal-view'] : [];
        }
        if ($isChannelMedia && $portalResponse['ok'] && $action !== 'telegram:pair') {
            $portalResponse['fragments'] = ['portal-view'];
        }
        if ($isEccovox && $portalResponse['ok'] && isset($eccovoxOperationResult)) {
            if ($operation === 'capabilities') {
                $portalResponse['eccovoxCapabilities'] = $eccovoxOperationResult;
            } elseif ($operation !== 'test') {
                $portalResponse['fragments'] = ['portal-view'];
            }
        }
        if ($schedulerTab && str_starts_with($action, 'scheduler:')) {
            $portalResponse['fragments'] = ['portal-view'];
        }
        if ($section === 'agendamentos' && $action === 'scheduler:check_email_now' && $portalResponse['ok']) {
            $portalResponse['fragments'] = ['portal-view'];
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
    if ($isMcpDocument) {
        $documentReport = $_SESSION[$section . '-report'] ?? null;
        unset($_SESSION[$section . '-report']);
    }
}
$cloudflareResults = $isPublicationSettings ? ($_SESSION[$publicationSession] ?? []) : [];
$instance = readInstance($root);
$keepassAccessError = null;
$keepassSettingsMode = 'locked';
$keepassGrant = null;
if ($keepassScope !== null && ($portalResponse === null || $portalResponse['fragments'] !== [])) {
    try {
        if ($section === 'keepass-access') {
            $keepassAccessState = keepassAccessPanelState($root, $instance);
            $keepassGrant = keepassUnlockState($root, 'access');
        } elseif (!keepassUnlockConfigured($root)) {
            $keepassSettingsMode = 'initial';
        } else {
            $keepassGrant = keepassUnlockState($root, 'settings');
            $keepassSettingsMode = $keepassGrant['mode'] ?? 'locked';
        }
    } catch (RuntimeException $error) {
        $keepassAccessError = $error->getMessage();
    }
    if ($section === 'keepass' && $keepassSettingsMode !== 'real') {
        $keepassProfile = '';
        $returnToSection = '?section=keepass';
        if (in_array('keepass-profiles', $portalResponse['fragments'] ?? [], true)) {
            $portalResponse['fragments'] = ['portal-view'];
        }
    }
}
session_write_close();

$workspaceTitle = $instance['name'];
$brandName = $instance['installed'] ? $workspaceTitle : 'Onmyōji';
require_once __DIR__ . '/../src/skin.php';
$skin = skinPanelAssets($root, $skin ?? skinLoad($root));
$interfaceName = $skin['displayName'] ?? $brandName;
$version = $instance['version'];
$updateChecked = $backgroundUpdate || $updateResult !== null;
$activeUpdateJob = $section === 'git' ? updateReadJob($root) : null;
$update = match (true) {
    $backgroundUpdate && !in_array($activeUpdateJob['status'] ?? null, ['queued', 'running'], true) =>
        checkUpdate($root, refreshUpstream: ($_GET['refresh-upstream'] ?? null) === '1'),
    $updateResult !== null => $updateResult,
    $section === 'git' => readUpdate($root),
    default => ['status' => 'unknown', 'version' => $version, 'available' => '', 'missing' => 0, 'revision' => ''],
};
$update['job'] = $activeUpdateJob;
$installedVersion = $update['version'] ?: $version;
$upstreamVersion = $update['available'];
$hasNewerVersion = $update['status'] === 'available' && $installedVersion !== '' && $upstreamVersion !== ''
    && version_compare($upstreamVersion, $installedVersion, '>');
$headerUpdate = match (true) {
    in_array($activeUpdateJob['status'] ?? null, ['queued', 'running'], true) =>
        ['label' => 'Atualização em andamento', 'kind' => 'pending'],
    isset($update['recovery']) => ['label' => 'Atualização pendente de retomada', 'kind' => 'pending'],
    default => match ($update['status']) {
        'current' => ['label' => 'Instância atualizada', 'kind' => 'current'],
        'available' => ['label' => $hasNewerVersion ? 'Atualização disponível' : 'Integração do upstream pendente',
            'kind' => 'available'],
        'unknown' => isset($update['error'])
            ? ['label' => 'Consulta indisponível', 'kind' => 'error']
            : ['label' => 'Verificar atualização', 'kind' => 'pending'],
        default => ['label' => 'Consulta indisponível', 'kind' => 'error'],
    },
};
$details = [];
$forms = [];
$summary = [];
$updateNotice = null;
$updateGuide = null;
$revision = '';
$enabled = $isPublicationSettings || $isChannelMedia || $isMcpProfileSection || $isMcpDocument || $isMcpDataTables || $isEccovox
    || in_array($section, ['visao-geral', 'skin', 'codex', 'developer-instructions', 'skills', 'apps', 'mini-apps', 'keepass', 'daemon', 'git', 'mcp-email', 'mcp-ssh', 'mcp-browser', 'mcp-memory', 'mcp-vintem', 'mcp-nfse', 'hosts', 'agendamentos'], true);

switch ($section) {
    case 'aplicativos':
        require __DIR__ . '/../src/applications.php';
        $enabled = true;
        $androidPackage = androidPackageDetails($root, $version);
        $instancePackage = androidPackageDetails($root, '', true);
        break;
    case 'developer-instructions':
        $instructionSource = $_GET['file'] ?? '';
        if (!is_string($instructionSource) || !preg_match('/\A[a-z-]{1,32}\z/', $instructionSource)) {
            $instructionSource = '';
        }
        break;
    case 'execucao':
    case 'android':
    case 'python':
    case 'notificacoes':
    case 'especialistas':
    case 'notas':
        $enabled = true;
        break;
    case 'anexos':
    case 'audio':
    case 'telegram':
        $channelMediaError = null;
        try {
            $channelMedia = channelMediaCall($root, $instance, $section, 'read');
        } catch (RuntimeException $error) {
            $channelMediaError = $error->getMessage();
        }
        break;
    case 'mcp-data-tables':
        $dataTablesError = null;
        if ($portalResponse === null || $portalResponse['fragments'] !== []) {
            try {
                $dataTablesState = mcpDataTablesCall($root, $instance, 'status');
            } catch (RuntimeException $error) {
                $dataTablesError = $error->getMessage();
            }
        }
        break;
    case 'mcp-pdf':
    case 'mcp-ocr':
    case 'mcp-excel':
        $documentError = null;
        if ($portalResponse === null || $portalResponse['fragments'] !== []) {
            try {
                $documentState = mcpDocumentCall($root, $instance, $section, 'status');
            } catch (RuntimeException $error) {
                $documentError = $error->getMessage();
            }
        }
        break;
    case 'eccovox':
        $eccovoxError = $eccovoxGatewayError = null;
        if ($portalResponse === null || $portalResponse['fragments'] !== []) {
            try {
                $eccovoxState = eccovoxCall($root, $instance, 'status');
            } catch (RuntimeException $error) {
                $eccovoxError = $error->getMessage();
            }
            try {
                $eccovoxGateway = channelMediaCall($root, $instance, 'eccovox', 'read');
            } catch (RuntimeException $error) {
                $eccovoxGatewayError = $error->getMessage();
            }
        }
        break;
    case 'visao-geral':
        $summary = [['label' => 'Daemon', 'value' => readDaemonRuntime($root), 'icon' => 'activity']];
        if (isset($instance['error'])) {
            $message ??= ['kind' => 'error', 'text' => $instance['error']];
        }
        break;
    case 'codex':
        $details = [
            ['label' => 'Workspace', 'value' => $instance['workspace'] ?: 'Não configurado'],
        ];
        if (isset($instance['error'])) {
            $message ??= ['kind' => 'error', 'text' => $instance['error']];
        }
        break;
    case 'skills':
        $skillState = readSkills($root);
        $selectedSkill = null;
        foreach ($skillState['skills'] as $skill) {
            if ($skill['id'] === $selectedSkillId) {
                $selectedSkill = $skill;
                break;
            }
        }
        if (isset($skillState['error'])) {
            $message ??= ['kind' => 'error', 'text' => $skillState['error']];
        }
        break;
    case 'apps':
        $miniAppsCatalog = [];
        $miniAppsCatalogError = null;
        if ($portalResponse === null || $portalResponse['fragments'] !== []) {
            try {
                $catalog = webMiniAppsCall($root, 'list')['apps'] ?? null;
                if (!is_array($catalog) || !array_is_list($catalog)) {
                    throw new RuntimeException('O Daemon retornou um catálogo inválido.');
                }
                $miniAppsCatalog = array_filter(
                    $catalog,
                    static fn ($app): bool => is_array($app) && webMiniAppSlug($app['slug'] ?? null)
                        && is_string($app['title'] ?? null)
                );
            } catch (RuntimeException $error) {
                $miniAppsCatalogError = $error->getMessage();
            }
        }
        break;
    case 'daemon':
        $daemon = null;
        $daemonError = null;
        try {
            $daemon = daemonControlCall($root, ['--control-status']);
        } catch (RuntimeException $error) {
            $daemonError = $error->getMessage();
        }
        $daemonJob = daemonReadJob($root);
        break;
    case 'keepass':
        $keepassState = [];
        try {
            if ($keepassSettingsMode === 'real') {
                $keepassState = keepassCall($root, $instance, 'status');
            }
        } catch (RuntimeException $error) {
            $keepassState['error'] = $error->getMessage();
        }
        break;
    case 'mcp-email':
        $mcpEmailState = [];
        $mcpEmailError = null;
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $mcpEmailState = mcpEmailCall($root, $instance, 'status');
            }
        } catch (RuntimeException $error) {
            $mcpEmailError = $error->getMessage();
        }
        break;
    case 'mcp-ssh':
        $mcpSshState = [];
        $mcpSshError = null;
        $mcpSshDialog = $_SESSION['mcp_ssh_dialog'] ?? [];
        unset($_SESSION['mcp_ssh_dialog']);
        $mcpSshHostPreview ??= $mcpSshDialog['host'] ?? null;
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $mcpSshState = mcpSshCall($root, $instance, 'status');
            }
        } catch (RuntimeException $error) {
            $mcpSshError = $error->getMessage();
        }
        break;
    case 'mcp-todoist':
    case 'mcp-forward-email':
    case 'mcp-omie':
    case 'mcp-notion':
    case 'mcp-mysql':
    case 'mcp-aws':
    case 'mcp-bis2cmd':
    case 'mcp-bis10cmd':
    case 'mcp-google':
    case 'mcp-spotify':
        $mcpProfileState = [];
        $mcpProfileError = null;
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $mcpProfileState = mcpProfileCatalogCall($root, $instance, $section, $sections[$section]['label'], 'status');
            }
        } catch (RuntimeException $error) {
            $mcpProfileError = $error->getMessage();
        }
        break;
    case 'mcp-vintem':
        $mcpVintemState = [];
        $mcpVintemError = null;
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $mcpVintemState = mcpVintemCall($root, $instance, 'status');
            }
        } catch (RuntimeException $error) {
            $mcpVintemError = $error->getMessage();
        }
        break;
    case 'mcp-nfse':
        $mcpNfseState = [];
        $mcpNfseError = null;
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $mcpNfseState = mcpNfseCatalog($root, $instance, $nfseVault);
                $mcpNfseError = $mcpNfseState['error'] ?? null;
            }
        } catch (RuntimeException $error) {
            $mcpNfseError = $error->getMessage();
        }
        break;
    case 'agendamentos':
        if ($schedulerTab) {
            $scheduler = readSchedulerService($root);
        } else {
            $schedules = readSchedules($root, $instance, $_GET);
        }
        break;
    case 'hosts':
        $publicHostsState = [];
        $publicHostsError = null;
        $publishedHostApps = webPublishedMiniApps($root);
        if ($portalResponse === null || $portalResponse['fragments'] !== []) {
            try {
                $publicHostsState = publicHostsCall($root, $instance, 'list');
            } catch (RuntimeException $error) {
                $publicHostsError = $error->getMessage();
            }
        }
        break;
    case 'keepass-access':
    case 'mini-apps':
        break;
    case 'cloudflare':
        $cloudflareState = [];
        $renderFragments = $portalResponse['fragments'] ?? ['portal-view'];
        $publishedTunnelApps = array_intersect(['portal-view', 'cloudflare-tuneis', 'cloudflare-tunnel-editors'], $renderFragments)
            ? webPublishedMiniApps($root) : [];
        try {
            if ($portalResponse === null || $portalResponse['fragments'] !== []) {
                $inspectVersions = (
                    $portalResponse === null || ($portalResponse['navigation'] ?? false)
                    || array_intersect(['cloudflare-executable-current', 'cloudflare-executable-selection'], $portalResponse['fragments']) !== []
                );
                $cloudflareState = cloudflareCall(
                    $root, $instance, 'status',
                    $inspectVersions ? ['inspect_versions' => true] : [],
                );
                if ($inspectVersions && cloudflareBinaryUpdateIsStale($cloudflareResults, $cloudflareState)) {
                    $staleUpdate = $cloudflareResults['update_binary'];
                    unset($cloudflareResults['update_binary']);
                    startWebSession($root, $secure);
                    if (($_SESSION[$publicationSession]['update_binary'] ?? null) === $staleUpdate) {
                        unset($_SESSION[$publicationSession]['update_binary']);
                    }
                    session_write_close();
                }
            }
        } catch (RuntimeException $error) {
            $cloudflareState['error'] = $error->getMessage();
        }
        break;
    case 'git':
        $revision = $update['revision'];
        $daemonVersionState = updateDaemonVersionState($root, $update, $installedVersion);
        $updateGuide = buildUpdateGuide($update, $activeUpdateJob, $hasNewerVersion, $daemonVersionState['restartRevision']);
        $summary = [
            [
                'label' => 'Versão do upstream',
                'value' => $upstreamVersion ?: ($updateChecked ? 'Indisponível' : 'Aguardando consulta'),
                'icon' => 'update',
            ],
            [
                'label' => 'Versão instalada',
                'value' => $installedVersion ?: 'Indisponível',
                'icon' => 'instance',
                'increaseLabel' => $hasNewerVersion ? 'Versão mais recente disponível' : null,
            ],
            [
                'label' => 'Versão do daemon',
                'value' => $daemonVersionState['version'] ?: 'Indisponível',
                'icon' => 'daemon',
                'increaseLabel' => $daemonVersionState['versionMismatch'] ? 'Reinicie o daemon para carregar a versão instalada' : null,
            ],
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
        }
        $forms[] = ['id' => 'update:review-local', 'title' => 'Alterações locais', 'submit' => 'Revisar alterações'];
        if (isset($update['error']) && !($message['retry'] ?? false)) {
            $updateNotice = ['kind' => 'error', 'text' => $update['error'], 'retry' => true];
        }
        break;
    default:
        $planned = [
            'conversas' => ['Threads', 'Mensagens e anexos'],
        ];
        foreach ($planned[$section] as $operation) {
            $details[] = ['label' => $operation, 'value' => 'Planejado'];
        }
}

require __DIR__ . '/../src/view.php';
