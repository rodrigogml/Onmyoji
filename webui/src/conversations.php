<?php

declare(strict_types=1);

const WEB_CONVERSATIONS_PATH = '~\A/api/(?:browser/settings|codex/(?:usage|settings|login)|specialists(?:/[a-z0-9][a-z0-9_-]*(?:/profile)?)?|projects(?:/workspace/(?:validate|browse)|/[A-Za-z0-9_-]{16,64})?|conversations(?:/execution-settings|/notifications|/options|/learning|/memory-sessions|/voice-session|/transcribe|/[A-Za-z0-9_-]{16,64}(?:/(?:messages|attachments)(?:/[A-Za-z0-9_-]{16,64})?|/messages/[A-Za-z0-9_-]{16,64}/(?:queue|resume|read)|/planning-questions/[A-Za-z0-9_-]{16,64}/answer|/fork/[A-Za-z0-9_-]{16,64}|/browser|/stop|/resume-queue)?)?)\z~D';
const WEB_CONVERSATIONS_MAX_REQUEST = 262144;
const WEB_CONVERSATIONS_MAX_REPLY = 2097152;
const WEB_TASKS_PATH = '~\A/api/tasks(?:/(?:settings|preview|dictation|tags|folders(?:/[a-f0-9]{32}|/inbox)?|[a-f0-9]{32}(?:/(?:run|postpone|complete|reopen|resolve))?))?\z~D';

function webConversationsConfigured(string $root): bool
{
    try {
        $config = readOnmyojiFile($root, 'configs/web-ui/conversations.toml');
    } catch (RuntimeException) {
        return false;
    }
    if ($config === null) {
        return false;
    }
    $directives = array_filter(array_map(
        static fn (string $line): string => trim(explode('#', $line, 2)[0]),
        explode("\n", $config),
    ), static fn (string $line): bool => $line !== '');

    return count($directives) === 1 && preg_match('/\Aenabled[ \t]*=[ \t]*true\z/', reset($directives)) === 1;
}

function webConversationsError(int $status, string $code): never
{
    http_response_code($status);
    echo json_encode(['error' => ['code' => $code]], JSON_THROW_ON_ERROR);
    exit;
}

/** Transfere o corpo do upload em blocos sem depender da extensão cURL. */
function webConversationsUpload(int $port, string $resource, string $headers, int $length, int $timeout = 60): array
{
    $socket = @stream_socket_client("tcp://127.0.0.1:$port", timeout: 2);
    $input = fopen('php://input', 'rb');
    if ($socket === false || $input === false) {
        webConversationsError(503, 'service_unavailable');
    }
    stream_set_timeout($socket, $timeout);
    $request = "POST $resource HTTP/1.0\r\nHost: 127.0.0.1:$port\r\n" . $headers
        . "Content-Type: application/octet-stream\r\nContent-Length: $length\r\n\r\n";
    if (@fwrite($socket, $request) !== strlen($request)) {
        webConversationsError(503, 'service_unavailable');
    }
    $copied = @stream_copy_to_stream($input, $socket, $length);
    fclose($input);
    @stream_socket_shutdown($socket, STREAM_SHUT_WR);
    $response = [];
    $bytes = 0;
    while (($line = fgets($socket, 4097)) !== false && $line !== "\r\n") {
        $bytes += strlen($line);
        if ($bytes > 16384 || !str_ends_with($line, "\r\n")) {
            webConversationsError(503, 'service_unavailable');
        }
        $response[] = rtrim($line, "\r\n");
    }
    if ($line !== "\r\n" || ($copied !== $length && preg_match('~^HTTP/1\.[01] 2~', $response[0] ?? '') === 1)) {
        webConversationsError(503, 'service_unavailable');
    }
    return [$socket, $response];
}

