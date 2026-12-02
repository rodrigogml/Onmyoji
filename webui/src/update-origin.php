<?php

declare(strict_types=1);

const WEBUI_UPDATE_DEFAULT_UPSTREAM_URL = 'https://github.com/rodrigogml/Onmyoji.git';

class UpdateOriginMissing extends RuntimeException
{
}

/** Resolve e compara os destinos efetivos do Git. O endereço retornado é de uso interno. */
function updateResolvePushDestination(string $root, string $branch): array
{
    if (!str_starts_with($branch, 'refs/heads/') || updateGit($root, ['check-ref-format', $branch])['code'] !== 0) {
        throw new RuntimeException('Selecione uma branch local antes de publicar.');
    }

    $remotes = updateGit($root, ['remote']);
    if ($remotes['code'] !== 0) {
        throw new RuntimeException('Não foi possível confirmar os remotos Git da instância.');
    }
    $names = updateGitLines($remotes['stdout']);
    if (!in_array('origin', $names, true)) {
        throw new UpdateOriginMissing('O remoto origin do Shikigami não está configurado.');
    }
    $outgoing = updateEffectiveRemoteUrls($root, 'origin', true);
    if (count($outgoing) !== 1) {
        throw new RuntimeException('Configure um único endereço de publicação no origin antes de continuar.');
    }
    $url = $outgoing[0];
    if (str_contains($url, '=')) {
        throw new RuntimeException('O endereço de publicação do origin contém caracteres incompatíveis com a Web UI.');
    }
    $location = updateRemoteLocation($root, $url);
    $protected = [WEBUI_UPDATE_DEFAULT_UPSTREAM_URL];
    if (in_array('upstream', $names, true)) {
        $protected = [...$protected, ...updateEffectiveRemoteUrls($root, 'upstream', false),
            ...updateEffectiveRemoteUrls($root, 'upstream', true)];
    }
    foreach (array_unique($protected) as $upstreamUrl) {
        $other = updateRemoteLocation($root, $upstreamUrl)['identity'];
        if ($other === $location['identity'] || (PHP_OS_FAMILY === 'Windows'
            && str_starts_with($other, 'file:') && str_starts_with($location['identity'], 'file:')
            && preg_match('/\A' . preg_quote($other, '/') . '\z/ui', $location['identity']) === 1)) {
            throw new RuntimeException('O destino de publicação do origin coincide com o upstream do Onmyōji.');
        }
    }

    $name = substr($branch, strlen('refs/heads/'));
    $configuredRemote = updateOriginBranchConfig($root, $name, 'remote');
    $destinationRef = $branch;
    if ($configuredRemote === ['origin']) {
        $merge = updateOriginBranchConfig($root, $name, 'merge');
        if ($merge !== []) {
            if (count($merge) !== 1 || !str_starts_with($merge[0], 'refs/heads/')
                || updateGit($root, ['check-ref-format', $merge[0]])['code'] !== 0) {
                throw new RuntimeException('Revise a branch de rastreamento do origin antes de publicar.');
            }
            $destinationRef = $merge[0];
        }
    } elseif (count($configuredRemote) > 1) {
        throw new RuntimeException('A configuração de rastreamento da branch local está ambígua.');
    }

    return [
        'remote' => 'origin', 'ref' => $destinationRef, 'url' => $url, 'label' => $location['label'],
        'fingerprint' => hash('sha256', $url . "\0" . $location['identity'] . "\0" . $destinationRef),
    ];
}

function updateGitLines(string $output): array
{
    return $output === '' ? [] : preg_split('/\r?\n/', preg_replace('/\r?\n\z/', '', $output));
}

function updateEffectiveRemoteUrls(string $root, string $remote, bool $push): array
{
    $options = $push ? ['--push', '--all'] : ['--all'];
    $result = updateGit($root, ['remote', 'get-url', ...$options, $remote]);
    $urls = updateGitLines($result['stdout']);
    if ($result['code'] !== 0 || $urls === []) {
        throw new RuntimeException($remote === 'origin'
            ? 'Não foi possível confirmar o destino de publicação do origin.'
            : 'Não foi possível conferir os endereços protegidos do upstream.');
    }
    return $urls;
}

function updateOriginBranchConfig(string $root, string $branch, string $key): array
{
    $result = updateGit($root, ['config', '--null', '--get-all', "branch.$branch.$key"]);
    if ($result['code'] === 1) {
        return [];
    }
    if ($result['code'] !== 0 || !str_ends_with($result['stdout'], "\0")) {
        throw new RuntimeException('Não foi possível confirmar o rastreamento Git da branch local.');
    }
    return array_values(array_unique(explode("\0", substr($result['stdout'], 0, -1))));
}

/** Produz uma identidade comparável e um rótulo sem credenciais. */
function updateRemoteLocation(string $root, string $address): array
{
    $invalid = 'O Git contém um endereço de remoto que a Web UI não consegue validar com segurança.';
    if ($address === '' || $address !== trim($address) || str_starts_with($address, '-')
        || preg_match('/[\x00-\x1f\x7f]/', $address)) {
        throw new RuntimeException($invalid);
    }
    $windowsPath = preg_match('/\A[A-Za-z]:[\\\\\/]/', $address) === 1;
    if (preg_match('/\A([a-z][a-z0-9+.-]*):\/\//i', $address, $scheme)) {
        $protocol = strtolower($scheme[1]);
        $parts = parse_url($address);
        if ($parts === false || isset($parts['query']) || isset($parts['fragment'])) {
            throw new RuntimeException($invalid);
        }
        if ($protocol === 'file') {
            if (!in_array(strtolower($parts['host'] ?? ''), ['', 'localhost'], true)
                || isset($parts['port']) || isset($parts['user']) || isset($parts['pass'])) {
                throw new RuntimeException($invalid);
            }
            return updateLocalRemoteLocation($root, rawurldecode($parts['path'] ?? ''), $invalid);
        }
        if (!in_array($protocol, ['http', 'https', 'ssh', 'git', 'git+ssh', 'ssh+git'], true)) {
            throw new RuntimeException($invalid);
        }
        return updateNetworkRemoteLocation($parts['host'] ?? '', $parts['path'] ?? '', $invalid);
    }
    if (!$windowsPath && preg_match('/\A(?:[^@\/\\\\:\s]+@)?(\[[a-f0-9:.]+\]|[a-z0-9.-]+):([^:].*)\z/is', $address, $ssh)) {
        return updateNetworkRemoteLocation($ssh[1], $ssh[2], $invalid);
    }
    if (str_contains($address, ':') && !$windowsPath) {
        throw new RuntimeException($invalid);
    }
    return updateLocalRemoteLocation($root, $address, $invalid);
}

