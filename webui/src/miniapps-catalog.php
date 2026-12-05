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
    if ($action === 'set-external' && $reason === 'release_changed') {
        throw new RuntimeException('A versão ativa mudou. Recarregue o catálogo e confira a publicação antes de ativar o link.', 409);
    }
    if (in_array($action, ['open', 'inspect'], true) && in_array($reason, ['app_not_found', 'app_unpublished'], true)) {
        throw new RuntimeException('Mini App indisponível.', 404);
    }
    throw new RuntimeException('O serviço Mini Apps está indisponível ou recusou a operação.', 503);
}

/** Valida a URL de acesso antes de apresentá-la em um enlace da sessão administrativa. */
function webMiniAppsExternalUrl(mixed $url, string $slug): ?string
{
    $pattern = '~\Ahttps://[a-z0-9.-]+(?::[0-9]{1,5})?/a/catalog/' . preg_quote($slug, '~') . '/\z~Di';
    return is_string($url) && preg_match($pattern, $url) === 1 ? $url : null;
}

function webMiniAppsToggleExternal(string $root, array $fields): string
{
    $slug = $fields['slug'] ?? null;
    $exposure = $fields['exposure'] ?? null;
    $release = $fields['revision'] ?? null;
    if (!webMiniAppSlug($slug) || !in_array($exposure, ['enable', 'disable'], true)
        || !is_string($release) || preg_match('/\A[a-f0-9]{32}\z/D', $release) !== 1
        || ($exposure === 'enable' && ($fields['confirm'] ?? null) !== '1')) {
        throw new RuntimeException('Confirme a publicação externa para continuar.', 400);
    }
    $enabled = $exposure === 'enable';
    webMiniAppsCall($root, 'set-external', [
        'slug' => $slug, 'enabled' => $enabled, 'confirm' => true, 'expected_release' => $release,
    ]);
    return $enabled ? 'Publicação externa ativada.' : 'Publicação externa desativada.';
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