function webConversationsHeaderFields(array $headers): array
{
    $fields = [];
    foreach (array_slice($headers, 1) as $header) {
        $pair = explode(':', $header, 2);
        if (count($pair) === 2) {
            $fields[strtolower($pair[0])] = trim($pair[1]);
        }
    }
    return $fields;
}

/** Entrega o arquivo autorizado, incluindo leituras parciais usadas para avançar o reprodutor de áudio. */
function webConversationsDownload($stream, array $fields, string $query, int $status): never
{
    $length = $fields['content-length'] ?? '';
    $type = $fields['content-type'] ?? '';
    $disposition = $fields['content-disposition'] ?? '';
    if (preg_match('/\A\d{1,16}\z/D', $length) !== 1) {
        webConversationsError(503, 'service_unavailable');
    }
    if ($query === '') {
        if ($type !== 'application/octet-stream'
            || preg_match("~^attachment;[^\r\n]*filename\\*=UTF-8''([^;\r\n]+)$~iD", $disposition, $match) !== 1) {
            webConversationsError(503, 'service_unavailable');
        }
        $parts = explode('/', str_replace('\\', '/', rawurldecode($match[1])));
        $name = end($parts);
        header("Content-Disposition: attachment; filename=\"download\"; filename*=UTF-8''" . rawurlencode($name === '' ? 'download' : $name));
    } else {
        $types = match ($query) {
            'view=audio' => ['audio/webm', 'audio/mp4', 'audio/ogg', 'audio/mpeg', 'audio/wav', 'audio/flac', 'audio/aac'],
            'view=thumbnail' => ['image/png'],
            'view=sticker' => ['image/webp', 'video/webm'],
            default => ['image/png', 'image/jpeg', 'image/webp', 'image/gif'],
        };
        if ($disposition !== 'inline' || !in_array($type, $types, true)) {
            webConversationsError(503, 'service_unavailable');
        }
        header('Content-Disposition: inline');
    }
    if ($query === 'view=audio') {
        header('Accept-Ranges: bytes');
        if ($status === 206) {
            $range = $fields['content-range'] ?? '';
            if (preg_match('/\Abytes ([0-9]{1,16})-([0-9]{1,16})\/([0-9]{1,16})\z/D', $range, $parts) !== 1
                || (int) $parts[1] > (int) $parts[2] || (int) $parts[2] >= (int) $parts[3]
                || (int) $length !== (int) $parts[2] - (int) $parts[1] + 1) {
                webConversationsError(503, 'service_unavailable');
            }
            header("Content-Range: $range");
        }
    }
    http_response_code($status);
    header("Content-Type: $type");
    header("Content-Length: $length");
    fpassthru($stream);
    fclose($stream);
    exit;
}

/** Encaminha operações de conversa e do Codex usando a identidade da sessão autenticada. */
/** Permite que um lançador aberto antes da introdução de /api/tasks chegue ao mesmo handler. */
function handleWebTasksPanelRoute(string $root, string $method, bool $secure): never
{
    header('Content-Type: application/json; charset=UTF-8');
    $resource = $_GET['tasks-api'] ?? null;
    $query = $_GET['tasks-query'] ?? '';
    $override = $_GET['tasks-method'] ?? null;
    if (!is_string($resource) || preg_match(WEB_TASKS_PATH, $resource) !== 1 || !is_string($query)
        || !in_array($method, ['GET', 'POST'], true)
        || ($override !== null && ($method !== 'POST' || !in_array($override, ['PATCH', 'DELETE'], true)))) {
        webConversationsError(400, 'invalid_request');
    }

    handleWebConversations($root, $resource, $override ?? $method, $secure, $query);
}

