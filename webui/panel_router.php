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
if (in_array($path, ['/', '/index.php', '/api/applications/android', '/api/applications/instance/apk',
    '/api/applications/instance/manifest'], true) || $appLaunch || $codexApi || str_starts_with($path, '/api/conversations')
    || str_starts_with($path, '/api/specialists')
    || str_starts_with($path, '/api/projects') || str_starts_with($path, '/api/tasks') || $path === '/api/browser/settings') {
    require __DIR__ . '/public/index.php';
    return true;
}

$pwaType = match ($path) {
    '/manifest.webmanifest' => 'application/manifest+json; charset=UTF-8',
    '/service-worker.js' => 'text/javascript; charset=UTF-8',
    '/offline.html' => 'text/html; charset=UTF-8',
    '/assets/pwa-icon-180.png', '/assets/pwa-icon-192.png',
    '/assets/pwa-icon-512.png', '/assets/pwa-icon-maskable-512.png', '/assets/pwa-startup.png' => 'image/png',
    default => null,
};
if ($pwaType !== null) {
    $method = $_SERVER['REQUEST_METHOD'];
    if ($method !== 'GET' && $method !== 'HEAD') {
        header('Allow: GET, HEAD');
        http_response_code(405);
        return true;
    }
    $startup = $path === '/assets/pwa-startup.png';
    $file = $path === '/offline.html'
        ? __DIR__ . DIRECTORY_SEPARATOR . 'src' . DIRECTORY_SEPARATOR . 'offline-view.php'
        : __DIR__ . DIRECTORY_SEPARATOR . 'public' . str_replace('/', DIRECTORY_SEPARATOR, $path);
    if (!$startup && (realpath($file) !== $file || !is_file($file))) {
        http_response_code(404);
        return true;
    }
    require_once __DIR__ . '/src/skin.php';
    require_once __DIR__ . '/src/skin-pwa.php';
    $root = dirname(__DIR__);
    $skin = skinLoad($root);
    if ($startup) {
        $size = skinPwaStartupDimensions($_GET['device'] ?? null, $_GET['orientation'] ?? null);
        if ($size === null || !skinPwaGdAvailable()
            || ($method === 'GET' && ($png = skinPwaRenderStartup($skin, ...$size)) === null)) {
            http_response_code(404);
            return true;
        }
    }
    header('Content-Type: ' . $pwaType);
    header('Cache-Control: no-cache');
    if (in_array($path, ['/service-worker.js', '/manifest.webmanifest', '/offline.html'], true)) {
        header('Cache-Control: no-store');
        header('CDN-Cache-Control: no-store');
    }
    header('X-Content-Type-Options: nosniff');
    if ($startup) {
        if ($method === 'GET') {
            header('Content-Length: ' . strlen($png));
            echo $png;
        }
        return true;
    }
    if (in_array($path, ['/manifest.webmanifest', '/offline.html', '/service-worker.js'], true)) {
        require_once __DIR__ . '/src/instance.php';
        $instanceName = readInstance($root)['name'];
        if ($path === '/offline.html' || $path === '/service-worker.js') {
            $offlineRevision = skinPwaOfflineRevision($skin, $instanceName);
        }
        if ($path === '/offline.html') {
            header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
            header('X-Onmyoji-Offline-Revision: ' . $offlineRevision);
        }
        if ($method === 'GET') {
            if ($path === '/manifest.webmanifest') {
                $manifest = json_decode(file_get_contents($file), true, 16, JSON_THROW_ON_ERROR);
                echo json_encode(skinPwaManifest($manifest, $skin, $instanceName),
                    JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
            } elseif ($path === '/service-worker.js') {
                echo 'const offlineRevision = "' . $offlineRevision . '";' . "\n";
                readfile($file);
            } else {
                require $file;
            }
        }
        return true;
    }
    $png = $method === 'GET' ? skinPwaRenderIcon($skin, basename($path)) : null;
    if ($png !== null) {
        header('Content-Length: ' . strlen($png));
        echo $png;
        return true;
    }
    if ($method === 'GET' || !skinPwaCustomIcon($skin, basename($path))) {
        header('Content-Length: ' . filesize($file));
    }
    if ($method === 'GET') {
        readfile($file);
    }
    return true;
}

if (preg_match('~\A/assets/brand/([a-f0-9]{64})\.(css|png)\z~D', $path, $brand) === 1) {
    require_once __DIR__ . '/src/auth.php';
    $method = $_SERVER['REQUEST_METHOD'];
    if (!in_array($method, ['GET', 'HEAD'], true)) {
        header('Allow: GET, HEAD');
        http_response_code(405);
        return true;
    }
    try {
        $directory = webAuthDirectory(dirname(__DIR__), ['state', 'web-ui', 'public-skin'], false);
        $file = $directory === null ? null : $directory . DIRECTORY_SEPARATOR . basename($path);
        $bytes = $file !== null && is_file($file) && !is_link($file)
            ? @file_get_contents($file, false, null, 0, 12582913) : false;
    } catch (RuntimeException) {
        $bytes = false;
    }
    if ($bytes === false || strlen($bytes) > 12582912 || hash('sha256', $bytes) !== $brand[1]) {
        header('Cache-Control: no-store');
        http_response_code(404);
        return true;
    }
    header('Cache-Control: public, max-age=31536000, immutable');
    header('X-Onmyoji-Asset-Revision: ' . $brand[1]);
    header('Content-Type: ' . ($brand[2] === 'css' ? 'text/css; charset=UTF-8' : 'image/png'));
    header('X-Content-Type-Options: nosniff');
    header('Content-Length: ' . strlen($bytes));
    if ($method === 'GET') {
        echo $bytes;
    }
    return true;
}

if (preg_match('/\A\/assets\/(?:[a-z0-9][a-z0-9_-]*\.(?:css|js)|chat-diagram\.html)\z/D', $path) === 1) {
    $asset = __DIR__ . DIRECTORY_SEPARATOR . 'public' . DIRECTORY_SEPARATOR . 'assets' . DIRECTORY_SEPARATOR . basename($path);
    if (realpath($asset) === $asset && is_file($asset)) {
        return false;
    }
}

http_response_code(404);
return true;
