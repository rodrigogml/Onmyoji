<?php

declare(strict_types=1);

const WEBUI_UPDATE_LOCAL_COMMIT = 'Configurações do Shikigami';
const WEBUI_UPDATE_LOCAL_REF = 'refs/onmyoji/update-backups/';
const WEBUI_UPDATE_LOCAL_STATE = 'state/web-ui/local-preservation.json';
const WEBUI_UPDATE_PUBLISH_STATE = 'state/web-ui/pending-publish.json';
const WEBUI_UPDATE_LEGACY_CODEX = [
    'sessions', 'archived_sessions', 'agents', 'cache', 'generated_images', 'log', 'memories', 'packages',
    'plugins', 'rules', 'skills', 'thread-writer-locks', '.sandbox', '.sandbox-bin', '.sandbox-secrets', '.sandbox_migration',
    '.sqlite-maintenance.lock', '.codex-global-state.json', '.codex-global-state.json.bak',
    'auth.json', 'config.toml', 'history.jsonl', 'history.jsonl.lock', 'installation_id', 'models_cache.json',
    'session_index.jsonl', 'session_index.jsonl.lock', 'version.json',
];
const WEBUI_UPDATE_DIRECTORY_MOVES = [
    'configs/daemon/services/gateway/tls' => 'state/daemon/services/gateway/tls',
    'configs/daemon/services/mini-apps/tls' => 'shikigami-miniapps/.state/tls',
    'state/daemon/services/mini-apps/tls' => 'shikigami-miniapps/.state/tls',
    'configs/daemon/services/callbacks/tls' => 'state/daemon/services/callbacks/tls',
    'configs/daemon/services/mini-apps/file-reviews' => 'shikigami-miniapps/.state/file-reviews',
    'state/daemon/services/mini-apps/legacy-data' => 'shikigami-miniapps/.state/legacy-data',
    'configs/mcp/browser-runtime' => 'state/mcp/browser-runtime',
    'configs/web-runtime' => 'state/web-runtime',
    'configs/mcp/memory' => 'state/mcp/memory',
    'configs/mcp/data-tables' => 'state/mcp/data-tables',
    'configs/mcp/btg-empresas' => 'state/mcp/btg-empresas',
    'configs/mcp/mercado-locks' => 'state/mcp/mercado-locks',
    'configs/daemon/services/cloudflare-tunnel/publication-recovery' => 'state/daemon/services/cloudflare-tunnel/legacy-publication-recovery',
    'configs/daemon/venv' => 'state/python/legacy/daemon',
    'configs/mcp/venv' => 'state/python/legacy/mcp',
];
const WEBUI_UPDATE_FILE_MOVES = [
    'configs/mcp/btg-config.lock' => 'state/mcp/btg-config.lock',
    'configs/mcp/codex-registration.json' => 'state/mcp/codex-registration.json',
    'configs/mcp/codex-registration.lock' => 'state/mcp/legacy/codex-registration.lock',
    'configs/daemon/services/telegram/contacts.json' => 'state/daemon/services/telegram/contacts.json',
    'configs/daemon/services/telegram/config-before-delegation-v1.toml' => 'state/daemon/services/telegram/config-before-delegation-v1.toml',
];
const WEBUI_UPDATE_LEGACY_RUNTIME = [
    ...WEBUI_UPDATE_LEGACY_CODEX, 'configs/mcp/secrets', 'configs/mcp/email/signatures',
    'configs/codex-cli', 'configs/shikigami/linux-execution.json',
    'configs/web-ui/admin-auth.json', 'configs/web-ui/tls',
    'shikigami-miniapps/.state', 'shikigami-miniapps/.tmp',
    'configs/daemon/services/mini-apps/backend-images.toml',
];
const WEBUI_UPDATE_PROTECTED_SETUP = [
    'setuponmyoji.py', 'setupinitial.py', 'bootstrapshikigami.py',
    'onmyoji-daemon/setupdaemon.py', 'onmyoji-daemon/setupmcp.py',
    'webui/start_setup.py', 'webui/setup_router.php', 'webui/public/setup.php',
    'webui/php_linux.py', 'webui/php_windows.py',
    'webui/start.py', 'webui/start.ps1', 'webui/panel_router.php', 'webui/src/auth.php',
];

final class UpdateLocalRestoreConflict extends RuntimeException
{
}

/** Exclui estado operacional, inclusive quando o stash retira a regra local do .gitignore. */
function updateLocalRuntimeExclusions(string $root, array $location = []): array
{
    $runtime = [...WEBUI_UPDATE_LEGACY_RUNTIME, ...array_keys(WEBUI_UPDATE_DIRECTORY_MOVES), ...array_values(WEBUI_UPDATE_DIRECTORY_MOVES),
        ...array_keys(WEBUI_UPDATE_FILE_MOVES), ...array_values(WEBUI_UPDATE_FILE_MOVES)];
    $directory = $location[1] ?? $root;
    $entries = @scandir($directory, SCANDIR_SORT_NONE);
    if ($entries === false) {
        throw new RuntimeException('Não foi possível conferir os bancos operacionais da instância.');
    }
    foreach ($entries as $name) {
        if (preg_match('~\.sqlite3?(?:-shm|-wal|-journal)?\z~i', $name)) {
            $runtime[] = $name;
        }
    }
    $windows = PHP_OS_FAMILY === 'Windows';
    $match = $windows ? ':(top,literal,icase)' : ':(top,literal)';
    // Inclui o HEAD para manter remoções preparadas na revisão de alterações locais.
    $tracked = updateGit($root, [...$location, 'ls-files', '--with-tree=HEAD', '-z', '--',
        ...array_map(static fn (string $path): string => $match . $path, $runtime)]);
    if ($tracked['code'] !== 0) {
        throw new RuntimeException('Não foi possível conferir os arquivos operacionais do Codex no Git.');
    }

    // O stash rejeita pathspecs explícitos que apontam para arquivos já ignorados.
    $ignored = updateGit($root, [...$location, 'check-ignore', '--', ...$runtime]);
    if (!in_array($ignored['code'], [0, 1], true)) {
        throw new RuntimeException('Não foi possível conferir as exclusões do Git para os arquivos operacionais do Codex.');
    }
    $ignoredPaths = preg_split('/\r?\n/', $ignored['stdout']);

    $trackedPaths = explode("\0", $windows ? strtolower($tracked['stdout']) : $tracked['stdout']);
    $exclude = $windows ? ':(top,literal,icase,exclude)' : ':(top,literal,exclude)';
    $pathspec = [];
    foreach ($runtime as $path) {
        if (in_array($path, $ignoredPaths, true)) {
            continue;
        }
        $matchPath = $windows ? strtolower($path) : $path;
        foreach ($trackedPaths as $file) {
            if ($file === $matchPath || str_starts_with($file, $matchPath . '/')) {
                continue 2;
            }
        }
        $pathspec[] = $exclude . $path;
    }
    return $location === [] ? [...$pathspec, ...updateLocalMigratedExclusions($root, $exclude)] : $pathspec;
}

/** Durante a retomada, reconhece só remoções de origem cujo destino migrado existe. */
function updateLocalMigratedExclusions(string $root, string $exclude): array
{
    $recovery = updateWindowsReadRecovery($root);
    if (($recovery['migration'] ?? false) !== true || !in_array($recovery['phase'], ['migrate', 'start'], true)) {
        return [];
    }
    $status = updateGit($root, ['status', '--porcelain=v1', '-z', '--untracked-files=no', '--no-renames']);
    if ($status['code'] !== 0) {
        throw new RuntimeException('Não foi possível conferir os arquivos operacionais após a migração do estado.');
    }
    $paths = [];
    foreach (explode("\0", $status['stdout']) as $entry) {
        if (!str_starts_with($entry, ' D ')) {
            continue;
        }
        $source = substr($entry, 3);
        $destination = updateLocalMigratedDestination($source);
        if ($destination === null) {
            continue;
        }
        $resolved = resolveOnmyojiPath($root, $destination);
        $expected = realpath($root) . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $destination);
        if ($resolved !== null && updateSamePath($resolved, $expected) && is_file($resolved)) {
            $paths[] = $exclude . $source;
        }
    }
    return $paths;
}