/** Usa a rota do painel aceita por lançadores HTTPS que ainda não conhecem as rotas do navegador. */
function handleWebBrowserPanelRoute(string $root, string $method, bool $secure): never
{
    header('Content-Type: application/json; charset=UTF-8');
    $conversation = $_GET['conversation'] ?? null;
    $resource = match ($_GET['browser-api'] ?? null) {
        'settings' => '/api/browser/settings',
        'conversation' => is_string($conversation) && preg_match('/\A[A-Za-z0-9_-]{16,64}\z/D', $conversation) === 1
            ? "/api/conversations/$conversation/browser" : null,
        default => null,
    };
    if ($resource === null) {
        webConversationsError(400, 'invalid_request');
    }

    handleWebConversations($root, $resource, $method, $secure, '');
}

function webConversationsEndpoint(string $root): ?array
{
    try {
        $endpointPath = resolveOnmyojiPath($root, 'tmp/web-ui/conversations-endpoint.json');
        $raw = $endpointPath !== null && is_file($endpointPath) ? @file_get_contents($endpointPath, false, null, 0, 4097) : false;
        $endpoint = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 4) : null;
    } catch (RuntimeException) {
        return null;
    }
    $port = $endpoint['port'] ?? null;
    $token = $endpoint['token'] ?? null;
    if (($endpoint['host'] ?? null) !== '127.0.0.1' || !is_int($port) || $port < 1 || $port > 65535
        || !is_string($token) || preg_match('/\A[A-Za-z0-9_-]{43}\z/', $token) !== 1) {
        return null;
    }
    return $endpoint;
}

/** O logout com CSRF verificado continua funcionando mesmo que o Gateway esteja parado. */
function disconnectWebNotifications(string $root, mixed $owner, mixed $device): void
{
    if (!is_string($owner) || !is_string($device) || preg_match('/\A[a-f0-9]{64}\z/D', $owner) !== 1
        || preg_match('/\A[a-f0-9]{32}\z/D', $device) !== 1 || !($endpoint = webConversationsEndpoint($root))) {
        return;
    }
    ['port' => $port, 'token' => $token] = $endpoint;
    $context = stream_context_create(['http' => [
        'method' => 'POST', 'timeout' => 1.0, 'follow_location' => 0,
        'header' => "Content-Type: application/json\r\nAuthorization: Bearer $token\r\nX-Onmyoji-Principal: $owner\r\nConnection: close\r\n",
        'content' => json_encode(['action' => 'disconnect', 'device' => $device], JSON_THROW_ON_ERROR),
    ]]);
    @file_get_contents("http://127.0.0.1:$port/api/conversations/notifications", false, $context, 0, 256);
}

