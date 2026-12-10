<?php

declare(strict_types=1);

const WEB_MINI_APP_SLUG = '[a-z0-9]+(?:-[a-z0-9]+)*';

function webMiniAppSlug(mixed $value): bool
{
    return is_string($value) && strlen($value) <= 63 && preg_match('~\A' . WEB_MINI_APP_SLUG . '\z~D', $value) === 1;
}

/** A Web UI apresenta apenas o catálogo e os controles autorizados pelo supervisor. */
function webMiniAppsCall(string $root, string $action, array $params = []): array
{
    $endpoint = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
    if ($endpoint === null || !is_file($endpoint)) {
        throw new RuntimeException('Inicie o Daemon e o serviço Mini Apps para abrir o catálogo.', 503);
    }
    $response = webDaemonRpc($endpoint, 'mini-apps.catalog.' . $action, $params);
    if (($response['ok'] ?? null) === true && is_array($response['result'] ?? null)) {
        return $response['result'];
    }

    $reason = $response['error_code'] ?? '';
    if (in_array($action, ['open', 'inspect'], true) && in_array($reason, ['app_not_found', 'app_unpublished'], true)) {
        throw new RuntimeException('Mini App indisponível.', 404);
    }
    throw new RuntimeException('O serviço Mini Apps está indisponível ou recusou a operação.', 503);
}

/** Oferece destinos que já têm uma publicação ativa. */
function webPublishedMiniApps(string $root): array
{
    try {
        $apps = webMiniAppsCall($root, 'list')['apps'] ?? [];
    } catch (RuntimeException) {
        return [];
    }
    if (!is_array($apps)) {
        return [];
    }
    $published = [];
    foreach ($apps as $app) {
        if (is_array($app) && ($app['state'] ?? null) === 'published' && webMiniAppSlug($app['slug'] ?? null)
            && is_string($app['title'] ?? null)) {
            $published[$app['slug']] = $app['title'];
        }
    }
    return $published;
}

function webMiniAppLaunch(string $root, string $slug, string $method): never
{
    if (!in_array($method, ['GET', 'HEAD'], true)) {
        header('Allow: GET, HEAD');
        http_response_code(405);
        exit;
    }
    header("Content-Security-Policy: default-src 'none'; frame-src 'self'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
    $error = null;
    $app = null;
    $path = '';
    $title = 'Mini Apps';
    try {
        if ($method === 'GET') {
            $app = webMiniAppsCall($root, 'open', ['slug' => $slug]);
        } else {
            $app = webMiniAppsCall($root, 'inspect', ['slug' => $slug]);
            if (($app['state'] ?? null) !== 'published') {
                throw new RuntimeException('Mini App indisponível.', 404);
            }
            exit;
        }
        $path = $app['path'] ?? '';
        $expected = '~\A/apps/' . preg_quote($slug, '~') . '/_/[a-f0-9]{64}/\z~D';
        if (!is_string($path) || preg_match($expected, $path) !== 1) {
            throw new RuntimeException('Não foi possível abrir o Mini App.', 503);
        }
        $title = is_string($app['title'] ?? null) ? $app['title'] : $slug;
    } catch (RuntimeException $problem) {
        $error = $problem->getMessage();
        http_response_code($problem->getCode() === 404 ? 404 : 503);
    }
    if ($method === 'GET') {
        require __DIR__ . '/miniapps-launch.php';
    }
    exit;
}
