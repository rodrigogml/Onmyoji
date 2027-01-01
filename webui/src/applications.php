<?php

declare(strict_types=1);

// Consulte os dois arquivos fixos da distribuição local. A versão do APK pode
// estar defasada durante um pull, ou a instância pode ter apenas os fontes.
function openAndroidPackage(string $root, string $version): ?array
{
    $directory = realpath($root);
    if ($directory === false) {
        return null;
    }
    foreach (['android-app', 'distribution'] as $part) {
        $directory .= DIRECTORY_SEPARATOR . $part;
        if (is_link($directory) || !is_dir($directory) || realpath($directory) !== $directory) {
            return null;
        }
    }
    $path = $directory . DIRECTORY_SEPARATOR . 'Onmyoji.apk';
    $manifest = $directory . DIRECTORY_SEPARATOR . 'manifest.json';
    foreach ([$manifest, $path] as $file) {
        if (is_link($file) || !is_file($file) || realpath($file) !== $file) {
            return null;
        }
    }
    $text = @file_get_contents($manifest, false, null, 0, 4097);
    if ($text === false || strlen($text) > 4096) {
        return null;
    }
    $info = json_decode($text, true, 4);
    if (!is_array($info) || !is_string($info['version'] ?? null)
        || !preg_match('/\A\d{4}\.\d{2}\.\d{2}\.\d+\z/', $info['version'])
        || ($version !== '' && $version !== $info['version'])
        || !is_int($info['versionCode'] ?? null) || $info['versionCode'] <= 0
        || !is_int($info['bytes'] ?? null) || $info['bytes'] <= 0
        || !is_string($info['sha256'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $info['sha256'])) {
        return null;
    }
    $stream = @fopen($path, 'rb');
    if ($stream === false) {
        return null;
    }
    $hash = hash_init('sha256');
    if ((fstat($stream)['size'] ?? 0) !== $info['bytes']
        || !androidPackageStructure($stream, $info['bytes'])
        || !rewind($stream) || hash_update_stream($hash, $stream) !== $info['bytes']
        || !hash_equals($info['sha256'], hash_final($hash)) || !rewind($stream)) {
        fclose($stream);
        return null;
    }
    return ['stream' => $stream, 'bytes' => $info['bytes'], 'version' => $info['version']];
}

// A extensão ZIP é opcional no PHP da instância. Confira o diretório central
// do APK sem descompactar nem manter o pacote inteiro em memória.
function androidPackageStructure($stream, int $size): bool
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
    $required = ['AndroidManifest.xml' => true, 'classes.dex' => true];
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

function androidPackageDetails(string $root, string $version): ?array
{
    $package = openAndroidPackage($root, $version);
    if ($package === null) {
        return null;
    }
    fclose($package['stream']);
    return ['version' => $package['version'], 'size' => number_format($package['bytes'] / 1048576, 1, ',', '.') . ' MiB'];
}

function downloadAndroidPackage(string $root): never
{
    if ($_SERVER['REQUEST_URI'] !== '/api/applications/android') {
        http_response_code(404);
        exit;
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
        header('Allow: GET');
        http_response_code(405);
        exit;
    }

    $package = openAndroidPackage($root, readInstance($root)['version']);
    if ($package === null) {
        http_response_code(404);
        exit('Aplicativo indisponível para esta versão do Onmyōji.');
    }

    header('Content-Type: application/vnd.android.package-archive');
    header('Content-Disposition: attachment; filename="Onmyoji.apk"');
    header('Cache-Control: private, no-store');
    header('X-Content-Type-Options: nosniff');
    header('Content-Length: ' . $package['bytes']);
    fpassthru($package['stream']);
    fclose($package['stream']);
    exit;
}