function updateLocalMigratedDestination(string $source): ?string
{
    $top = strtolower(explode('/', $source, 2)[0]);
    if (in_array($top, WEBUI_UPDATE_LEGACY_CODEX, true)
        || preg_match('~\A(?:state|logs|goals|memories|queue|thread_history)_\d+\.sqlite(?:-shm|-wal|-journal)?\z~', $top)) {
        return 'state/sessions/codex/' . $source;
    }
    $lower = strtolower($source);
    if (isset(WEBUI_UPDATE_FILE_MOVES[$lower])) {
        return WEBUI_UPDATE_FILE_MOVES[$lower];
    }
    if (preg_match('~\Aconfigs/daemon/services/task-scheduler/schedules/(onmyoji-email-[a-z0-9_-]+\.toml)\z~i', $source, $schedule)) {
        return 'state/daemon/services/tasks/schedules/' . $schedule[1];
    }
    foreach (WEBUI_UPDATE_DIRECTORY_MOVES as $legacy => $destination) {
        if (str_starts_with($lower, $legacy . '/')) {
            return $destination . substr($source, strlen($legacy));
        }
    }
    if ($lower === 'configs/daemon/services/mini-apps/backend-images.toml') {
        return 'shikigami-miniapps/.state/backend-images.toml';
    }
    if (preg_match('~\Astate/daemon/services/mini-apps/data-backups/([a-z0-9-]+)/(.*)\z~', $source, $backup)) {
        return 'shikigami-miniapps/' . $backup[1] . '/state/backups/' . $backup[2];
    }
    if (preg_match('~\A(configs|state)/daemon/services/mini-apps/((?:registry|catalog)\.sqlite3(?:-wal|-shm|-journal)?)\z~', $lower, $db)) {
        $archive = $db[1] === 'configs' && str_starts_with($db[2], 'catalog.');
        return 'shikigami-miniapps/.state/' . ($archive ? 'legacy-catalog/' : '') . $db[2];
    }
    return null;
}

function updateLocalSnapshot(string $root, ?string $worktree = null, ?string $index = null): array
{
    $location = $worktree === null ? [] : ['-C', $worktree];
    $result = updateGit($root, [...$location, 'status', '--porcelain=v2', '-z', '--untracked-files=all', '--ignore-submodules=none', '--renames',
        '--', '.', ':(exclude)' . WEBUI_UPDATE_DIRECTORY, ...updateLocalRuntimeExclusions($root, $location)], 15, $index);
    if ($result['code'] !== 0) {
        throw new RuntimeException('Não foi possível conferir as alterações locais do Git.');
    }
    $entries = explode("\0", $result['stdout']);
    $reviewStatus = '';
    $fingerprints = [];
    $changes = [];
    $paths = [];
    $privateWrites = [];
    $indexRefreshPaths = [];
    $blocker = null;
    clearstatcache(true);
    for ($i = 0, $count = count($entries) - 1; $i < $count; ++$i) {
        $raw = $entries[$i];
        $kind = $raw[0] ?? '';
        $prior = '';
        if ($kind === '?') {
            $path = substr($raw, 2);
            $xy = '..';
            if (str_ends_with($path, '/')) {
                $blocker = 'Há um repositório Git aninhado com alterações próprias.';
            }
        } else {
            $fields = explode(' ', $raw, match ($kind) { '1' => 9, '2' => 10, 'u' => 11, default => 1 });
            $path = end($fields);
            $xy = $fields[1] ?? '';
            if (strlen($xy) !== 2 || count($fields) < 9) {
                throw new RuntimeException('O estado das alterações locais do Git é inválido.');
            }
            if ($kind === '2') {
                // Com -z, o destino vem primeiro e a origem ocupa o próximo campo.
                $prior = $entries[++$i] ?? '';
                if ($prior === '') {
                    throw new RuntimeException('O Git não informou o nome original de uma alteração.');
                }
            }
            if ($kind === 'u') {
                $blocker = 'Resolva os conflitos pendentes no Git antes de atualizar.';
            } elseif ($fields[2] !== 'N...') {
                $blocker = 'Há alterações em submódulos Git que precisam ser preservadas no próprio submódulo.';
            }
            if ($kind === '1' && $xy === '.M' && $fields[2] === 'N...'
                && in_array($fields[3], ['100644', '100755'], true) && $fields[3] === $fields[4] && $fields[4] === $fields[5]
                && updateObjectId($fields[6]) && $fields[6] === $fields[7]
                && updateLocalStatOnlyChange($root, $worktree, $path, $fields[7])) {
                $indexRefreshPaths[] = $path;
                continue;
            }
        }
        if ($path === '') {
            throw new RuntimeException('O Git não informou o caminho de uma alteração.');
        }
        if (updateLocalPrivatePath($path) && !($kind === '1' && in_array($xy, ['.D', 'D.'], true))) {
            $privateWrites[] = $path;
        }
        if ($prior !== '' && updateLocalPrivatePath($prior)) {
            $privateWrites[] = $prior;
        }
        if ($privateWrites !== []) {
            $blocker ??= updateLocalPrivateWriteBlocker();
        }
        if ($blocker === null && ($kind === '?' || !in_array($xy[1], ['.', 'D'], true))) {
            $fingerprints[] = updateLocalFingerprint($worktree ?? $root, $path);
        }
        $reviewStatus .= $raw . "\0" . ($prior === '' ? '' : $prior . "\0");
        $changes[] = ['path' => updateLocalDisplayPath($path), 'originalPath' => updateLocalDisplayPath($prior),
            'staged' => $xy[0] === '.' ? '' : $xy[0], 'unstaged' => $xy[1] === '.' ? '' : $xy[1], 'untracked' => $kind === '?'];
        $paths[] = $path;
        if ($prior !== '') {
            $paths[] = $prior;
        }
    }
    return ['changes' => $changes, 'paths' => $paths, 'privateWrites' => $privateWrites,
        'indexRefreshPaths' => $indexRefreshPaths, 'revision' => hash('sha256', $reviewStatus . implode('', $fingerprints)),
        'blocked' => $blocker];
}

/** Confirma os bytes de um arquivo que o Git marcou como modificado apenas na cópia de trabalho. */
function updateLocalStatOnlyChange(string $root, ?string $worktree, string $path, string $blob): bool
{
    $directory = $worktree ?? $root;
    $file = $directory . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $path);
    $resolved = realpath($file);
    if ($resolved === false || !onmyojiPathWithin($resolved, $directory) || is_link($file) || !is_file($file)) {
        return false;
    }

    $location = $worktree === null ? [] : ['-C', $worktree];
    $raw = updateGit($root, [...$location, 'hash-object', '--no-filters', '--', $path], 15);
    if ($raw['code'] !== 0) {
        return false;
    }
    if (trim($raw['stdout']) !== $blob && !updateLocalUsesOnlyLineEndingConversion($root, $location, $path)) {
        return false;
    }

    $filtered = updateGit($root, [...$location, 'hash-object', '--path=' . $path, '--', $path], 15);
    return $filtered['code'] === 0 && trim($filtered['stdout']) === $blob;
}

/** Limita a equivalência entre blobs diferentes à conversão LF/CRLF do Git. */
function updateLocalUsesOnlyLineEndingConversion(string $root, array $location, string $path): bool
{
    $result = updateGit($root, [...$location, 'check-attr', '-z', '--all', '--', $path]);
    $fields = explode("\0", $result['stdout']);
    if ($result['code'] !== 0 || (count($fields) - 1) % 3 !== 0) {
        return false;
    }
    for ($i = 1, $count = count($fields); $i < $count; $i += 3) {
        if (in_array($fields[$i], ['filter', 'ident', 'working-tree-encoding'], true)) {
            return false;
        }
    }
    return true;
}

