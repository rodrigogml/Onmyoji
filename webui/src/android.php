<?php

declare(strict_types=1);

require_once __DIR__ . '/applications.php';
require_once __DIR__ . '/android-skin.php';
require_once __DIR__ . '/python-operation.php';

const ANDROID_BACKUP_LIMIT = 65536;
const ANDROID_PROOF_PREFIX = '/.well-known/onmyoji-host-proof/';

function androidProofNonce(mixed $value): bool
{
    return is_string($value) && preg_match('/\A[a-f0-9]{48}\z/', $value);
}

function androidBackupValid(mixed $value): bool
{
    return is_string($value) && $value !== '' && strlen($value) <= ANDROID_BACKUP_LIMIT
        && base64_decode($value, true) !== false;
}

function androidActionValid(#[SensitiveParameter] array $input): bool
{
    $action = $input['action'] ?? null;
    $fields = match ($action) {
        'save' => ['origin', 'policy'],
        'probe' => [],
        'confirm' => ['nonce'],
        'prepare' => ['acceptLicenses'],
        'build' => ['bump', 'notes', 'store'],
        'publish', 'rollback' => ['versionCode'],
        'backup' => ['password'],
        'restore' => ['password', 'backup'],
        default => null,
    };
    if ($fields === null || array_diff(array_keys($input), ['action', ...$fields])) {
        return false;
    }
    return match ($action) {
        'save' => androidOrigin($input['origin'] ?? null)
            && in_array($input['policy'] ?? null, ['manual', 'prepare', 'publish'], true),
        'probe' => true,
        'confirm' => androidProofNonce($input['nonce'] ?? null),
        'prepare' => ($input['acceptLicenses'] ?? null) === true,
        'build' => in_array($input['bump'] ?? null, ['patch', 'minor', 'major'], true)
            && is_string($input['notes'] ?? null) && strlen($input['notes']) <= 8192
            && (!array_key_exists('store', $input) || is_bool($input['store'])),
        'publish', 'rollback' => is_int($input['versionCode'] ?? null) && $input['versionCode'] > 0,
        'backup', 'restore' => is_string($input['password'] ?? null)
            && preg_match('/\A[^\x00\r\n]{12,256}\z/u', $input['password'])
            && ($action === 'backup' || androidBackupValid($input['backup'] ?? null)),
    };
}

function handleAndroidApi(string $root, string $method, bool $secure): never
{
    if (($_GET['view'] ?? null) === 'bundle') {
        session_write_close();
        downloadAndroidPackage($root, ANDROID_BUNDLE_URL);
    }
    if (array_diff(array_keys($_GET), ['section', 'api'])) {
        portalJson(['ok' => false, 'message' => 'Consulta inválida.'], 400);
    }
    if ($method === 'GET') {
        $input = ['action' => 'status'];
    } elseif ($method === 'POST') {
        $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $csrf = $_SESSION['csrf'] ?? '';
        if ($csrf === '' || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')
            || ($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin) {
            portalJson(['ok' => false, 'message' => 'Sessão inválida. Recarregue a página.'], 403);
        }
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            portalJson(['ok' => false, 'message' => 'Envie a operação em JSON.'], 415);
        }
        $raw = file_get_contents('php://input', false, null, 0, 98305);
        $input = is_string($raw) && strlen($raw) <= 98304 ? json_decode($raw, true, 4) : null;
        if (!is_array($input) || !androidActionValid($input)) {
            portalJson(['ok' => false, 'message' => 'Confira os campos da operação Android.'], 400);
        }
    } else {
        header('Allow: GET, POST');
        portalJson(['ok' => false, 'message' => 'Método inválido.'], 405);
    }
    session_write_close();
    try {
        $instance = readInstance($root);
        $input['skin'] = androidSkin($root, $instance);
        $data = webPythonOperation($root, $instance, 'android-app/instance.py', 'do aplicativo Android',
            $input['action'], 30, $input, ['password', 'backup'], maxInputBytes: 131072,
            maxOutputBytes: 1048576, script: true);
        if ($input['action'] === 'probe') {
            $suffix = ANDROID_PROOF_PREFIX . ($data['nonce'] ?? '');
            if (!androidProofNonce($data['nonce'] ?? null) || !is_string($data['url'] ?? null)
                || !str_ends_with($data['url'], $suffix) || !androidOrigin(substr($data['url'], 0, -strlen($suffix)))
                || !is_numeric($data['expires_at'] ?? null) || $data['expires_at'] <= time()) {
                throw new RuntimeException('O link de validação está inválido ou expirou.');
            }
            portalJson(array_intersect_key($data, array_flip(['ok', 'url', 'nonce', 'expires_at'])));
        }
        if ($input['action'] === 'backup') {
            if (!androidBackupValid($data['backup'] ?? null)) {
                throw new RuntimeException('Não foi possível gerar a cópia de segurança.');
            }
            header('Content-Type: application/octet-stream');
            header('Content-Disposition: attachment; filename="android-identity.backup"');
            header('Content-Length: ' . strlen($data['backup']));
            exit($data['backup']);
        }
        unset($data['password'], $data['backup']);
        portalJson($data);
    } catch (WebPythonOperationException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], 409);
    } catch (RuntimeException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], 503);
    }
}
