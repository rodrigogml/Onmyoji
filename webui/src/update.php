<?php

declare(strict_types=1);

require_once __DIR__ . '/instance.php';
require_once __DIR__ . '/windows-update.php';

const WEBUI_UPDATE_UPSTREAM = 'refs/remotes/upstream/main';
const WEBUI_UPDATE_LAYOUT = 'onmyoji-daemon/src/onmyoji_daemon/state_layout.py';
const WEBUI_UPDATE_CACHE_SECONDS = 300;
const WEBUI_UPDATE_DIRECTORY = 'tmp/web-ui/update';

function readUpdate(string $root): array
{
    $state = ['status' => 'unavailable', 'head' => '', 'version' => '', 'available' => '', 'missing' => 0, 'revision' => ''];

    try {
        if (!updateRepository($root)) {
            $state['error'] = 'Esta instância não é a raiz de um repositório Git.';
            return $state;
        }

        $head = updateCommit($root, 'HEAD');
        if ($head === null) {
            $state['error'] = 'O repositório da instância não tem um commit atual.';
            return $state;
        }
        $state['head'] = $head;
        $state['version'] = updateVersion($root, $head);
        if (PHP_OS_FAMILY === 'Windows') {
            $recovery = updateWindowsReadRecovery($root);
            if ($recovery !== null) {
                $state['recovery'] = updateWindowsDescribeRecovery($root, $recovery);
                $state['blocked'] = 'Conclua a recuperação da atualização anterior antes de aplicar outra atualização.';
            }
        }
        if (!updateHasUpstream($root)) {
            $state['error'] = 'O remoto upstream não está configurado nesta instância.';
            return $state;
        }

        $state['status'] = 'unknown';
        $target = updateCommit($root, WEBUI_UPDATE_UPSTREAM);
        if ($target === null) {
            return $state;
        }

        $state['available'] = updateVersion($root, $target);
        $count = updateGit($root, ['rev-list', '--count', "$head..$target"]);
        if ($count['code'] !== 0 || !ctype_digit(trim($count['stdout']))) {
            throw new RuntimeException('Não foi possível comparar as versões do Git.');
        }
        $state['missing'] = (int) trim($count['stdout']);
        $state['status'] = $state['missing'] === 0 ? 'current' : 'available';

        if ($state['missing'] > 0) {
            $branch = updateBranch($root);
            $state['revision'] = updateRevision($branch, $head, $target);
            if (!isset($state['blocked'])) {
                $reason = updateWorktreeBlocker($root, $branch);
                if ($reason !== null) {
                    $state['blocked'] = $reason;
                }
            }
        }
    } catch (RuntimeException $error) {
        $state['status'] = 'unavailable';
        $state['revision'] = '';
        $state['error'] = $error->getMessage();
    }

    return $state;
}

function checkUpdate(string $root): array
{
    $state = readUpdate($root);
    if ($state['status'] === 'unavailable') {
        return $state;
    }

    try {
        $cache = updateReadCache($root);
        if (!updateCacheIsRecent($cache)) {
            updateWithLock($root, static function () use ($root) {
                if (!updateCacheIsRecent(updateReadCache($root))) {
                    updateFetch($root);
                }
            });
            $state = readUpdate($root);
            $cache = updateReadCache($root);
        }
        if (($cache['ok'] ?? null) === false) {
            return updateUnknown($state, 'Não foi possível consultar o upstream. Tente consultar novamente.');
        }

        return $state;
    } catch (RuntimeException $error) {
        return updateUnknown($state, $error->getMessage());
    }
}

function refreshUpdate(string $root): void
{
    updateWithLock($root, static function () use ($root) {
        updateRequireUpstream($root);
        updateFetch($root);
    });
}