/** Atualiza os metadados do índice sem alterar os arquivos ou o conteúdo preparado. */
function updateRefreshLocalIndex(string $root, string $branch, string $head, array $snapshot): void
{
    if ($snapshot['indexRefreshPaths'] === []) {
        return;
    }
    $result = updateGit($root, ['rev-parse', '--path-format=absolute', '--git-path', 'index']);
    $index = rtrim($result['stdout'], "\r\n");
    $temporary = updateDirectory($root) . DIRECTORY_SEPARATOR . 'refresh-index-' . bin2hex(random_bytes(12));
    $hooks = 'core.hooksPath=' . $temporary . '-hooks';
    $lock = $index . '.lock';
    $handle = $result['code'] === 0 && is_file($index) && !is_link($index) ? @fopen($lock, 'x+b') : false;
    if ($handle === false) {
        throw new RuntimeException('O índice do Git está ocupado ou indisponível. Recarregue a página para tentar novamente.');
    }

    try {
        clearstatcache(true, $index);
        $original = @stat($index);
        // O Git usa o horário do índice para reconferir entradas gravadas no mesmo instante.
        if ($original === false || !@copy($index, $temporary) || !@touch($temporary, $original['mtime'])) {
            throw new RuntimeException('Não foi possível preparar a atualização dos metadados do índice do Git.');
        }
        if (PHP_OS_FAMILY !== 'Windows') {
            @chmod($temporary, 0600);
        }
        $current = updateLocalSnapshot($root, index: $temporary);
        if ($current['revision'] !== $snapshot['revision'] || $current['blocked'] !== null) {
            throw new RuntimeException('As alterações locais mudaram. Recarregue a página antes de continuar.');
        }
        if ($current['indexRefreshPaths'] === []) {
            return;
        }

        $before = updateGit($root, ['-c', $hooks, 'write-tree'], 15, $temporary);
        foreach (array_chunk($current['indexRefreshPaths'], 8) as $paths) {
            if (updateGit($root, ['-c', $hooks, '--literal-pathspecs', 'add', '--', ...$paths], 30, $temporary)['code'] !== 0) {
                throw new RuntimeException('O Git não conseguiu atualizar os metadados do índice.');
            }
        }
        $after = updateGit($root, ['-c', $hooks, 'write-tree'], 15, $temporary);
        if ($before['code'] !== 0 || $after['code'] !== 0 || !updateObjectId(trim($before['stdout']))) {
            throw new RuntimeException('Não foi possível conferir o conteúdo preparado no índice do Git.');
        }
        $updated = updateLocalSnapshot($root, index: $temporary);
        if ($after['stdout'] !== $before['stdout'] || $current['revision'] !== $updated['revision']
            || $updated['indexRefreshPaths'] !== [] || $updated['blocked'] !== null
            || updateBranch($root) !== $branch || updateCommit($root, 'HEAD') !== $head) {
            throw new RuntimeException('As alterações locais mudaram. Recarregue a página antes de continuar.');
        }

        $source = @fopen($temporary, 'rb');
        if ($source === false) {
            throw new RuntimeException('Não foi possível ler o índice atualizado do Git.');
        }
        try {
            $size = fstat($source);
            $copied = stream_copy_to_stream($source, $handle);
            if ($size === false || $copied !== $size['size'] || !fflush($handle) || !fsync($handle)) {
                throw new RuntimeException('Não foi possível gravar os metadados atualizados do Git.');
            }
        } finally {
            fclose($source);
        }
        fclose($handle);
        if (!@touch($lock, $size['mtime'])) {
            throw new RuntimeException('Não foi possível preservar o horário de verificação do índice do Git.');
        }
        clearstatcache(true, $index);
        $latest = @stat($index);
        $indexMetadata = array_flip(['dev', 'ino', 'mode', 'size', 'mtime', 'ctime']);
        if ($latest === false || is_link($index)
            || array_intersect_key($original, $indexMetadata) !== array_intersect_key($latest, $indexMetadata)) {
            throw new RuntimeException('O índice do Git mudou. Recarregue a página antes de continuar.');
        }
        if (PHP_OS_FAMILY !== 'Windows') {
            if (!@chmod($lock, $original['mode'] & 0777)) {
                throw new RuntimeException('Não foi possível preservar as permissões do índice do Git.');
            }
        }
        if (!@rename($lock, $index)) {
            throw new RuntimeException('Não foi possível substituir o índice do Git.');
        }
        $lock = null;
    } finally {
        if (is_resource($handle)) {
            fclose($handle);
        }
        if ($lock !== null) {
            @unlink($lock);
        }
        @unlink($temporary);
        @unlink($temporary . '.lock');
    }
}

function updateLocalDisplayPath(string $path): string
{
    $display = preg_replace_callback('/[\x00-\x1f\x7f]/', static fn (array $match): string => sprintf('\\x%02X', ord($match[0])), $path);
    return json_decode(json_encode($display, JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR), true, 2, JSON_THROW_ON_ERROR);
}

function updateLocalFingerprint(string $root, string $relative): string
{
    $path = $root . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $relative);
    if (is_link($path)) {
        $target = @readlink($path);
        if ($target !== false) {
            return 'link:' . hash('sha256', $target);
        }
    } elseif (is_file($path)) {
        $mode = @fileperms($path);
        $digest = @hash_file('sha256', $path);
        if ($mode !== false && $digest !== false) {
            return 'file:' . ($mode & 0111) . ':' . $digest;
        }
    }
    throw new RuntimeException('Não foi possível ler o arquivo local ' . updateLocalDisplayPath($relative) . '. Confira o arquivo antes de atualizar.');
}

