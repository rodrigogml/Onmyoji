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
$appLaunch = preg_match('~\A/apps/(?=[^/]{1,63}/?\z)[a-z0-9]+(?:-[a-z0-9]+)*/?\z~D', $path) === 1;
if (in_array($path, ['/', '/index.php'], true) || $appLaunch || $codexApi || str_starts_with($path, '/api/conversations')
    || str_starts_with($path, '/api/projects')) {
    require __DIR__ . '/public/index.php';
    return true;
}

$pwaType = match ($path) {
    '/manifest.webmanifest' => 'application/manifest+json; charset=UTF-8',
    '/service-worker.js' => 'text/javascript; charset=UTF-8',
    '/offline.html' => 'text/html; charset=UTF-8',
    '/assets/pwa-icon-180.png', '/assets/pwa-icon-192.png',
    '/assets/pwa-icon-512.png', '/assets/pwa-icon-maskable-512.png' => 'image/png',
    default => null,
};
if ($pwaType !== null) {
    $method = $_SERVER['REQUEST_METHOD'];
    if ($method !== 'GET' && $method !== 'HEAD') {
        header('Allow: GET, HEAD');
        http_response_code(405);
        return true;
    }
    $file = $path === '/offline.html'
        ? __DIR__ . DIRECTORY_SEPARATOR . 'src' . DIRECTORY_SEPARATOR . 'offline-view.php'
        : __DIR__ . DIRECTORY_SEPARATOR . 'public' . str_replace('/', DIRECTORY_SEPARATOR, $path);
    if (realpath($file) !== $file || !is_file($file)) {
        http_response_code(404);
        return true;
    }
    header('Content-Type: ' . $pwaType);
    header('Cache-Control: no-cache');
    header('X-Content-Type-Options: nosniff');
    if ($path === '/offline.html') {
        header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
    }
    if ($path === '/manifest.webmanifest' || $path === '/offline.html') {
        if ($method === 'GET') {
            require_once __DIR__ . '/src/instance.php';
            $instanceName = readInstance(dirname(__DIR__))['name'];
            if ($path === '/manifest.webmanifest') {
                $manifest = json_decode(file_get_contents($file), true, 16, JSON_THROW_ON_ERROR);
                $manifest['name'] = $manifest['short_name'] = $instanceName;
                echo json_encode($manifest, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
            } else {
                require $file;
            }
        }
        return true;
    }
    header('Content-Length: ' . filesize($file));
    if ($method === 'GET') {
        readfile($file);
    }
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