function updateNetworkRemoteLocation(string $host, string $path, string $invalid): array
{
    $host = rtrim(strtolower($host), '.');
    if ($host === 'ssh.github.com' || $host === 'www.github.com') {
        $host = 'github.com';
    }
    if ($host === '' || !preg_match('/\A(?:[a-z0-9][a-z0-9.-]*|\[[a-f0-9:.]+\])\z/', $host)) {
        throw new RuntimeException($invalid);
    }
    $decoded = str_replace('\\', '/', rawurldecode($path));
    if (preg_match('/[\x00-\x1f\x7f]/', $decoded)) {
        throw new RuntimeException($invalid);
    }
    $segments = updateCollapseRemotePath(ltrim($decoded, '~/'));
    if ($segments === []) {
        throw new RuntimeException($invalid);
    }
    $last = count($segments) - 1;
    $segments[$last] = preg_replace('/\.git\z/i', '', $segments[$last]);
    $label = implode('/', array_slice($segments, -2));
    return [
        // A identidade protege o mesmo repositório por HTTPS, SSH e variantes de porta do host.
        'identity' => 'net:' . $host . '/' . strtolower(implode('/', $segments)),
        'label' => preg_match('/\A[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)?\z/', $label) ? $label : 'Repositório do origin',
    ];
}

function updateLocalRemoteLocation(string $root, string $path, string $invalid): array
{
    if ($path === '' || preg_match('/[\x00-\x1f\x7f]/', $path)) {
        throw new RuntimeException($invalid);
    }
    $path = str_replace('\\', '/', $path);
    if (str_starts_with($path, '//') || str_starts_with($path, '~')) {
        throw new RuntimeException($invalid);
    }
    if (PHP_OS_FAMILY === 'Windows') {
        $path = preg_replace('/\A\/([A-Za-z]:\/)/', '$1', $path);
        if (str_starts_with($path, '/') || preg_match('/\A[A-Za-z]:[^\/]/', $path)) {
            throw new RuntimeException($invalid);
        }
    }
    $absolute = str_starts_with($path, '/') || preg_match('/\A[A-Za-z]:\//', $path);
    $path = $absolute ? $path : str_replace('\\', '/', $root) . '/' . $path;
    $real = realpath($path);
    if ($real !== false && (is_dir($real . '/.git') || is_file($real . '/.git'))) {
        $gitDir = updateGit($root, ['-C', $real, 'rev-parse', '--absolute-git-dir']);
        if ($gitDir['code'] !== 0) {
            throw new RuntimeException($invalid);
        }
        $real = realpath(rtrim($gitDir['stdout'], "\r\n"));
        if ($real === false) {
            throw new RuntimeException($invalid);
        }
    }
    $normalized = $real === false ? implode('/', updateCollapseRemotePath($path)) : str_replace('\\', '/', $real);
    $normalized = PHP_OS_FAMILY === 'Windows' ? strtolower($normalized) : '/' . ltrim($normalized, '/');
    $basename = basename(rtrim($path, '/'));
    $label = preg_replace('/\.git\z/i', '', $basename);
    return ['identity' => 'file:' . $normalized,
        'label' => preg_match('/\A[A-Za-z0-9_. -]+\z/', $label) ? $label : 'Repositório local do origin'];
}

/** Descarta segmentos só para comparar a identidade, preservando o endereço Git original. */
function updateCollapseRemotePath(string $path): array
{
    $parts = [];
    foreach (explode('/', $path) as $part) {
        if ($part === '..') {
            array_pop($parts);
        } elseif ($part !== '' && $part !== '.') {
            $parts[] = $part;
        }
    }
    return $parts;
}

function updatePublishRevision(string $branch, string $head, array $destination, array $snapshot): string
{
    return hash('sha256', implode("\0", [$branch, $head, $destination['fingerprint'], $snapshot['revision']]));
}

/** Envia só o OID preservado à ref validada, sem consultar preferências de push do repositório. */
function updateOriginPushArguments(array $destination, string $oid): array
{
    $alias = 'onmyoji-publish-' . bin2hex(random_bytes(24));
    $url = $destination['url'];
    $http = preg_match('/\Ahttps?:\/\//i', $url)
        ? ['-c', 'http.followRedirects=false', '-c', "http.$url.followRedirects=false"]
        : [];
    return [
        ...$http,
        '-c', "remote.$alias.url=$alias", '-c', "remote.$alias.pushurl=$alias",
        // O nonce recebe exatamente uma reescrita. A URL efetiva não volta a passar por insteadOf.
        '-c', "url.$url.insteadOf=$alias",
        'push', '--porcelain', '--no-follow-tags', '--no-signed', '--recurse-submodules=no',
        '--', $alias, $oid . ':' . $destination['ref'],
    ];
}