function updateReadLocalJournal(string $root): ?array
{
    $path = updateWindowsRecoveryPath($root, false, WEBUI_UPDATE_LOCAL_STATE);
    if ($path === null || !file_exists($path)) {
        return null;
    }
    $raw = is_file($path) ? @file_get_contents($path, false, null, 0, 4097) : false;
    $state = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 5) : null;
    if (!is_array($state) || !in_array($state['phase'] ?? null, ['preparing', 'prepared', 'saved', 'committing', 'conflict', 'restoring', 'applied'], true)
        || !is_string($state['id'] ?? null) || !preg_match('/\A[a-f0-9]{32}\z/', $state['id'])
        || !is_string($state['branch'] ?? null) || !str_starts_with($state['branch'], 'refs/heads/')) {
        return [];
    }
    foreach (['before', 'target'] as $key) {
        if (!is_string($state[$key] ?? null) || !updateObjectId($state[$key])) {
            return [];
        }
    }
    if (!is_string($state['stash'] ?? null) || ($state['stash'] !== '' && !updateObjectId($state['stash']))
        || !is_string($state['snapshot'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $state['snapshot'])) {
        return [];
    }
    if ($state['phase'] === 'committing' && ($state['stash'] === '' || !is_string($state['commitHead'] ?? null)
        || !updateObjectId($state['commitHead']))) {
        return [];
    }
    if ($state['phase'] === 'applied' || isset($state['restoreHead']) || isset($state['restoreRevision'])) {
        if (!is_string($state['restoreHead'] ?? null) || !updateObjectId($state['restoreHead'])
            || !is_string($state['restoreRevision'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $state['restoreRevision'])) {
            return [];
        }
    }
    return $state;
}

function updatePreparedLocalBackup(string $root, ?array $journal): bool
{
    return ($journal['phase'] ?? '') === 'prepared' && $journal['stash'] !== '' && $journal['target'] === $journal['before']
        && updateCommit($root, WEBUI_UPDATE_LOCAL_REF . $journal['id']) === $journal['stash']
        && updateLocalBackup($root, $journal) === $journal['stash'];
}

/** Um stash já confirmado só segue para o merge no mesmo checkout limpo. */
function updatePreparedLocalStash(string $root, ?array $journal): ?array
{
    if (!updatePreparedLocalBackup($root, $journal) || updateBranch($root) !== $journal['branch']
        || updateCommit($root, 'HEAD') !== $journal['before']
        || updateWorktreeBlocker($root, $journal['branch'], allowIndexRefresh: true) !== null) {
        return null;
    }
    return $journal;
}

/** Vincula a cópia existente à revisão aprovada, no início da execução do merge. */
function updateUsePreparedLocalStash(string $root, array $journal, string $target): void
{
    if (!updateObjectId($target) || updateReadLocalJournal($root) !== $journal
        || updatePreparedLocalStash($root, $journal) === null) {
        throw new RuntimeException('A cópia das alterações locais mudou. Recarregue a página antes de atualizar.');
    }
    $journal['phase'] = 'saved';
    $journal['target'] = $target;
    updateWriteLocalJournal($root, $journal);
}

function updateWriteLocalJournal(string $root, array $state, string $relative = WEBUI_UPDATE_LOCAL_STATE): void
{
    $path = updateWindowsRecoveryPath($root, true, $relative);
    $temporary = updateDirectory($root) . DIRECTORY_SEPARATOR . 'local-' . bin2hex(random_bytes(12));
    $raw = json_encode($state, JSON_THROW_ON_ERROR | JSON_INVALID_UTF8_SUBSTITUTE);
    $handle = @fopen($temporary, 'xb');
    if ($handle === false) {
        throw new RuntimeException('Não foi possível preparar o registro da preservação Git.');
    }
    try {
        $saved = @fwrite($handle, $raw) === strlen($raw) && @fflush($handle) && @fsync($handle);
        fclose($handle);
        if (!$saved || !@rename($temporary, $path)) {
            throw new RuntimeException('Não foi possível guardar o registro da preservação Git.');
        }
    } finally {
        @unlink($temporary);
    }
}

function updateClearLocalJournal(string $root, string $relative = WEBUI_UPDATE_LOCAL_STATE): void
{
    $path = updateWindowsRecoveryPath($root, false, $relative);
    if ($path !== null && file_exists($path) && !@unlink($path)) {
        throw new RuntimeException('Não foi possível encerrar o registro da preservação Git.');
    }
}

function updateLocalBackup(string $root, array $state): ?string
{
    if ($state === []) {
        return null;
    }
    $ref = updateCommit($root, WEBUI_UPDATE_LOCAL_REF . $state['id']);
    if ($ref === null) {
        $marker = 'onmyoji-web-update-' . $state['id'];
        $reflog = updateGit($root, ['log', '-g', '-n', '128', '--format=%H%x00%s', '-z', 'refs/stash']);
        if ($reflog['code'] === 0) {
            $entries = explode("\0", $reflog['stdout']);
            for ($i = 1, $end = count($entries); $i < $end; $i += 2) {
                if (str_ends_with($entries[$i], ': ' . $marker) && updateObjectId($entries[$i - 1])) {
                    $ref = $entries[$i - 1];
                    break;
                }
            }
        }
    }
    return $ref !== null && ($state['stash'] === '' || $ref === $state['stash'])
        && updateCommit($root, $ref . '^1') === $state['before'] && updateCommit($root, $ref . '^2') !== null ? $ref : null;
}

function updatePinLocalBackup(string $root, array $state, string $stash): void
{
    $ref = WEBUI_UPDATE_LOCAL_REF . $state['id'];
    if (updateCommit($root, $ref) !== $stash
        && updateGit($root, ['update-ref', $ref, $stash, str_repeat('0', strlen($stash))])['code'] !== 0) {
        throw new RuntimeException('Não foi possível fixar a cópia local das alterações no Git.');
    }
}

function updateSaveLocalBackup(string $root, string $branch, string $head, string $target, string $snapshot): array
{
    if (updateGit($root, ['check-ignore', '--quiet', '--', WEBUI_UPDATE_LOCAL_STATE])['code'] !== 0
        || updateGit($root, ['check-ignore', '--quiet', '--', WEBUI_UPDATE_DIRECTORY . '/check.json'])['code'] !== 0) {
        throw new RuntimeException('A área temporária e o estado da atualização precisam ser ignorados pelo Git.');
    }
    $state = ['phase' => 'preparing', 'id' => bin2hex(random_bytes(16)), 'branch' => $branch, 'before' => $head,
        'target' => $target, 'stash' => '', 'snapshot' => $snapshot];
    $identity = updateGitIdentityArguments($root);
    if (updateBranch($root) !== $branch || updateCommit($root, 'HEAD') !== $head
        || updateWorktreeStructuralBlocker($root, $branch) !== null || updateLocalSnapshot($root)['revision'] !== $snapshot) {
        throw new RuntimeException('As alterações locais mudaram. Recarregue a página antes de continuar.');
    }
    updateWriteLocalJournal($root, $state);
    $marker = 'onmyoji-web-update-' . $state['id'];
    $failed = false;
    try {
        // O Git já ignora a área temporária, conforme verificado antes de iniciar o backup.
        $exclusions = updateLocalRuntimeExclusions($root);
        $paths = $exclusions === [] ? [] : ['--', '.', ...$exclusions];
        $failed = updateGit($root, [...$identity, 'stash', 'push', '--include-untracked', '--message', $marker,
            ...$paths], 30)['code'] !== 0;
    } catch (RuntimeException) {
        $failed = true;
    }
    $stash = updateLocalBackup($root, $state);
    if ($stash === null) {
        updateClearLocalJournal($root);
        throw new RuntimeException('O Git não conseguiu guardar as alterações locais. A atualização foi interrompida.');
    }
    updatePinLocalBackup($root, $state, $stash);
    $state['phase'] = 'saved';
    $state['stash'] = $stash;
    updateWriteLocalJournal($root, $state);
    if ($failed || updateBranch($root) !== $branch || updateCommit($root, 'HEAD') !== $head || updateWorktreeBlocker($root, $branch) !== null) {
        throw new RuntimeException('O Git guardou uma cópia das alterações e interrompeu a atualização. Confira a recuperação na Web UI.');
    }
    return $state;
}

function updateLocalRestoreHead(string $root, array $state): ?string
{
    if ($state === [] || $state['phase'] === 'applied' || updateBranch($root) !== $state['branch']
        || updateWorktreeBlocker($root, $state['branch'], allowIndexRefresh: true) !== null) {
        return null;
    }
    $head = updateCommit($root, 'HEAD');
    if ($state['phase'] === 'restoring') {
        return ($state['restoreHead'] ?? null) === $head ? $head : null;
    }
    if ($state['phase'] === 'committing' && $head !== $state['before']) {
        return null;
    }
    if ($head === null || ($head !== $state['before']
        && (updateGit($root, ['merge-base', '--is-ancestor', $state['before'], $head])['code'] !== 0
            || updateGit($root, ['merge-base', '--is-ancestor', $state['target'], $head])['code'] !== 0))) {
        return null;
    }
    return $head;
}

function updateLocalRestorationMatches(string $root, array $state, ?string $head): bool
{
    if ($head === null || !in_array($state['phase'] ?? '', ['restoring', 'applied'], true)
        || ($state['restoreHead'] ?? null) !== $head || updateBranch($root) !== $state['branch']
        || updateWorktreeStructuralBlocker($root, $state['branch']) !== null) {
        return false;
    }
    $snapshot = updateLocalSnapshot($root);
    return $snapshot['blocked'] === null && $snapshot['revision'] === $state['restoreRevision'];
}

function updateLocalPreparationUnstarted(string $root, array $state): bool
{
    return $state !== [] && $state['phase'] === 'preparing' && $state['stash'] === ''
        && updateBranch($root) === $state['branch'] && updateCommit($root, 'HEAD') === $state['before']
        && updateWorktreeStructuralBlocker($root, $state['branch']) === null
        && updateLocalSnapshot($root)['revision'] === $state['snapshot'];
}

function updateLocalCommittedHead(string $root, array $state): ?string
{
    if (($state['phase'] ?? '') !== 'committing' || updateBranch($root) !== $state['branch']
        || updateWorktreeStructuralBlocker($root, $state['branch']) !== null
        || updateCommit($root, 'HEAD') !== $state['commitHead']
        || updateCommit($root, $state['commitHead'] . '^1') !== $state['before']
        || updateCommit($root, $state['commitHead'] . '^2') !== null) {
        return null;
    }
    return $state['commitHead'];
}

function updateDescribeLocalRecovery(string $root, array $state, bool $runtimePending): array
{
    $stash = updateLocalBackup($root, $state);
    $head = $stash === null ? null : updateLocalRestoreHead($root, $state);
    $current = $stash !== null && isset($state['restoreHead']) ? updateCommit($root, 'HEAD') : null;
    $applied = updateLocalRestorationMatches($root, $state, $current);
    if ($applied) {
        $head = $current;
    }
    $unstarted = $stash === null && updateLocalPreparationUnstarted($root, $state);
    if ($unstarted) {
        $head = $state['before'];
    }
    $committed = updateLocalCommittedHead($root, $state);
    $head = $committed ?? $head;
    $phase = $head === null ? 'manual' : ($state['phase'] === 'conflict' ? 'conflict' : 'restore');
    $message = match ($phase) {
        'restore' => match (true) {
            $unstarted => 'A preservação foi interrompida antes do stash. Os arquivos locais continuam no lugar.',
            $applied => 'As alterações locais foram restauradas. Conclua a recuperação para encerrar a operação.',
            $committed !== null => 'O commit local foi concluído. Encerre a recuperação para continuar.',
            default => 'As alterações locais estão guardadas no Git e podem ser restauradas.',
        },
        'conflict' => 'O Git encontrou conflitos na simulação da restauração. A cópia foi preservada e os arquivos da instância não foram alterados pela tentativa.',
        default => ($state['phase'] ?? '') === 'prepared' && $stash !== null
            ? 'O checkout mudou após o stash. Mantenha a cópia no Git antes de preservar novos arquivos, ou volte ao checkout limpo para restaurá-la.'
            : 'O estado atual do Git precisa ser conferido antes de restaurar as alterações locais.',
    };
    return ['revision' => hash('sha256', json_encode([$state, $head, $stash, $runtimePending], JSON_THROW_ON_ERROR | JSON_INVALID_UTF8_SUBSTITUTE)),
        'phase' => $phase, 'message' => $message, 'stash' => $stash ?? '',
        'canRestore' => !$runtimePending && $head !== null, 'canKeep' => !$runtimePending && $stash !== null];
}

function updateRemoveLocalBackup(string $root, array $state): bool
{
    $stash = $state['stash'];
    $ref = WEBUI_UPDATE_LOCAL_REF . $state['id'];
    try {
        $entries = updateGit($root, ['log', '-g', '-n', '2', '--format=%H', '-z', 'refs/stash']);
        // A remoção com verificação do objeto só é segura se o reflog não contém outros stashes.
        if ($entries['code'] !== 0 || $entries['stdout'] !== $stash . "\0"
            || updateGit($root, ['update-ref', '-d', 'refs/stash', $stash])['code'] !== 0) {
            return false;
        }
        return updateGit($root, ['update-ref', '-d', $ref, $stash])['code'] === 0;
    } catch (RuntimeException) {
        return false;
    }
}

function updateTestLocalRestore(string $root, string $head, string $stash): ?string
{
    $base = updateDirectory($root);
    $directory = $base . DIRECTORY_SEPARATOR . 'restore-' . bin2hex(random_bytes(12));
    $ready = @mkdir($directory, 0700) ? realpath($directory) : false;
    if ($ready === false || !updateSamePath($ready, $directory)) {
        throw new RuntimeException('Não foi possível preparar a simulação de restauração das alterações.');
    }
    try {
        $hooks = 'core.hooksPath=' . $base . DIRECTORY_SEPARATOR . 'preview-hooks-disabled';
        if (updateGit($root, ['-c', $hooks, 'worktree', 'add', '--detach', '--quiet', $directory, $head], 30)['code'] !== 0) {
            throw new RuntimeException('Não foi possível preparar a árvore temporária para testar a restauração.');
        }
        if (updateGit($root, ['-c', $hooks, '-C', $directory, 'stash', 'apply', '--index', $stash], 30)['code'] !== 0) {
            return null;
        }
        $added = updateGit($root, ['-C', $directory, 'diff', '--no-ext-diff', '--no-renames', '--diff-filter=A', '--name-only', '-z', $head]);
        if ($added['code'] !== 0) {
            throw new RuntimeException('Não foi possível conferir o destino dos arquivos restaurados.');
        }
        updateCheckAddedDestinations($root, $added['stdout']);
        $snapshot = updateLocalSnapshot($root, $directory);
        return $snapshot['blocked'] === null ? $snapshot['revision'] : null;
    } finally {
        clearstatcache(true, $directory);
        $resolved = realpath($directory);
        if ($resolved !== false && updateSamePath($resolved, $directory) && updateSamePath(dirname($resolved), $base)) {
            updateGit($root, ['worktree', 'remove', '--force', $directory], 20);
            @rmdir($directory);
        }
    }
}

/** Mantém o registro da restauração enquanto o daemon ainda precisa voltar. */
function updateFinishLocalPreservation(string $root, string $message, bool $deferCleanup = false, bool $retryConflict = false): string
{
    $state = updateReadLocalJournal($root);
    if ($state === null) {
        return $message;
    }
    if (updateLocalCommittedHead($root, $state) !== null) {
        updateClearLocalJournal($root);
        return $message . ' O commit local foi concluído.'
            . (updateRemoveLocalBackup($root, $state) ? '' : ' A cópia também permanece no Git.');
    }
    $stash = updateLocalBackup($root, $state);
    if ($stash === null && updateLocalPreparationUnstarted($root, $state)) {
        updateClearLocalJournal($root);
        return $message . ' As alterações locais continuam no lugar.';
    }
    if ($stash !== null && updateLocalRestorationMatches($root, $state, updateCommit($root, 'HEAD'))) {
        return $deferCleanup ? $message : updateCompleteLocalRestoration($root, $state, $message);
    }
    if (($state['phase'] ?? '') === 'conflict' && !$retryConflict) {
        throw new UpdateLocalRestoreConflict('As alterações locais continuam guardadas. A restauração em teste encontrou um conflito ou não pôde ser concluída.');
    }
    $head = $stash === null ? null : updateLocalRestoreHead($root, $state);
    if ($head === null) {
        throw new RuntimeException('A restauração das alterações locais exige conferir o estado do Git na Web UI.');
    }
    updatePinLocalBackup($root, $state, $stash);
    $state['stash'] = $stash;
    $untracked = updateCommit($root, $stash . '^3');
    try {
        if ($untracked !== null) {
            updateCheckAddedPaths($root, $head, $untracked);
        }
        $expected = updateTestLocalRestore($root, $head, $stash);
    } catch (RuntimeException) {
        $expected = null;
    }
    if ($expected === null) {
        $state['phase'] = 'conflict';
        updateWriteLocalJournal($root, $state);
        throw new UpdateLocalRestoreConflict('As alterações locais continuam guardadas. A restauração em teste encontrou um conflito ou não pôde ser concluída.');
    }
    if (updateLocalRestoreHead($root, $state) !== $head) {
        throw new RuntimeException('O estado do Git mudou durante a simulação. Recarregue a página para restaurar.');
    }
    updateRefreshLocalIndex($root, $state['branch'], $head, updateLocalSnapshot($root));
    updateRequireCleanWorktree($root, $state['branch']);
    $state['phase'] = 'restoring';
    $state['restoreHead'] = $head;
    $state['restoreRevision'] = $expected;
    updateWriteLocalJournal($root, $state);
    if (updateGit($root, ['stash', 'apply', '--index', $stash], 30)['code'] !== 0) {
        throw new RuntimeException('O Git não concluiu a restauração. A cópia das alterações continua disponível na Web UI.');
    }
    if (!updateLocalRestorationMatches($root, $state, updateCommit($root, 'HEAD'))) {
        throw new RuntimeException('Os arquivos locais divergiram da simulação. A cópia das alterações continua disponível na Web UI.');
    }
    if ($deferCleanup) {
        $state['phase'] = 'applied';
        updateWriteLocalJournal($root, $state);
        return $message;
    }
    return updateCompleteLocalRestoration($root, $state, $message);
}

function updateCompleteLocalRestoration(string $root, array $state, string $message): string
{
    updateClearLocalJournal($root);
    return $message . (updateRemoveLocalBackup($root, $state)
        ? ' Alterações locais restauradas.' : ' Alterações locais restauradas. A cópia também permanece no Git.');
}

function updateGitIdentityArguments(string $root): array
{
    if (updateGit($root, ['var', 'GIT_AUTHOR_IDENT'])['code'] === 0 && updateGit($root, ['var', 'GIT_COMMITTER_IDENT'])['code'] === 0) {
        return [];
    }
    $arguments = [];
    foreach (['user.name' => 'Shikigami', 'user.email' => 'shikigami@localhost'] as $key => $fallback) {
        $configured = updateGit($root, ['config', '--get', $key]);
        if ($configured['code'] !== 0 || trim($configured['stdout']) === '') {
            array_push($arguments, '-c', $key . '=' . $fallback);
        }
    }
    return $arguments;
}

function updateCommitLocalPreservation(
    string $root,
    array $state,
    string $message,
    ?string $approvedTree = null,
    ?array $publication = null,
): array
{
    $index = updateDirectory($root) . DIRECTORY_SEPARATOR . 'index-' . $state['id'];
    $stash = $state['stash'];
    try {
        // O stash reúne os arquivos rastreados na sua árvore e os novos no terceiro pai.
        $read = updateGit($root, ['read-tree', $stash], 15, $index);
        $untracked = updateCommit($root, $stash . '^3');
        if ($read['code'] !== 0 || ($untracked !== null && updateGit($root, ['read-tree', '--prefix=', $untracked], 15, $index)['code'] !== 0)) {
            throw new RuntimeException('O Git não conseguiu preparar os arquivos para o commit local.');
        }
        $write = updateGit($root, ['write-tree'], 15, $index);
        $tree = trim($write['stdout']);
        $beforeTree = updateGit($root, ['rev-parse', $state['before'] . '^{tree}']);
        if ($write['code'] !== 0 || !updateObjectId($tree) || $beforeTree['code'] !== 0
            || !updateObjectId(trim($beforeTree['stdout']))) {
            throw new RuntimeException('Não foi possível conferir o conteúdo do commit local.');
        }
        if (trim($beforeTree['stdout']) === $tree || ($approvedTree !== null && $tree !== $approvedTree)) {
            throw new RuntimeException('O conteúdo preparado mudou durante a operação. Revise os arquivos e tente novamente.');
        }
        $commit = updateGit($root, [...updateGitIdentityArguments($root), 'commit-tree', $tree, '-p', $state['before'], '--no-gpg-sign', '-m', $message], 20);
        $oid = trim($commit['stdout']);
        if ($commit['code'] !== 0 || !updateObjectId($oid)) {
            throw new RuntimeException('Não foi possível criar o commit local.');
        }
        updateRequireMergeReady($root, $state['branch'], $state['before'], $tree);
        if ($publication !== null) {
            updateRequirePublicationDestination($root, $publication);
        }
        $state['phase'] = 'committing';
        $state['commitHead'] = $oid;
        updateWriteLocalJournal($root, $state);
        if ($publication !== null) {
            // Grava a tentativa exata antes de avançar a branch. Uma tentativa
            // interrompida só pode ser retomada se este commit virou o HEAD.
            $publication['head'] = $oid;
            updateWriteLocalJournal($root, $publication, WEBUI_UPDATE_PUBLISH_STATE);
        }
        updateMerge($root, $state['branch'], $state['before'], $oid, true);
    } finally {
        @unlink($index);
    }
    updateClearLocalJournal($root);
    return ['head' => $oid, 'backupKept' => !updateRemoveLocalBackup($root, $state)];
}

function updateRequireLocalRecovery(string $root, string $revision): array
{
    updateRequireNoLocalJob($root);
    $state = updateReadLocalJournal($root);
    if ($state === null) {
        throw new RuntimeException('A cópia exibida mudou. Recarregue a página antes de continuar.');
    }
    $description = updateDescribeLocalRecovery($root, $state, updateWindowsReadRecovery($root) !== null);
    if (!hash_equals($description['revision'], $revision)) {
        throw new RuntimeException('A cópia exibida mudou. Recarregue a página antes de continuar.');
    }
    return [$state, $description];
}

function resumeLocalUpdate(string $root, string $revision): string
{
    return updateWithLock($root, static function () use ($root, $revision): string {
        [, $description] = updateRequireLocalRecovery($root, $revision);
        if (!$description['canRestore']) {
            throw new RuntimeException('A restauração das alterações locais ainda não está disponível.');
        }
        return updateFinishLocalPreservation($root, 'Recuperação concluída.', retryConflict: true);
    });
}

function keepLocalUpdateBackup(string $root, string $revision): string
{
    return updateWithLock($root, static function () use ($root, $revision): string {
        [$state, $description] = updateRequireLocalRecovery($root, $revision);
        if (!$description['canKeep']) {
            throw new RuntimeException('A cópia local das alterações ainda não pode ser confirmada.');
        }
        updatePinLocalBackup($root, $state, $description['stash']);
        updateClearLocalJournal($root);
        return 'A cópia das alterações foi mantida no Git em ' . WEBUI_UPDATE_LOCAL_REF . $state['id'] . '.';
    });
}

function updateLocalPrivatePath(string $path): bool
{
    $path = strtolower($path);
    foreach ([...WEBUI_UPDATE_LEGACY_RUNTIME, ...array_keys(WEBUI_UPDATE_DIRECTORY_MOVES)] as $runtime) {
        if ($path === $runtime || str_starts_with($path, $runtime . '/')) {
            return true;
        }
    }
    return preg_match(
        '~\A(?:tmp|state|logs?|venv|skills|plugins|cache|thread-writer-locks|\.codex)(?:/|\z)'
        . '|\Ashikigami-miniapps/[^/]+/(?:data|tmp|state)(?:/|\z)'
        . '|\Aconfigs/daemon/services/mini-apps/(?:registry|catalog)\.sqlite3(?:-shm|-wal|-journal)?\z'
        . '|\Aconfigs/daemon/services/task-scheduler/schedules/onmyoji-email-[a-z0-9_-]+\.toml\z'
        . '|\A[^/]+\.(?:sqlite3?(?:-shm|-wal|-journal)?|config\.toml|bak(?:\.[^/]*)?)\z~',
        $path,
    ) === 1 || isset(WEBUI_UPDATE_FILE_MOVES[$path]);
}

function updateLocalPrivateWriteBlocker(): string
{
    return 'A revisão inclui arquivo privado ou operacional. Retire esses arquivos do controle de versão antes de preservar as alterações.';
}

/** Mantém a proteção de arquivos da base e deixa a seleção de configs a cargo do Git. */
function updateLocalPublishPathBlocker(array $snapshot, ?string $root = null): ?string
{
    if ($snapshot['privateWrites'] !== []) {
        return updateLocalPrivateWriteBlocker();
    }
    $paths = array_values(array_unique(array_filter($snapshot['paths'], static fn (string $path): bool => $path !== '')));
    foreach ($paths as $path) {
        if (in_array(strtolower($path), WEBUI_UPDATE_PROTECTED_SETUP, true)) {
            return 'A revisão inclui arquivo protegido do Onmyōji. Confira os arquivos no Git local antes de publicar.';
        }
    }
    if ($root !== null) {
        $paths = array_values(array_filter($paths, static fn (string $path): bool => !str_starts_with(strtolower($path), 'configs/')));
        foreach (array_chunk($paths, 20) as $chunk) {
            $attributes = updateGit($root, ['check-attr', '-z', 'merge', '--', ...$chunk], 15);
            $values = explode("\0", $attributes['stdout']);
            if ($attributes['code'] !== 0 || count($values) !== 3 * count($chunk) + 1) {
                throw new RuntimeException('Não foi possível conferir quais arquivos são protegidos pelo Onmyōji.');
            }
            for ($index = 2; $index < count($values); $index += 3) {
                if ($values[$index] === 'shikigami-upstream') {
                    return 'A revisão inclui arquivo protegido do Onmyōji. Confira os arquivos no Git local antes de publicar.';
                }
            }
        }
    }
    return null;
}

function updateBuildLocalCommitTree(string $root, string $head, bool $publish): string
{
    $index = updateDirectory($root) . DIRECTORY_SEPARATOR . 'commit-index-' . bin2hex(random_bytes(12));
    try {
        $staged = updateGit($root, ['write-tree'], 15);
        $base = trim($staged['stdout']);
        if ($staged['code'] !== 0 || !updateObjectId($base)
            || updateGit($root, ['read-tree', $base], 15, $index)['code'] !== 0
            || updateGit($root, ['add', '-A', '--', '.', ...updateLocalRuntimeExclusions($root)], 30, $index)['code'] !== 0) {
            throw new RuntimeException('O Git não conseguiu preparar a revisão sem alterar a área de preparação da instância.');
        }
        $result = updateGit($root, ['write-tree'], 15, $index);
        $tree = trim($result['stdout']);
        if ($result['code'] !== 0 || !updateObjectId($tree)) {
            throw new RuntimeException('Não foi possível conferir o conteúdo do commit local.');
        }
        $diff = updateGit($root, ['diff', '--no-ext-diff', '--no-renames', '--name-status', '-z', $head, $tree], 15);
        if ($diff['code'] !== 0) {
            throw new RuntimeException('Não foi possível conferir as diferenças do commit local.');
        }
        if ($diff['stdout'] === '') {
            throw new RuntimeException('O conteúdo final é igual ao commit atual. Revise separadamente a área de preparação e a cópia de trabalho.');
        }
        $entries = explode("\0", $diff['stdout']);
        $changes = ['paths' => [], 'privateWrites' => []];
        for ($entry = 0, $count = count($entries) - 1; $entry < $count; $entry += 2) {
            $status = $entries[$entry];
            $path = $entries[$entry + 1];
            $changes['paths'][] = $path;
            if ($status !== 'D' && updateLocalPrivatePath($path)) {
                $changes['privateWrites'][] = $path;
            }
        }
        if ($changes['privateWrites'] !== []) {
            throw new RuntimeException(updateLocalPrivateWriteBlocker());
        }
        if (!$publish) {
            return $tree;
        }
        $blocker = updateLocalPublishPathBlocker($changes, $root);
        if ($blocker !== null) {
            throw new RuntimeException($blocker);
        }
        $entries = updateGit($root, ['ls-tree', '-r', '--name-only', '-z', $tree], 15);
        if ($entries['code'] !== 0) {
            throw new RuntimeException('Não foi possível conferir os arquivos locais da árvore a publicar.');
        }
        foreach (explode("\0", $entries['stdout']) as $path) {
            if (updateLocalPrivatePath($path)) {
                if (in_array($path, ['tmp/.gitkeep', 'state/.gitkeep', 'venv/.gitkeep'], true)) {
                    $placeholder = updateBlob($root, $tree, $path);
                    if ($placeholder !== null && trim($placeholder) === '') {
                        continue;
                    }
                }
                throw new RuntimeException('A árvore que seria publicada contém arquivo privado ou operacional. Confira o histórico no Git local.');
            }
        }
        return $tree;
    } finally {
        @unlink($index);
    }
}

/** null indica ausência. Um registro ilegível impede nova publicação automática. */
function updateReadPendingPublish(string $root): ?array
{
    $path = updateWindowsRecoveryPath($root, false, WEBUI_UPDATE_PUBLISH_STATE);
    if ($path === null || !file_exists($path)) {
        return null;
    }
    $raw = is_file($path) ? @file_get_contents($path, false, null, 0, 4097) : false;
    $pending = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 4) : null;
    if (!is_array($pending) || ($pending['version'] ?? null) !== 1
        || !is_string($pending['id'] ?? null) || !preg_match('/\A[a-f0-9]{32}\z/', $pending['id'])
        || !is_string($pending['branch'] ?? null) || !str_starts_with($pending['branch'], 'refs/heads/')
        || !is_string($pending['ref'] ?? null) || !str_starts_with($pending['ref'], 'refs/heads/')) {
        throw new RuntimeException('O registro da publicação anterior precisa ser conferido no Git local.');
    }
    foreach (['head', 'before'] as $key) {
        if (!is_string($pending[$key] ?? null) || !updateObjectId($pending[$key])) {
            throw new RuntimeException('O registro da publicação anterior precisa ser conferido no Git local.');
        }
    }
    foreach (['fingerprint', 'snapshot'] as $key) {
        if (!is_string($pending[$key] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $pending[$key])) {
            throw new RuntimeException('O registro da publicação anterior precisa ser conferido no Git local.');
        }
    }
    return $pending;
}