function applyUpdate(string $root, string $revision, bool $local = false): string
{
    return updateWithLock($root, static function () use ($root, $revision, $local): string {
        if (PHP_OS_FAMILY === 'Windows' && updateWindowsReadRecovery($root) !== null) {
            throw new RuntimeException('Conclua a recuperação da atualização anterior antes de aplicar outra atualização.');
        }
        updateRequireUpstream($root);
        $branch = updateBranch($root);
        updateRequireCleanWorktree($root, $branch);
        $head = updateCommit($root, 'HEAD');
        $target = updateCommit($root, WEBUI_UPDATE_UPSTREAM);
        if ($head === null || $target === null || !hash_equals(updateRevision($branch, $head, $target), $revision)) {
            throw new RuntimeException('A atualização exibida mudou. Recarregue a página antes de continuar.');
        }

        updateFetch($root);
        if (updateCommit($root, WEBUI_UPDATE_UPSTREAM) !== $target) {
            throw new RuntimeException('O upstream mudou durante a consulta. Revise a nova versão e tente novamente.');
        }

        $ancestor = updateGit($root, ['merge-base', '--is-ancestor', $target, $head]);
        if ($ancestor['code'] === 0) {
            return 'Shikigami atualizado.';
        }
        if ($ancestor['code'] !== 1) {
            throw new RuntimeException('Não foi possível conferir o histórico do upstream.');
        }

        $preflight = updateGit($root, ['merge-tree', '--write-tree', $head, $target], 20);
        if ($preflight['code'] === 1) {
            throw new RuntimeException('A atualização teria conflitos. Resolva-os no Git local antes de tentar novamente.');
        }
        $tree = trim($preflight['stdout']);
        if ($preflight['code'] !== 0 || !updateObjectId($tree)) {
            throw new RuntimeException('Não foi possível simular o merge. Verifique o histórico e a versão do Git no host.');
        }

        $impact = updateRuntimeImpact($root, $head, $tree);
        if (PHP_OS_FAMILY === 'Windows' && ($impact['layout'] || $impact['runtime'])) {
            if (!$local) {
                throw new RuntimeException('A atualização exige coordenação com o daemon. Abra a Web UI diretamente no computador Windows para continuar.');
            }
            updateRequireMergeReady($root, $branch, $head, $tree);
            return updateWindowsApply($root, $branch, $head, $target, $tree);
        }
        updateRequireRuntimeCompatible($root, $impact);
        updateRequireMergeReady($root, $branch, $head, $tree);
        updateMerge($root, $branch, $head, $target);
        return 'Shikigami atualizado.';
    });
}

function updateRequireMergeReady(string $root, string $branch, string $head, string $tree): void
{
    if (updateBranch($root) !== $branch || updateCommit($root, 'HEAD') !== $head) {
        throw new RuntimeException('A branch mudou. Recarregue a página antes de continuar.');
    }
    updateRequireCleanWorktree($root, $branch);
    updateCheckAddedPaths($root, $head, $tree);
}

function updateMerge(string $root, string $branch, string $head, string $target): string
{
    try {
        updateGit($root, ['merge', '--no-edit', '--no-stat', '--no-overwrite-ignore', '--strategy=ort', '-m', 'Merge upstream/main', $target], 25);
    } catch (RuntimeException) {
        // O timeout pode ocorrer depois do início de um merge.
    }

    $currentBranch = updateBranch($root);
    $currentHead = updateCommit($root, 'HEAD');
    if ($currentBranch === $branch && $currentHead !== null
        && updateGit($root, ['merge-base', '--is-ancestor', $target, $currentHead])['code'] === 0) {
        return $currentHead;
    }
    if ($currentBranch === $branch && $currentHead === $head && updateCommit($root, 'MERGE_HEAD') === $target) {
        $abort = updateGit($root, ['merge', '--abort']);
        if ($abort['code'] !== 0) {
            throw new RuntimeException('O merge não foi concluído. Confira a operação pendente no Git local.');
        }
    }

    throw new RuntimeException('O Git não concluiu a atualização. Confira o estado do repositório antes de tentar novamente.');
}

function updateUnknown(array $state, string $message): array
{
    $state['status'] = 'unknown';
    $state['revision'] = '';
    $state['error'] = $message;
    return $state;
}

