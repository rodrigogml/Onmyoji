<?php

declare(strict_types=1);

const WEBUI_UPDATE_LOCAL_COMMIT = 'Configurações do Shikigami';
const WEBUI_UPDATE_LOCAL_REF = 'refs/onmyoji/update-backups/';
const WEBUI_UPDATE_LOCAL_STATE = 'state/web-ui/local-preservation.json';

final class UpdateLocalRestoreConflict extends RuntimeException
{
}

/** Exclui artefatos do Codex em instâncias cujo .gitignore ainda permite esses caminhos. */
function updateLocalRuntimeExclusions(string $root, array $location = []): array
{
    $runtime = ['.sandbox', '.sqlite-maintenance.lock'];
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
        foreach ($trackedPaths as $file) {
            if ($file === $path || str_starts_with($file, $path . '/')) {
                continue 2;
            }
        }
        $pathspec[] = $exclude . $path;
    }
    return $pathspec;
}

function updateLocalSnapshot(string $root, ?string $worktree = null): array
{
    $location = $worktree === null ? [] : ['-C', $worktree];
    $result = updateGit($root, [...$location, 'status', '--porcelain=v2', '-z', '--untracked-files=all', '--ignore-submodules=none', '--renames',
        '--', '.', ':(exclude)' . WEBUI_UPDATE_DIRECTORY, ...updateLocalRuntimeExclusions($root, $location)], 15);
    if ($result['code'] !== 0) {
        throw new RuntimeException('Não foi possível conferir as alterações locais do Git.');
    }
    $status = $result['stdout'];
    $revision = hash_init('sha256');
    hash_update($revision, $status);
    $entries = explode("\0", $status);
    $changes = [];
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
        }
        if ($path === '') {
            throw new RuntimeException('O Git não informou o caminho de uma alteração.');
        }
        if ($blocker === null && ($kind === '?' || !in_array($xy[1], ['.', 'D'], true))) {
            hash_update($revision, updateLocalFingerprint($worktree ?? $root, $path));
        }
        $changes[] = ['path' => updateLocalDisplayPath($path), 'originalPath' => updateLocalDisplayPath($prior),
            'staged' => $xy[0] === '.' ? '' : $xy[0], 'unstaged' => $xy[1] === '.' ? '' : $xy[1], 'untracked' => $kind === '?'];
    }
    return ['changes' => $changes, 'revision' => hash_final($revision), 'blocked' => $blocker];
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
    if (!is_array($state) || !in_array($state['phase'] ?? null, ['preparing', 'saved', 'conflict', 'restoring', 'applied'], true)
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
    if ($state['phase'] === 'applied' || isset($state['restoreHead']) || isset($state['restoreRevision'])) {
        if (!is_string($state['restoreHead'] ?? null) || !updateObjectId($state['restoreHead'])
            || !is_string($state['restoreRevision'] ?? null) || !preg_match('/\A[a-f0-9]{64}\z/', $state['restoreRevision'])) {
            return [];
        }
    }
    return $state;
}

function updateWriteLocalJournal(string $root, array $state): void
{
    $path = updateWindowsRecoveryPath($root, true, WEBUI_UPDATE_LOCAL_STATE);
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

function updateClearLocalJournal(string $root): void
{
    $path = updateWindowsRecoveryPath($root, false, WEBUI_UPDATE_LOCAL_STATE);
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
        || updateWorktreeBlocker($root, $state['branch']) !== null) {
        return null;
    }
    $head = updateCommit($root, 'HEAD');
    if ($state['phase'] === 'restoring') {
        return ($state['restoreHead'] ?? null) === $head ? $head : null;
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
    $phase = $head === null ? 'manual' : ($state['phase'] === 'conflict' ? 'conflict' : 'restore');
    $message = match ($phase) {
        'restore' => match (true) {
            $unstarted => 'A preservação foi interrompida antes do stash. Os arquivos locais continuam no lugar.',
            $applied => 'As alterações locais foram restauradas. Conclua a recuperação para encerrar a operação.',
            default => 'As alterações locais estão guardadas no Git e podem ser restauradas.',
        },
        'conflict' => 'O Git encontrou conflitos na simulação da restauração. A cópia foi preservada e os arquivos da instância não foram alterados pela tentativa.',
        default => 'O estado atual do Git precisa ser conferido antes de restaurar as alterações locais.',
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

function updateCommitLocalPreservation(string $root, array $state, string $message): array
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
        if ($write['code'] !== 0 || !updateObjectId($tree) || $beforeTree['code'] !== 0 || trim($beforeTree['stdout']) === $tree) {
            throw new RuntimeException('As alterações locais não produziram uma nova versão para o commit.');
        }
        $commit = updateGit($root, [...updateGitIdentityArguments($root), 'commit-tree', $tree, '-p', $state['before'], '--no-gpg-sign', '-m', $message], 20);
        $oid = trim($commit['stdout']);
        if ($commit['code'] !== 0 || !updateObjectId($oid)) {
            throw new RuntimeException('Não foi possível criar o commit local.');
        }
        updateRequireMergeReady($root, $state['branch'], $state['before'], $tree);
        updateMerge($root, $state['branch'], $state['before'], $oid, true);
    } finally {
        @unlink($index);
    }
    updateClearLocalJournal($root);
    return ['head' => $oid, 'backupKept' => !updateRemoveLocalBackup($root, $state)];
}

function updateRequireLocalRecovery(string $root, string $revision): array
{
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