function updateRequireNoLocalJob(string $root): void
{
    $job = updateReadJob($root);
    if (in_array($job['status'] ?? null, ['queued', 'running'], true)) {
        throw new RuntimeException('Já existe uma atualização em andamento.');
    }
}

function updateRequirePreservationReady(string $root, bool $retryPush = false): void
{
    if (!updateRepository($root)) {
        throw new RuntimeException('Esta instância não é a raiz de um repositório Git.');
    }
    updateRequireNoLocalJob($root);
    $journal = updateReadLocalJournal($root);
    if (updateWindowsReadRecovery($root) !== null || ($journal !== null && !($retryPush && updatePreparedLocalBackup($root, $journal)))) {
        throw new RuntimeException('Conclua a recuperação ou restaure as alterações guardadas antes de continuar.');
    }
}

function updateLocalRevision(string $branch, string $head, array $snapshot): string
{
    return hash('sha256', "local-preservation\0" . implode("\0", [$branch, $head, $snapshot['revision']]));
}

function updateReviewedLocalChanges(string $root): array
{
    $branch = updateBranch($root);
    $snapshot = updateLocalSnapshot($root);
    $blocker = updateWorktreeStructuralBlocker($root, $branch) ?? $snapshot['blocked'];
    if ($blocker !== null) {
        throw new RuntimeException($blocker);
    }
    $head = updateCommit($root, 'HEAD');
    if ($head === null || $snapshot['changes'] === []) {
        throw new RuntimeException('Não há alterações locais para preservar.');
    }
    return [$branch, $head, $snapshot];
}