function updateFetch(string $root): void
{
    $fetched = false;
    try {
        $result = updateGit($root, ['fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head', 'upstream',
            '+refs/heads/main:' . WEBUI_UPDATE_UPSTREAM], 18);
        $fetched = $result['code'] === 0 && updateCommit($root, WEBUI_UPDATE_UPSTREAM) !== null;
    } catch (RuntimeException) {
        // O status de falha também vence depois do TTL, evitando repetição a cada página.
    }
    updateWriteCache($root, $fetched);
    if (!$fetched) {
        throw new RuntimeException('Não foi possível consultar o upstream. Verifique a conexão e o acesso ao repositório.');
    }
}

function updateRepository(string $root): bool
{
    $result = updateGit($root, ['rev-parse', '--show-toplevel']);
    $actual = $result['code'] === 0 ? realpath(trim($result['stdout'])) : false;
    $expected = realpath($root);
    return $expected !== false && $actual !== false && updateSamePath($actual, $expected);
}

function updateHasUpstream(string $root): bool
{
    $result = updateGit($root, ['remote']);
    return $result['code'] === 0 && in_array('upstream', preg_split('/\R/', trim($result['stdout'])), true);
}

function updateRequireUpstream(string $root): void
{
    if (!updateRepository($root) || !updateHasUpstream($root)) {
        throw new RuntimeException('O remoto upstream não está configurado no repositório da instância.');
    }
}

function updateObjectId(string $value): bool
{
    return preg_match('/\A(?:[a-f0-9]{40}|[a-f0-9]{64})\z/', $value) === 1;
}

function updateCommit(string $root, string $ref): ?string
{
    $result = updateGit($root, ['rev-parse', '--verify', '--quiet', $ref . '^{commit}']);
    $commit = trim($result['stdout']);
    return $result['code'] === 0 && updateObjectId($commit) ? $commit : null;
}

function updateBranch(string $root): string
{
    $result = updateGit($root, ['symbolic-ref', '--quiet', 'HEAD']);
    return $result['code'] === 0 ? trim($result['stdout']) : '';
}

function updateRevision(string $branch, string $head, string $target): string
{
    return hash('sha256', $branch . "\0" . $head . "\0" . $target);
}

function updateBlob(string $root, string $object, string $path): ?string
{
    $result = updateGit($root, ['cat-file', 'blob', $object . ':' . $path]);
    return $result['code'] === 0 ? $result['stdout'] : null;
}

function updateVersion(string $root, string $commit): string
{
    $source = updateBlob($root, $commit, WEBUI_UPDATE_LAYOUT);
    return $source !== null && preg_match('/^SETUP_VERSION[ \t]*=[ \t]*[\'"](\d{4}\.\d{2}\.\d{2}\.\d+)[\'"][ \t]*\r?$/m', $source, $match)
        ? $match[1] : '';
}

