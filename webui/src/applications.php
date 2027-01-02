<?php

declare(strict_types=1);

const ANDROID_BUNDLE_URL = '/?section=android&api=android&view=bundle';

function androidDirectory(string $root, array $parts): ?string
{
    $directory = realpath($root);
    if ($directory === false) {
        return null;
    }
    foreach ($parts as $part) {
        $directory .= DIRECTORY_SEPARATOR . $part;
        if (is_link($directory) || !is_dir($directory) || realpath($directory) !== $directory) {
            return null;
        }
    }
    return $directory;
}

function androidVersion(mixed $version): bool
{
    return is_string($version) && preg_match('/\A(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}\z/', $version) === 1;
}

function androidOrigin(mixed $origin): bool
{
    return is_string($origin) && preg_match('~\Ahttps://(?:[a-z0-9.-]+|\[[0-9a-f:]+\])(?::[0-9]{1,5})?\z~i', $origin)
        && filter_var($origin, FILTER_VALIDATE_URL);
}

function androidPublicManifest(array $info): string
{
    $keys = ['version', 'versionCode', 'applicationId', 'bytes', 'sha256', 'certificateSha256', 'file',
        'notes', 'setupVersion', 'baseVersion', 'origin', 'name', 'publishedAt'];
    $data = array_intersect_key($info, array_flip($keys));
    if (isset($info['bundle'])) {
        $data['bundle'] = array_intersect_key($info['bundle'], array_flip(['file', 'sha256', 'bytes']));
    }
    return json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
}

function androidArtifact(array $info): bool
{
    return is_int($info['bytes'] ?? null) && $info['bytes'] > 0
        && is_string($info['sha256'] ?? null) && preg_match('/\A[a-f0-9]{64}\z/', $info['sha256']);
}