function updateLocalCommitMessage(string $message): string
{
    if (strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message) || preg_match('//u', $message) !== 1) {
        throw new RuntimeException('Informe uma mensagem de commit válida, em uma linha de até 1000 bytes.');
    }
    $message = trim($message);
    return $message === '' ? WEBUI_UPDATE_LOCAL_COMMIT : $message;
}

function updateHandleInterruptedLocalPreservation(string $root, RuntimeException $failure, string $message): never
{
    if (updateReadLocalJournal($root) !== null) {
        try {
            updateFinishLocalPreservation($root, $message);
        } catch (RuntimeException) {
            throw new RuntimeException($failure->getMessage() . ' Confira a cópia das alterações na recuperação da Web UI.');
        }
    }
    throw $failure;
}

/** Preserva a revisão local sem fazer uma nova consulta ao remoto nem iniciar o merge. */
function preserveLocalUpdate(string $root, string $revision, string $preservation, string $commitMessage = ''): array
{
    if (!in_array($preservation, ['commit', 'stash'], true)) {
        throw new RuntimeException('Escolha como preservar as alterações locais.');
    }
    return updateWithLock($root, static function () use ($root, $revision, $preservation, $commitMessage): array {
        updateRequirePreservationReady($root);
        if (updatePendingPublish($root) !== null) {
            throw new RuntimeException('Conclua o envio pendente ao origin antes de preservar outras alterações.');
        }
        [$branch, $head, $snapshot] = updateReviewedLocalChanges($root);
        if (!hash_equals(updateLocalRevision($branch, $head, $snapshot), $revision)) {
            throw new RuntimeException('A revisão local mudou. Recarregue a página antes de preservar as alterações.');
        }
        $message = $preservation === 'commit' ? updateLocalCommitMessage($commitMessage) : '';
        if (updateSynchronizeGitignore($root)) {
            return ['status' => 'review', 'message' => WEBUI_UPDATE_GITIGNORE_REVIEW];
        }
        updateRefreshLocalIndex($root, $branch, $head, $snapshot);
        if ($preservation === 'commit') {
            $tree = updateBuildLocalCommitTree($root, $head, false);
        }
        try {
            $backup = updateSaveLocalBackup($root, $branch, $head, $head, $snapshot['revision']);
            if ($preservation === 'stash') {
                $backup['phase'] = 'prepared';
                updateWriteLocalJournal($root, $backup);
                return ['status' => 'stashed', 'message' => 'Alterações locais guardadas em stash para a etapa de atualização.'];
            }
            $commit = updateCommitLocalPreservation($root, $backup, $message, $tree);
            return ['status' => 'committed', 'message' => 'Alterações salvas em commit local.'
                . ($commit['backupKept'] ? ' A cópia também permanece no Git.' : '')];
        } catch (RuntimeException $failure) {
            updateHandleInterruptedLocalPreservation($root, $failure, 'Preservação interrompida.');
        }
    });
}