function updateWorktreeBlocker(string $root, string $branch): ?string
{
    if (!str_starts_with($branch, 'refs/heads/')) {
        return 'Selecione uma branch no Git local antes de atualizar.';
    }
    $result = updateGit($root, ['rev-parse', '--absolute-git-dir']);
    if ($result['code'] !== 0 || !is_dir(trim($result['stdout']))) {
        return 'Não foi possível confirmar o estado do repositório.';
    }

    $gitDirectory = trim($result['stdout']);
    clearstatcache();
    foreach (['MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'REBASE_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer', 'BISECT_LOG'] as $operation) {
        if (file_exists($gitDirectory . '/' . $operation)) {
            return 'Conclua a operação Git em andamento antes de atualizar.';
        }
    }

    $tracked = updateGit($root, ['ls-files', '-z', '--', WEBUI_UPDATE_DIRECTORY]);
    $status = updateGit($root, ['status', '--porcelain=v1', '-z', '--untracked-files=all', '--', '.', ':(exclude)' . WEBUI_UPDATE_DIRECTORY]);
    if ($tracked['code'] !== 0 || $status['code'] !== 0) {
        return 'Não foi possível confirmar o estado do repositório.';
    }
    if ($tracked['stdout'] !== '' || $status['stdout'] !== '') {
        return 'Há alterações locais. Preserve-as no Git ou use o setup de terminal antes de atualizar.';
    }

    return null;
}

function updateRequireCleanWorktree(string $root, string $branch): void
{
    $reason = updateWorktreeBlocker($root, $branch);
    if ($reason !== null) {
        throw new RuntimeException($reason);
    }
}

/** Confere colisões com arquivos ignorados também em merges que recriam uma árvore. */
function updateCheckAddedPaths(string $root, string $head, string $tree): void
{
    $result = updateGit($root, ['diff', '--no-ext-diff', '--no-renames', '--diff-filter=A', '--name-only', '-z', $head, $tree]);
    $directory = realpath($root);
    if ($result['code'] !== 0 || $directory === false) {
        throw new RuntimeException('Não foi possível conferir os destinos dos arquivos novos.');
    }
    clearstatcache(true);

    foreach (explode("\0", $result['stdout']) as $relative) {
        if ($relative === '') {
            continue;
        }
        $components = explode('/', $relative);
        $last = count($components) - 1;
        $path = $directory;
        foreach ($components as $index => $component) {
            if (in_array($component, ['', '.', '..'], true)
                || (PHP_OS_FAMILY === 'Windows' && (strpbrk($component, '\\:') !== false || rtrim($component, ' .') !== $component))) {
                throw new RuntimeException('A atualização contém um destino de arquivo inválido.');
            }
            $path = rtrim($path, DIRECTORY_SEPARATOR) . DIRECTORY_SEPARATOR . $component;
            $actual = realpath($path);
            if (is_link($path) || ($actual !== false && (!updateSamePath($actual, $path) || $index === $last || !is_dir($actual)))
                || ($actual === false && file_exists($path))) {
                throw new RuntimeException('A atualização substituiria arquivos locais. Preserve-os no Git ou use o setup de terminal antes de atualizar.');
            }
        }
    }
}

function updateRuntimeImpact(string $root, string $head, string $tree): array
{
    $result = updateGit($root, ['diff', '--no-ext-diff', '--no-renames', '--name-only', '-z', $head, $tree, '--', 'onmyoji-daemon']);
    if ($result['code'] !== 0) {
        throw new RuntimeException('Não foi possível verificar o impacto da atualização no daemon.');
    }

    $impact = ['layout' => false, 'runtime' => false];
    foreach (explode("\0", $result['stdout']) as $path) {
        if ($path === WEBUI_UPDATE_LAYOUT) {
            $old = updateBlob($root, $head, $path);
            $new = updateBlob($root, $tree, $path);
            if ($old === null || $new === null || !preg_match('/^LAYOUT_VERSION[ \t]*=[ \t]*(\d+)/m', $old, $before)
                || !preg_match('/^LAYOUT_VERSION[ \t]*=[ \t]*(\d+)/m', $new, $after) || $before[1] !== $after[1]) {
                $impact['layout'] = true;
                continue;
            }
            $versionLine = '/^SETUP_VERSION[ \t]*=[^\r\n]*(?:\r?\n|$)/m';
            $impact['runtime'] = $impact['runtime'] || preg_replace($versionLine, '', $old) !== preg_replace($versionLine, '', $new);
        } elseif ($path === 'onmyoji-daemon/pyproject.toml' || str_starts_with($path, 'onmyoji-daemon/src/')
            || str_starts_with($path, 'onmyoji-daemon/resources/')) {
            $impact['runtime'] = true;
        }
    }
    return $impact;
}

function updateRequireRuntimeCompatible(string $root, array $impact): void
{
    if ($impact['layout']) {
        throw new RuntimeException('A atualização altera o layout do estado. Use Atualizar Onmyōji no setup de terminal para migrá-lo.');
    }
    if ($impact['runtime'] && !updateDaemonKnownStopped($root)) {
        throw new RuntimeException('A atualização pode exigir retomar o daemon. Use Atualizar Onmyōji no setup de terminal para coordenar a operação.');
    }
}

function updateDaemonKnownStopped(string $root): bool
{
    foreach (['state/daemon/runtime/endpoint.json', 'state/daemon/runtime/process.json', 'state/daemon/runtime/supervisor.lock'] as $path) {
        if (resolveOnmyojiPath($root, $path) !== null) {
            return false;
        }
    }
    $raw = readOnmyojiFile($root, 'configs/daemon/service.json');
    if ($raw === null) {
        return true;
    }
    $service = json_decode($raw, true, 8);
    $name = $service['name'] ?? null;
    if (!is_string($name) || !preg_match('/\A[A-Za-z0-9][A-Za-z0-9_.@-]*\z/', $name)) {
        return false;
    }

    $systemctl = updateExecutable('systemctl', $root);
    if ($systemctl === null) {
        return false;
    }
    $user = ($service['scope'] ?? '') === 'user' ? ['--user'] : [];
    $result = updateProcess($root, [$systemctl, ...$user, 'show', '--property=ActiveState', '--value', $name], 3);
    return $result['code'] === 0 && trim($result['stdout']) === 'inactive';
}

function updateSamePath(string $left, string $right): bool
{
    return PHP_OS_FAMILY === 'Windows' ? strcasecmp($left, $right) === 0 : $left === $right;
}

function updateDirectory(string $root): string
{
    $base = realpath($root);
    if ($base === false || !is_dir($base)) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }
    $path = $base;
    foreach (explode('/', WEBUI_UPDATE_DIRECTORY) as $segment) {
        $path = rtrim($path, DIRECTORY_SEPARATOR) . DIRECTORY_SEPARATOR . $segment;
        if (!is_dir($path)) {
            @mkdir($path, 0700);
        }
        clearstatcache(true);
        $resolved = realpath($path);
        if ($resolved === false || !is_dir($resolved) || !updateSamePath($resolved, $path)) {
            throw new RuntimeException('A pasta temporária de atualização está indisponível.');
        }
    }
    return $path;
}