function handleWebConversations(string $root, string $path, string $method, bool $secure, ?string $queryOverride = null): never
{
    $started = hrtime(true);
    header('Content-Type: application/json; charset=UTF-8');
    // A coleção de anexos também é encaminhada por lançadores HTTPS já abertos.
    if ($path === '/api/conversations/draft-transcription/attachments') {
        $path = '/api/conversations/transcribe';
    }
    $usage = $path === '/api/codex/usage';
    $executionSettings = $path === '/api/conversations/execution-settings';
    $notifications = $path === '/api/conversations/notifications';
    $voiceSession = $path === '/api/conversations/voice-session';
    $turnControl = str_ends_with($path, '/stop') || str_ends_with($path, '/resume-queue');
    $codexSettings = $path === '/api/codex/settings';
    $codexLogin = $path === '/api/codex/login';
    $tasks = preg_match(WEB_TASKS_PATH, $path) === 1;
    $dictation = $path === '/api/tasks/dictation';
    $transcription = $path === '/api/conversations/transcribe';
    $files = str_ends_with($path, '/attachments');
    $file = str_contains($path, '/attachments/');
    $message = str_contains($path, '/messages/');
    $queueAction = $message && str_ends_with($path, '/queue');
    $planningAnswer = str_contains($path, '/planning-questions/');
    $resume = $message && (str_ends_with($path, '/resume') || str_ends_with($path, '/read'));
    $fork = preg_match('~\A/api/conversations/[A-Za-z0-9_-]{16,64}/fork/[A-Za-z0-9_-]{16,64}\z~D', $path) === 1;
    $upload = ($files || $dictation || $transcription) && $method === 'POST';
    $collection = $path === '/api/conversations' || $path === '/api/projects' || str_ends_with($path, '/messages') || $files;
    $project = preg_match('~\A/api/projects/[A-Za-z0-9_-]{16,64}\z~D', $path) === 1;
    $browserSettings = $path === '/api/browser/settings';
    $browser = $browserSettings || str_ends_with($path, '/browser');
    $specialists = str_starts_with($path, '/api/specialists');
    $portrait = $specialists && str_ends_with($path, '/profile');
    $methods = match (true) {
        $path === '/api/specialists/settings' => ['GET', 'POST'],
        in_array($path, ['/api/specialists/browse', '/api/specialists/validate', '/api/specialists/refresh'], true) => ['POST'],
        $specialists => ['GET'],
        $executionSettings, $notifications, $voiceSession, $browser, $path === '/api/conversations/learning', $path === '/api/conversations/memory-sessions' => ['GET', 'POST'],
        $turnControl => ['POST'],
        $transcription => ['POST'],
        $path === '/api/tasks' => ['GET', 'POST'],
        $path === '/api/tasks/settings' => ['GET', 'PATCH'],
        $tasks && preg_match('~/(preview|dictation|tags|folders|run|postpone|complete|reopen|resolve)\z~D', $path) === 1 => ['POST'],
        $tasks && str_starts_with($path, '/api/tasks/folders/') => ['DELETE'],
        $tasks => ['GET', 'PATCH'],
        $collection || $codexSettings || $codexLogin || $usage => ['GET', 'POST'],
        $file => ['GET', 'DELETE'],
        $fork || $queueAction || $planningAnswer || $resume || in_array($path, ['/api/projects/workspace/validate', '/api/projects/workspace/browse'], true) => ['POST'],
        $path === '/api/conversations/options', $message => ['GET'],
        $project => ['GET', 'PATCH', 'DELETE'],
        default => ['PATCH', 'DELETE'],
    };
    if (!in_array($method, $methods, true)) {
        header('Allow: ' . implode(', ', $methods));
        webConversationsError(405, 'method_not_allowed');
    }
    $owner = $_SESSION['webAuth']['account'] ?? null;
    $csrf = $_SESSION['csrf'] ?? '';
    $browserVault = false;
    if ($browserSettings && $method === 'POST') {
        require_once __DIR__ . '/keepass-unlock.php';
        $browserVault = (keepassUnlockState($root, 'settings')['mode'] ?? null) === 'real';
    }
    session_write_close();
    if (!is_string($owner) || preg_match('/\A[a-f0-9]{64}\z/', $owner) !== 1) {
        webConversationsError(401, 'unauthorized');
    }

    $query = $queryOverride ?? ($_SERVER['QUERY_STRING'] ?? '');
    $goal = str_ends_with($path, '/messages') && $query === 'goal=1';
    $conversationPage = $path === '/api/conversations' || (str_ends_with($path, '/messages') && !$goal);
    $validatesModel = ($method === 'POST' && ($conversationPage || $goal || $path === '/api/projects'))
        || ($method === 'PATCH' && ($project || preg_match('~\A/api/conversations/[A-Za-z0-9_-]{16,64}\z~D', $path) === 1));
    $modelOptions = $path === '/api/conversations/options' && in_array($query, ['', 'refresh=1'], true);
    $timedConversation = $conversationPage || $modelOptions;
    $proxyRequestId = $_SERVER['HTTP_X_ONMYOJI_REQUEST_ID'] ?? '';
    $requestId = $timedConversation && preg_match('/\A[a-f0-9]{24}\z/D', $proxyRequestId) === 1 ? $proxyRequestId : '';
    $trace = static function (string $reason = '', array $gatewayHeaders = []) use ($started, $requestId): void {
        if ($requestId === '') {
            return;
        }
        $gatewayTiming = webConversationsHeaderFields($gatewayHeaders)['server-timing'] ?? '';
        $timing = 'php;dur=' . (int) round((hrtime(true) - $started) / 1000000);
        if (preg_match('/\Agateway;dur=[0-9]{1,8}\z/D', $gatewayTiming)) {
            $timing .= ', ' . $gatewayTiming;
        }
        header('Server-Timing: ' . $timing);
        if ($reason !== '') {
            header('X-Onmyoji-Upstream: ' . $reason);
        }
    };
    $itemQuery = $method === 'GET' && (
        ($specialists && $path !== '/api/specialists/settings' && preg_match('/\Aproject_id=[A-Za-z0-9_-]{16,64}\z/D', $query) === 1)
        || ($portrait && preg_match('/\A(?:project_id=[A-Za-z0-9_-]{16,64}&)?v=[a-zA-Z0-9_-]{1,128}\z/D', $query) === 1)
        || ($file && in_array($query, ['view=image', 'view=thumbnail', 'view=audio', 'view=sticker'], true))
        || ($message && preg_match('/\A(?:(?:export=1&)?activity_before=[1-9][0-9]{0,15}|change=[A-Za-z0-9_-]{16,64})\z/D', $query) === 1)
        || ($path === '/api/conversations/options' && (in_array($query, ['refresh=1', 'attachments=1'], true)
            || preg_match('/\Aextensions=1(?:&refresh=1)?(?:&project=[A-Za-z0-9_-]{16,64})?\z/D', $query) === 1))
        || ($path === '/api/conversations/learning' && preg_match('/\A(?:conversation|project)=[A-Za-z0-9_-]{16,64}\z/D', $query) === 1)
        || ($path === '/api/conversations/memory-sessions' && preg_match('/\A(?:id|conversation|project)=[A-Za-z0-9_-]{16,64}\z/D', $query) === 1)
        || ($usage && $query === 'details=1')
        || ($codexSettings && $query === 'diagnostics=1')
        || $path === '/api/tasks'
    );
    if ($query !== '' && ((!$upload && !$goal && $method !== 'GET') || (!$collection && !$itemQuery && !$dictation) || strlen($query) > 4096
        || preg_match("~\\A[A-Za-z0-9._!$&'()*+,/:;=?@%\\~-]+\\z~D", $query) !== 1
        || preg_match('/%(?![A-Fa-f0-9]{2})/', $query) === 1)) {
        webConversationsError(400, 'invalid_request');
    }
    $content = null;
    if ($method !== 'GET') {
        $expectedOrigin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $origin = $_SERVER['HTTP_ORIGIN'] ?? $expectedOrigin;
        $providedCsrf = $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '';
        if ($origin !== $expectedOrigin || !is_string($csrf) || $csrf === '' || !hash_equals($csrf, $providedCsrf)) {
            webConversationsError(403, 'invalid_session');
        }
        $type = strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0]));
        if ($upload) {
            if ($type !== 'application/octet-stream' || preg_match('/\A\d{1,10}\z/D', $_SERVER['CONTENT_LENGTH'] ?? '') !== 1) {
                webConversationsError(400, 'invalid_request');
            }
        } elseif (($file || $tasks) && $method === 'DELETE') {
            if ((int) ($_SERVER['CONTENT_LENGTH'] ?? 0) !== 0) {
                webConversationsError(400, 'invalid_request');
            }
        } else {
            if ($type !== 'application/json') {
                webConversationsError(400, 'invalid_request');
            }
            $content = file_get_contents('php://input', false, null, 0, WEB_CONVERSATIONS_MAX_REQUEST + 1);
            if ($content === false) {
                webConversationsError(400, 'invalid_request');
            }
            if (strlen($content) > WEB_CONVERSATIONS_MAX_REQUEST) {
                webConversationsError(413, 'request_too_large');
            }
        }
    }

    if ($method === 'POST' && $content !== null && str_ends_with($path, '/messages') && !$goal) {
        $fields = json_decode($content, true, 32);
        if (is_array($fields) && array_key_exists('read_message_id', $fields)) {
            if ($query !== '' || count($fields) !== 1 || !is_string($fields['read_message_id'])
                || preg_match('/\A[A-Za-z0-9_-]{16,64}\z/D', $fields['read_message_id']) !== 1) {
                webConversationsError(400, 'invalid_request');
            }
            // A coleção é aceita mesmo por proxies que ainda bloqueiam novas ações em mensagens.
            $path .= '/' . $fields['read_message_id'] . '/read';
            $content = '{}';
        } elseif (is_array($fields) && (array_key_exists('resume_message_id', $fields) || array_key_exists('resume_token', $fields))) {
            if ($query !== '' || count($fields) !== 2
                || !is_string($fields['resume_message_id'] ?? null)
                || preg_match('/\A[A-Za-z0-9_-]{16,64}\z/D', $fields['resume_message_id']) !== 1
                || !is_string($fields['resume_token'] ?? null)
                || preg_match('/\A[A-Za-z0-9_-]{16,64}\z/D', $fields['resume_token']) !== 1) {
                webConversationsError(400, 'invalid_request');
            }
            // A coleção passa também por proxies do painel que ainda bloqueiam /resume.
            $path .= '/' . $fields['resume_message_id'] . '/resume';
            $content = json_encode(['resume_token' => $fields['resume_token']], JSON_THROW_ON_ERROR);
            $resume = true;
        }
    }
    $specialistAdmin = in_array($path, ['/api/specialists/settings', '/api/specialists/browse',
        '/api/specialists/validate', '/api/specialists/refresh'], true);
    if (!$specialistAdmin && !$usage && !$executionSettings && !$codexSettings && !$codexLogin && !$tasks && !$browserSettings
        && !in_array($path, ['/api/conversations/learning', '/api/conversations/memory-sessions'], true) && !webConversationsConfigured($root)) {
        $trace('gateway_unconfigured');
        webConversationsError(503, 'service_unavailable');
    }
    $endpoint = webConversationsEndpoint($root);
    if (!$endpoint) {
        $trace('gateway_endpoint_missing');
        webConversationsError(503, 'service_unavailable');
    }
    ['port' => $port, 'token' => $token] = $endpoint;

    $options = [
        'method' => $method,
        'header' => "Accept: application/json\r\nAuthorization: Bearer $token\r\nX-Onmyoji-Principal: $owner\r\nConnection: close\r\n",
        'timeout' => match (true) {
            $validatesModel => 65.0, // Inclui a espera de até 60 s pelo catálogo no Gateway.
            $browserSettings => 36.0,
            $specialists, $executionSettings, $notifications, $turnControl => 10.0,
            $browser => 8.0,
            $codexSettings, $usage && $method === 'POST' => 85.0,
            $file && $method === 'GET', $fork, $resume => 60.0,
            $goal, $path === '/api/conversations/options' && str_starts_with($query, 'extensions=1') => 12.0,
            $conversationPage => 5.0,
            default => 2.0,
        },
        'ignore_errors' => true,
        'follow_location' => 0,
    ];
    if ($requestId !== '') {
        $options['header'] .= "X-Onmyoji-Request-Id: $requestId\r\n";
    }
    if ($browserVault) {
        $options['header'] .= "X-Onmyoji-Browser-Vault: real\r\n";
    }
    if ($notifications) {
        $pushHost = parse_url('https://' . ($_SERVER['HTTP_HOST'] ?? ''), PHP_URL_HOST);
        if (is_string($pushHost) && preg_match('/\A[a-zA-Z0-9.\[\]:-]{1,253}\z/D', $pushHost)) {
            $options['header'] .= "X-Onmyoji-Push-Host: $pushHost\r\n";
        }
    }
    if ($content !== null) {
        $options['header'] .= "Content-Type: application/json\r\n";
        $options['content'] = $content;
    }
    $resource = $path . ($query === '' ? '' : '?' . $query);
    if ($file && $query === 'view=audio' && isset($_SERVER['HTTP_RANGE'])) {
        $range = $_SERVER['HTTP_RANGE'];
        if (strlen($range) > 256 || preg_match('/\A[\x20-\x7e]+\z/D', $range) !== 1) {
            webConversationsError(400, 'invalid_request');
        }
        $options['header'] .= "Range: $range\r\n";
    }
    $upstreamStarted = hrtime(true);
    if ($upload) {
        $length = (int) $_SERVER['CONTENT_LENGTH'];
        $limit = $dictation ? 5 * 1024 * 1024 : ($endpoint['max_attachment_bytes'] ?? null);
        if (!is_int($limit) || $limit <= 0) {
            webConversationsError(503, 'service_unavailable');
        }
        if ($length > $limit) {
            webConversationsError(413, 'attachment_too_large');
        }
        [$stream, $responseHeaders] = webConversationsUpload($port, $resource, $options['header'], $length, $transcription ? 330 : 60);
    } else {
        $stream = @fopen("http://127.0.0.1:$port$resource", 'rb', false, stream_context_create(['http' => $options]));
        $responseHeaders = $stream === false ? [] : stream_get_meta_data($stream)['wrapper_data'];
    }
    if ($stream === false || preg_match('/\AHTTP\/1\.[01] ([0-9]{3})\b/', $responseHeaders[0] ?? '', $statusMatch) !== 1) {
        if ($timedConversation && (hrtime(true) - $upstreamStarted) / 1000000000 >= $options['timeout'] * 0.95) {
            $trace('gateway_timeout');
            webConversationsError(504, 'gateway_timeout');
        }
        $trace('gateway_connect');
        webConversationsError(503, 'service_unavailable');
    }
    $status = (int) $statusMatch[1];
    if ($portrait && $status === 200) {
        webConversationsDownload($stream, webConversationsHeaderFields($responseHeaders), 'view=thumbnail', $status);
    }
    if ($file && $method === 'GET') {
        $fields = webConversationsHeaderFields($responseHeaders);
        if ($status === 200 || ($status === 206 && $query === 'view=audio')) {
            webConversationsDownload($stream, $fields, $query, $status);
        }
        if ($status === 416 && $query === 'view=audio') {
            $range = $fields['content-range'] ?? '';
            if (preg_match('/\Abytes \*\/[0-9]{1,16}\z/D', $range) !== 1) {
                webConversationsError(503, 'service_unavailable');
            }
            header('Accept-Ranges: bytes');
            header("Content-Range: $range");
        }
    }
    $reply = stream_get_contents($stream, WEB_CONVERSATIONS_MAX_REPLY + 1);
    $timedOut = stream_get_meta_data($stream)['timed_out'];
    fclose($stream);
    if ($timedConversation && $timedOut) {
        $trace('gateway_timeout', $responseHeaders);
        webConversationsError(504, 'gateway_timeout');
    }
    if (!is_string($reply) || strlen($reply) > WEB_CONVERSATIONS_MAX_REPLY
        || (!in_array($status, [200, 201, 202, 400, 404, 409, 413, 415, 416, 429, 503], true)
            && !($browser && in_array($status, [401, 403, 405], true)))
        || !is_array(json_decode($reply, true))) {
        $trace('gateway_reply', $responseHeaders);
        webConversationsError(503, 'service_unavailable');
    }
    $trace('', $responseHeaders);
    if ($voiceSession && $method === 'GET' && $status === 200) {
        // O CSRF é da sessão autenticada do painel e não é encaminhado ao Gateway.
        $reply = json_encode(['csrf' => $csrf] + json_decode($reply, true), JSON_THROW_ON_ERROR);
    }
    http_response_code($status);
    echo $reply;
    exit;
}
