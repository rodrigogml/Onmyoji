<?php

declare(strict_types=1);

$path = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2)[0];
$remote = $_SERVER['REMOTE_ADDR'] ?? '';
$localHost = preg_match('/\A(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?\z/i', $_SERVER['HTTP_HOST'] ?? '') === 1;
$loopback = in_array($remote, ['127.0.0.1', '::1'], true);
if ($path === '/.onmyoji-panel-ready' && $loopback && $localHost && $_SERVER['REQUEST_METHOD'] === 'GET') {
    header('Content-Type: text/plain; charset=UTF-8');
    header('Cache-Control: no-store');
    echo getenv('ONMYOJI_WEBUI_READY_TOKEN', true);
    return true;
}

$proxy = getenv('ONMYOJI_WEBUI_PROXY_TOKEN', true);
$proxyRequest = $_SERVER['HTTP_X_ONMYOJI_PROXY_TOKEN'] ?? '';
if (($proxy !== false && $proxy !== '')
    ? ($remote !== '127.0.0.1' || !hash_equals($proxy, $proxyRequest))
    : (!$loopback || !$localHost || $proxyRequest !== '' || isset($_SERVER['HTTP_X_ONMYOJI_CLIENT']))
) {
    http_response_code(403);
    return true;
}

$codexApi = preg_match('~\A/api/codex/[a-z0-9]+(?:-[a-z0-9]+)*\z~D', $path) === 1;
if (in_array($path, ['/', '/index.php'], true) || $codexApi || str_starts_with($path, '/api/conversations')) {
    require __DIR__ . '/public/index.php';
    return true;
}
if (preg_match('/\A\/assets\/[a-z0-9][a-z0-9_-]*\.(?:css|js)\z/D', $path) === 1) {
    $asset = __DIR__ . DIRECTORY_SEPARATOR . 'public' . DIRECTORY_SEPARATOR . 'assets' . DIRECTORY_SEPARATOR . basename($path);
    if (realpath($asset) === $asset && is_file($asset)) {
        return false;
    }
}

http_response_code(404);
return true;