function updateRequirePublicationDestination(string $root, array $approval): array
{
    $destination = updateResolvePushDestination($root, $approval['branch']);
    if ($destination['ref'] !== $approval['ref'] || !hash_equals($approval['fingerprint'], $destination['fingerprint'])) {
        throw new RuntimeException('O destino da publicação mudou. Revise o origin antes de tentar novamente.');
    }
    return $destination;
}

function updateRequirePendingPublish(string $root, array $pending): array
{
    updateRequirePreservationReady($root, true);
    if (updateBranch($root) !== $pending['branch'] || updateCommit($root, 'HEAD') !== $pending['head']
        || updateCommit($root, $pending['head'] . '^1') !== $pending['before']
        || updateCommit($root, $pending['head'] . '^2') !== null) {
        throw new RuntimeException('A branch ou o commit mudou. Revise o histórico antes de publicar novamente.');
    }
    $blocker = updateWorktreeStructuralBlocker($root, $pending['branch']);
    if ($blocker !== null) {
        throw new RuntimeException($blocker);
    }
    return updateRequirePublicationDestination($root, $pending);
}

function updatePendingPublishRevision(array $pending): string
{
    return hash('sha256', "pending-publish\0" . implode("\0", [
        $pending['id'], $pending['branch'], $pending['ref'], $pending['before'],
        $pending['head'], $pending['snapshot'], $pending['fingerprint'],
    ]));
}