// A publicação local permanece disponível quando a base muda e até a próxima publicação da instância.
function openAndroidPackage(string $root, string $setupVersion, bool $instance = false, bool $bundle = false): ?array
{
    $directory = androidDirectory($root, $instance ? ['state', 'android'] : ['android-app', 'distribution']);
    if ($directory === null) {
        return null;
    }
    $manifest = $directory . DIRECTORY_SEPARATOR . ($instance ? 'published.json' : 'manifest.json');
    if (is_link($manifest) || !is_file($manifest) || realpath($manifest) !== $manifest) {
        return null;
    }
    $limit = $instance ? 32768 : 4096;
    $text = @file_get_contents($manifest, false, null, 0, $limit + 1);
    if ($text === false || strlen($text) > $limit) {
        return null;
    }
    $info = json_decode($text, true, 4);
    if (!is_array($info) || !androidArtifact($info) || !androidVersion($info['version'] ?? null)
        || !is_string($info['setupVersion'] ?? null)
        || !preg_match('/\A[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]+\z/', $info['setupVersion'])
        || (!$instance && $setupVersion !== '' && $setupVersion !== $info['setupVersion'])
        || !is_int($info['versionCode'] ?? null) || $info['versionCode'] <= 0
        || !is_string($info['certificateSha256'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $info['certificateSha256'])) {
        return null;
    }
    $prefix = 'Onmyoji';
    if ($instance) {
        if (!androidVersion($info['baseVersion'] ?? null) || !is_string($info['name'] ?? null)
            || trim($info['name']) === '' || !is_string($info['notes'] ?? null)
            || !is_int($info['publishedAt'] ?? null) || $info['publishedAt'] <= 0
            || !is_string($info['applicationId'] ?? null)
            || !preg_match('/\A[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+\z/', $info['applicationId'])
            || !androidOrigin($info['origin'] ?? null)
            || !is_string($info['file'] ?? null)
            || !preg_match('/\A([A-Za-z0-9_-]+)-[0-9.]+\.apk\z/', $info['file'], $matches)) {
            return null;
        }
        $prefix = $matches[1];
        $directory = androidDirectory($directory, ['releases', (string) $info['versionCode']]);
        if ($directory === null) {
            return null;
        }
    }
    // Reconstrua o nome. Nunca abra um caminho recebido no manifesto ou na requisição.
    $stem = $prefix . '-' . $info['version'];
    if (($info['file'] ?? null) !== $stem . '.apk'
        || (isset($info['bundle']) && (!is_array($info['bundle']) || !androidArtifact($info['bundle'])
            || ($info['bundle']['file'] ?? null) !== $stem . '.aab'))) {
        return null;
    }
    $artifact = $bundle ? ($info['bundle'] ?? null) : $info;
    if ($artifact === null) {
        return null;
    }
    $filename = $stem . ($bundle ? '.aab' : '.apk');
    $path = $directory . DIRECTORY_SEPARATOR . $filename;
    if (is_link($path) || !is_file($path) || realpath($path) !== $path) {
        return null;
    }
    $stream = @fopen($path, 'rb');
    if ($stream === false) {
        return null;
    }
    $hash = hash_init('sha256');
    if ((fstat($stream)['size'] ?? 0) !== $artifact['bytes']
        || !androidPackageStructure($stream, $artifact['bytes'], $bundle)
        || !rewind($stream) || hash_update_stream($hash, $stream) !== $artifact['bytes']
        || !hash_equals($artifact['sha256'], hash_final($hash)) || !rewind($stream)) {
        fclose($stream);
        return null;
    }
    return ['stream' => $stream, 'bytes' => $artifact['bytes'], 'file' => $filename, 'manifest' => $info,
        'name' => $info['name'] ?? '', 'origin' => $info['origin'] ?? '', 'notes' => $info['notes'] ?? '',
        'version' => $info['version'], 'setupVersion' => $info['setupVersion']];
}

// A extensão ZIP é opcional no PHP da instância. Confira o diretório central
// do APK sem descompactar nem manter o pacote inteiro em memória.
function androidPackageStructure($stream, int $size, bool $bundle = false): bool
{
    if ($size < 22 || fread($stream, 4) !== "PK\x03\x04" || fseek($stream, -22, SEEK_END) !== 0) {
        return false;
    }
    $end = fread($stream, 22);
    if (strlen($end) !== 22 || substr($end, 0, 4) !== "PK\x05\x06") {
        return false;
    }
    $directory = unpack('ventries/Vlength/Vstart/vcomment', $end, 10);
    if ($directory['comment'] !== 0 || $directory['start'] + $directory['length'] !== $size - 22
        || fseek($stream, $directory['start']) !== 0) {
        return false;
    }
    $required = $bundle ? ['BundleConfig.pb' => true, 'base/manifest/AndroidManifest.xml' => true]
        : ['AndroidManifest.xml' => true, 'classes.dex' => true];
    for ($index = 0; $index < $directory['entries']; ++$index) {
        $header = fread($stream, 46);
        if (strlen($header) !== 46 || substr($header, 0, 4) !== "PK\x01\x02") {
            return false;
        }
        $entry = unpack('vname/vextra/vcomment', $header, 28);
        if (!$entry['name']) {
            return false;
        }
        $name = fread($stream, $entry['name']);
        if (strlen($name) !== $entry['name'] || fseek($stream, $entry['extra'] + $entry['comment'], SEEK_CUR) !== 0) {
            return false;
        }
        unset($required[$name]);
    }
    return !$required && ftell($stream) === $size - 22;
}

function androidPackageDetails(string $root, string $setupVersion, bool $instance = false): ?array
{
    $package = openAndroidPackage($root, $setupVersion, $instance);
    if ($package === null) {
        return null;
    }
    fclose($package['stream']);
    return ['file' => $package['file'], 'version' => $package['version'], 'setupVersion' => $package['setupVersion'],
        'name' => $package['name'], 'origin' => $package['origin'], 'notes' => $package['notes'],
        'size' => number_format($package['bytes'] / 1048576, 1, ',', '.') . ' MiB'];
}

function downloadAndroidPackage(string $root, string $route): never
{
    if ($_SERVER['REQUEST_URI'] !== $route) {
        http_response_code(404);
        exit;
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
        header('Allow: GET');
        http_response_code(405);
        exit;
    }

    $instance = $route !== '/api/applications/android';
    $bundle = $route === ANDROID_BUNDLE_URL;
    $package = openAndroidPackage($root, $instance ? '' : readInstance($root)['version'], $instance, $bundle);
    if ($package === null) {
        http_response_code(404);
        exit('Aplicativo indisponível.');
    }

    header('Cache-Control: private, no-store');
    header('X-Content-Type-Options: nosniff');
    if ($route === '/api/applications/instance/manifest') {
        fclose($package['stream']);
        $manifest = androidPublicManifest($package['manifest']);
        header('Content-Type: application/json; charset=UTF-8');
        header('Content-Length: ' . strlen($manifest));
        exit($manifest);
    }
    header('Content-Type: ' . ($bundle ? 'application/octet-stream' : 'application/vnd.android.package-archive'));
    header('Content-Disposition: attachment; filename="' . $package['file'] . '"');
    header('Content-Length: ' . $package['bytes']);
    fpassthru($package['stream']);
    fclose($package['stream']);
    exit;
}