function updateWithLock(string $root, callable $action): mixed
{
    $path = updateDirectory($root) . DIRECTORY_SEPARATOR . 'operation.lock';
    $lock = !is_link($path) ? @fopen($path, 'c+b') : false;
    if ($lock === false) {
        throw new RuntimeException('Não foi possível bloquear a atualização da instância.');
    }

    try {
        if (!flock($lock, LOCK_EX | LOCK_NB)) {
            throw new RuntimeException('Já há uma consulta ou atualização em andamento.');
        }
        return $action();
    } finally {
        fclose($lock);
    }
}

function updateReadCache(string $root): array
{
    $path = updateDirectory($root) . DIRECTORY_SEPARATOR . 'check.json';
    $raw = !is_link($path) && is_file($path) ? @file_get_contents($path, false, null, 0, 1024) : false;
    $decoded = is_string($raw) ? json_decode($raw, true, 4) : null;
    return is_array($decoded) ? $decoded : [];
}

function updateCacheIsRecent(array $cache): bool
{
    $time = $cache['time'] ?? null;
    $now = time();
    return is_int($time) && $time <= $now && $time > $now - WEBUI_UPDATE_CACHE_SECONDS && is_bool($cache['ok'] ?? null);
}

function updateWriteCache(string $root, bool $ok): void
{
    $path = updateDirectory($root) . DIRECTORY_SEPARATOR . 'check.json';
    if (is_link($path) || @file_put_contents($path, json_encode(['time' => time(), 'ok' => $ok]), LOCK_EX) === false) {
        throw new RuntimeException('Não foi possível registrar a consulta ao upstream.');
    }
}

function updateExecutable(string $name, string $root): ?string
{
    $directories = explode(PATH_SEPARATOR, (string) getenv('PATH', true));
    $file = PHP_OS_FAMILY === 'Windows' ? "$name.exe" : $name;
    $root = realpath($root);
    foreach ($directories as $directory) {
        $absolute = PHP_OS_FAMILY === 'Windows' ? preg_match('/\A[A-Za-z]:[\\\\\/]/', $directory) : str_starts_with($directory, '/');
        if ($absolute) {
            $path = realpath($directory . DIRECTORY_SEPARATOR . $file);
            if ($path !== false && is_file($path) && is_executable($path) && ($root === false || !onmyojiPathWithin($path, $root))) {
                return $path;
            }
        }
    }
    return null;
}