/** Exibe nova tentativa somente enquanto o commit e o destino seguem confirmados. */
function updatePendingPublish(string $root): ?array
{
    $pending = updateReadPendingPublish($root);
    if ($pending === null) {
        return null;
    }
    try {
        updateRequirePendingPublish($root, $pending);
    } catch (RuntimeException) {
        return null;
    }
    return ['revision' => updatePendingPublishRevision($pending)];
}

function updateSendPendingPublish(string $root, array $pending): array
{
    try {
        $destination = updateRequirePendingPublish($root, $pending);
        $push = updateGit($root, updateOriginPushArguments($destination, $pending['head']), 90);
    } catch (RuntimeException) {
        $push = ['code' => -1];
    }
    if ($push['code'] !== 0) {
        return ['status' => 'push_failed', 'message' =>
            'O commit foi salvo localmente, mas o envio ao origin não foi confirmado. Confira o acesso e o histórico do remoto antes de tentar novamente.'];
    }
    $message = 'Commit salvo e alterações publicadas no origin.';
    try {
        updateClearLocalJournal($root, WEBUI_UPDATE_PUBLISH_STATE);
    } catch (RuntimeException) {
        $message .= ' O registro da tentativa ainda está disponível na instância.';
    }
    return ['status' => 'published', 'message' => $message];
}

/** Confirma a revisão, cria o commit local e tenta enviar somente o commit autorizado. */
function applyLocalUpdate(string $root, string $revision, string $commitMessage): array
{
    return updateWithLock($root, static function () use ($root, $revision, $commitMessage): array {
        updateRequirePreservationReady($root);
        if (updatePendingPublish($root) !== null) {
            throw new RuntimeException('Conclua o envio pendente ao origin antes de publicar outras alterações.');
        }
        [$branch, $head, $snapshot] = updateReviewedLocalChanges($root);
        $blocker = updateLocalPublishPathBlocker($snapshot, $root);
        if ($blocker !== null) {
            throw new RuntimeException($blocker);
        }
        $destination = updateResolvePushDestination($root, $branch);
        if (!hash_equals(updatePublishRevision($branch, $head, $destination, $snapshot), $revision)) {
            throw new RuntimeException('A revisão local ou o destino mudou. Recarregue a página antes de publicar.');
        }
        $message = updateLocalCommitMessage($commitMessage);
        if (updateSynchronizeGitignore($root)) {
            return ['status' => 'review', 'message' => WEBUI_UPDATE_GITIGNORE_REVIEW];
        }
        updateRefreshLocalIndex($root, $branch, $head, $snapshot);
        if (updateGit($root, ['check-ignore', '--quiet', '--', WEBUI_UPDATE_PUBLISH_STATE])['code'] !== 0
            || updateGit($root, ['check-ignore', '--quiet', '--', WEBUI_UPDATE_DIRECTORY . '/check.json'])['code'] !== 0) {
            throw new RuntimeException('A área temporária e o registro local da publicação precisam ser ignorados pelo Git.');
        }
        $approval = [
            'version' => 1, 'id' => bin2hex(random_bytes(16)), 'branch' => $branch, 'ref' => $destination['ref'],
            'before' => $head, 'snapshot' => $snapshot['revision'], 'fingerprint' => $destination['fingerprint'],
        ];
        $tree = updateBuildLocalCommitTree($root, $head, true);
        updateRequirePublicationDestination($root, $approval);
        try {
            $backup = updateSaveLocalBackup($root, $branch, $head, $head, $snapshot['revision']);
            $commit = updateCommitLocalPreservation($root, $backup, $message, $tree, $approval);
        } catch (RuntimeException $failure) {
            $pending = updateReadPendingPublish($root);
            if (($pending['id'] ?? null) === $approval['id'] && updateCommit($root, 'HEAD') === $pending['head']) {
                return ['status' => 'push_failed', 'message' =>
                    'O commit foi salvo localmente. Conclua a recuperação das alterações locais antes de tentar enviar ao origin.'];
            }
            updateHandleInterruptedLocalPreservation($root, $failure, 'Publicação interrompida.');
        }
        try {
            $pending = updateReadPendingPublish($root);
        } catch (RuntimeException) {
            $pending = null;
        }
        if ($pending === null || $pending['id'] !== $approval['id'] || $pending['head'] !== $commit['head']) {
            return ['status' => 'push_failed', 'message' =>
                'O commit foi salvo localmente, mas não foi possível confirmar o registro do envio. Confira o histórico no Git local.'];
        }
        return updateSendPendingPublish($root, $pending);
    });
}

function retryLocalUpdate(string $root, string $revision): array
{
    return updateWithLock($root, static function () use ($root, $revision): array {
        $pending = updateReadPendingPublish($root);
        if ($pending === null || !hash_equals(updatePendingPublishRevision($pending), $revision)) {
            throw new RuntimeException('A publicação pendente mudou. Recarregue a página antes de tentar novamente.');
        }
        updateRequirePendingPublish($root, $pending);
        return updateSendPendingPublish($root, $pending);
    });
}