function updateGit(string $root, array $arguments, int $timeout = 5): array
{
    $git = updateExecutable('git', $root);
    if ($git === null) {
        throw new RuntimeException('Git executável não encontrado no PATH do servidor.');
    }
    return updateProcess($root, [$git, '--no-replace-objects', '--no-optional-locks', '-c', 'core.fsmonitor=false',
        '-c', 'credential.interactive=false', '-c', 'merge.autoStash=false', '-c', 'rerere.enabled=false',
        '-c', 'submodule.recurse=false', '-c', 'protocol.ext.allow=never', '-c', 'maintenance.auto=false', '-C', $root, ...$arguments], $timeout);
}

function updateProcess(string $root, array $arguments, int $timeout): array
{
    if (!function_exists('proc_open')) {
        throw new RuntimeException('A execução de comandos locais não está disponível no PHP.');
    }
    $file = updateDirectory($root) . DIRECTORY_SEPARATOR . 'command-' . bin2hex(random_bytes(12));
    $output = @fopen($file, 'x+b');
    if ($output === false) {
        throw new RuntimeException('Não foi possível preparar a execução do Git.');
    }
    if (PHP_OS_FAMILY !== 'Windows') {
        @chmod($file, 0600);
    }

    $process = null;
    try {
        $environment = getenv(null, true);
        $isolated = ['ONMYOJI_WEBUI_PROXY_TOKEN', 'ONMYOJI_WEBUI_READY_TOKEN', 'ONMYOJI_SETUP_PASSWORD', 'ONMYOJI_SETUP_HEALTH_TOKEN',
            'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_OBJECT_DIRECTORY',
            'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_CONFIG_COUNT', 'GIT_CONFIG_PARAMETERS', 'GIT_EXTERNAL_DIFF',
            'GIT_EDITOR', 'GIT_SEQUENCE_EDITOR', 'GIT_NAMESPACE', 'GIT_SHALLOW_FILE', 'GIT_EXEC_PATH',
            'GIT_CONFIG', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM', 'GIT_QUARANTINE_PATH'];
        foreach (array_keys($environment) as $variable) {
            $key = strtoupper($variable);
            if (in_array($key, $isolated, true) || str_starts_with($key, 'GIT_CONFIG_KEY_') || str_starts_with($key, 'GIT_CONFIG_VALUE_')) {
                unset($environment[$variable]);
            }
        }
        $environment['GIT_TERMINAL_PROMPT'] = '0';
        $environment['GCM_INTERACTIVE'] = 'never';
        $environment['LC_ALL'] = 'C';
        $discard = PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null';
        $process = @proc_open($arguments, [['file', $discard, 'rb'], $output, ['file', $discard, 'wb']],
            $pipes, $root, $environment, ['bypass_shell' => true]);
        if (!is_resource($process)) {
            throw new RuntimeException('Não foi possível iniciar o comando local.');
        }

        $deadline = hrtime(true) + $timeout * 1000000000;
        do {
            $status = proc_get_status($process);
            if (!$status['running']) {
                break;
            }
            if (hrtime(true) >= $deadline) {
                @proc_terminate($process, 9);
                throw new RuntimeException('O comando local excedeu o tempo limite.');
            }
            usleep(10000);
        } while (true);

        $code = proc_close($process);
        $process = null;
        rewind($output);
        $stdout = stream_get_contents($output, 1048577);
        if ($stdout === false || strlen($stdout) > 1048576) {
            throw new RuntimeException('O resultado do comando local excedeu o limite.');
        }
        return ['code' => $status['exitcode'] >= 0 ? $status['exitcode'] : $code, 'stdout' => $stdout];
    } finally {
        if (is_resource($process)) {
            @proc_close($process);
        }
        fclose($output);
        @unlink($file);
    }
}
