<?php

declare(strict_types=1);

const WEBUI_WINDOWS_UPDATE_STATE = 'state/web-ui/windows-update.json';
const WEBUI_LINUX_UPDATE_STATE = 'state/web-ui/linux-update.json';

final class UpdateCancelled extends RuntimeException
{
}

final class UpdateServiceReadinessError extends RuntimeException
{
}

function updateWindowsPython(string $root): string
{
    $instance = readInstance($root);
    $base = realpath($root);
    if ($base === false) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }
    $windows = PHP_OS_FAMILY === 'Windows';
    $venv = $base . ($windows ? '\\venv\\Scripts\\python.exe' : '/venv/bin/python');
    $candidates = $instance['pythonMode'] === 'global'
        ? [$instance['pythonExecutable']]
        : [$venv, $instance['pythonBase']];
    $candidates[] = updateExecutable('python', $root);
    $candidates[] = updateExecutable('python3', $root);
    foreach ($candidates as $candidate) {
        if (!is_string($candidate) || ($windows ? !preg_match('~\A[A-Za-z]:[/\\\\]~', $candidate) : !str_starts_with($candidate, '/'))) {
            continue;
        }
        $path = realpath($candidate);
        $pythonName = $windows ? '/\Apython(?:3(?:\.\d+)?)?\.exe\z/i' : '/\Apython(?:3(?:\.\d+)?)?\z/';
        if ($path === false || !is_file($path) || !is_executable($path) || !preg_match($pythonName, basename($path))) {
            continue;
        }
        $venvConfig = dirname(dirname($venv)) . DIRECTORY_SEPARATOR . 'pyvenv.cfg';
        $venvBin = realpath(dirname($venv));
        if (updateSamePath($candidate, $venv) && is_file($venvConfig) && !is_link($venvConfig)
            && $venvBin !== false && updateSamePath($venvBin, dirname($venv))) {
            return $candidate;
        }
        if (!onmyojiPathWithin($path, $base)) {
            return $path;
        }
    }
    throw new RuntimeException('Python da instância indisponível. Verifique o runtime e as bibliotecas desta instância antes de atualizar.');
}

/** O helper recebe a ação fixa e deriva a raiz de seu próprio caminho. */
function updateWindowsCall(string $root, string $python, string $action): string
{
    $timeout = match ($action) {
        'inspect', 'check-control' => 20,
        'stop' => 180,
        'start' => WEBUI_UPDATE_DAEMON_WAIT_SECONDS + 60,
        'migrate' => 60,
    };
    $relative = PHP_OS_FAMILY === 'Windows' ? 'webui/windows_update.py' : 'webui/linux_update.py';
    $helper = resolveOnmyojiPath($root, $relative);
    $expected = realpath($root) . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $relative);
    if ($helper === null || !is_file($helper) || !updateSamePath($helper, $expected)) {
        throw new RuntimeException('O componente local de atualização do daemon está indisponível nesta versão da Web UI.');
    }
    $result = updateProcess($root, [$python, '-B', '-I', '-X', 'utf8', $helper, $action], $timeout);
    $response = json_decode($result['stdout'], true, 8);
    $status = $response['status'] ?? '';
    if ($result['code'] === 0 && ($response['ok'] ?? null) === true
        && (!in_array($action, ['inspect', 'check-control'], true) || in_array($status, ['running', 'stopped', 'absent'], true))) {
        return is_string($status) ? $status : '';
    }
    if (($response['ok'] ?? null) === false) {
        $error = $response['error']['message'] ?? '';
        if (is_string($error) && $error !== '' && strlen($error) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $error)) {
            if (($response['error']['code'] ?? '') === 'uac_cancelled') {
                throw new UpdateCancelled($error);
            }
            if (($response['error']['code'] ?? '') === 'service_readiness_failed') {
                throw new UpdateServiceReadinessError($error);
            }
            throw new RuntimeException($error);
        }
    }
    throw new RuntimeException('Não foi possível confirmar a etapa de atualização do daemon. Verifique o estado antes de tentar novamente.');
}

function updateRequireServiceControl(string $root, string $python): void
{
    if (PHP_OS_FAMILY === 'Windows') {
        updateWindowsCall($root, $python, 'check-control');
    }
}

function updateRuntimeRecoveryFile(): string
{
    return PHP_OS_FAMILY === 'Windows' ? WEBUI_WINDOWS_UPDATE_STATE : WEBUI_LINUX_UPDATE_STATE;
}

function updateWindowsRecoveryPath(string $root, bool $create = false, ?string $relative = null): ?string
{
    $base = realpath($root);
    if ($base === false || !is_dir($base)) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }
    $directory = $base;
    foreach (['state', 'web-ui'] as $segment) {
        $directory .= DIRECTORY_SEPARATOR . $segment;
        if ($create && !is_dir($directory) && !is_link($directory)) {
            @mkdir($directory, 0700);
        }
        clearstatcache(true, $directory);
        $resolved = realpath($directory);
        if ($resolved === false && !$create && !is_link($directory) && !file_exists($directory)) {
            return null;
        }
        if ($resolved === false || !is_dir($resolved) || !updateSamePath($resolved, $directory)) {
            throw new RuntimeException('A pasta de recuperação da atualização está indisponível.');
        }
    }
    $path = $directory . DIRECTORY_SEPARATOR . basename($relative ?? updateRuntimeRecoveryFile());
    clearstatcache(true, $path);
    if (is_link($path)) {
        throw new RuntimeException('O registro de recuperação da atualização está indisponível.');
    }
    return $path;
}

function updateWindowsReadRecovery(string $root): ?array
{
    $path = updateWindowsRecoveryPath($root);
    if ($path === null || !file_exists($path)) {
        return null;
    }
    $raw = is_file($path) ? @file_get_contents($path, false, null, 0, 4097) : false;
    $state = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 8) : null;
    $version = $state['version'] ?? null;
    $initial = $version === 2 ? 'merge' : 'prepare';
    $phases = $version === 2 ? ['merge', 'restart', 'stop', 'migrate', 'start'] : ['prepare', 'migrate', 'start'];
    if (!is_array($state) || !in_array($version, [1, 2], true)
        || !is_string($state['branch'] ?? null) || !str_starts_with($state['branch'], 'refs/heads/')
        || !in_array($state['phase'] ?? null, $phases, true)
        || !is_bool($state['restart'] ?? null)
        || ($version === 2 && (!is_bool($state['migration'] ?? null) || !is_bool($state['forceMerge'] ?? false)))) {
        return [];
    }
    foreach (['before', 'target', 'tree', 'head'] as $field) {
        if (!is_string($state[$field] ?? null) || !updateObjectId($state[$field])) {
            return [];
        }
    }
    if (($state['phase'] === $initial) !== ($state['head'] === $state['before'])
        || (in_array($state['phase'], ['stop', 'start'], true) && !$state['restart'])
        || ($version === 2 && $state['phase'] === 'migrate' && !$state['migration'])) {
        return [];
    }
    return $state;
}

function updateWindowsWriteRecovery(string $root, array $state): void
{
    if (updateGit($root, ['check-ignore', '--quiet', '--', updateRuntimeRecoveryFile()])['code'] !== 0) {
        throw new RuntimeException('O registro de recuperação precisa estar em uma pasta local ignorada pelo Git.');
    }
    $path = updateWindowsRecoveryPath($root, true);
    $temporary = updateDirectory($root) . DIRECTORY_SEPARATOR . 'recovery-' . bin2hex(random_bytes(12));
    $file = @fopen($temporary, 'xb');
    if ($file === false) {
        throw new RuntimeException('Não foi possível preparar a recuperação da atualização.');
    }
    try {
        $raw = json_encode($state, JSON_INVALID_UTF8_SUBSTITUTE);
        $saved = is_string($raw) && @fwrite($file, $raw) === strlen($raw) && @fflush($file) && @fsync($file);
        fclose($file);
        if (!$saved || !@rename($temporary, $path)) {
            throw new RuntimeException('Não foi possível salvar o estado de recuperação da atualização.');
        }
    } finally {
        @unlink($temporary);
    }
}

function updateWindowsClearRecovery(string $root): void
{
    $path = updateWindowsRecoveryPath($root);
    if ($path !== null && !@unlink($path) && file_exists($path)) {
        throw new RuntimeException('Não foi possível encerrar o registro de recuperação. Tente novamente pela Web UI.');
    }
}

/** Confere o commit produzido pelo plano, incluindo pais, árvore e arquivos locais. */
function updateWindowsRecoveryPhase(string $root, array $state, bool $verifyPlan = true): array
{
    if ($state === [] || updateBranch($root) !== $state['branch']) {
        return ['manual', ''];
    }
    $head = updateCommit($root, 'HEAD');
    $merging = in_array($state['phase'], ['prepare', 'merge'], true);
    $beforeMerge = $merging && $head === $state['before'];
    $local = $beforeMerge || $state['phase'] === 'start' ? updateReadLocalJournal($root) : null;
    if (in_array($local['phase'] ?? '', ['restoring', 'applied'], true)) {
        $pendingRestore = $local['phase'] === 'restoring' && $head !== null && updateLocalRestoreHead($root, $local) === $head;
        if ($local['before'] !== $state['before'] || $local['target'] !== $state['target']
            || (!$pendingRestore && !updateLocalRestorationMatches($root, $local, $head))) {
            return ['manual', ''];
        }
    } elseif (updateWorktreeBlocker($root, $state['branch'], allowIndexRefresh: true) !== null) {
        return ['manual', ''];
    }
    if ($beforeMerge) {
        return ['original', $head];
    }
    if ($head === null || (!$merging && $head !== $state['head'])
        || (($merging || $verifyPlan)
            && !updateMergedTreeMatches($root, $head, $state['before'], $state['target'], $state['tree'], !($state['forceMerge'] ?? false)))) {
        return ['manual', ''];
    }
    if ($state['version'] === 2) {
        return [$merging ? 'restart' : $state['phase'], $head];
    }
    return [$state['phase'] === 'start' ? 'start' : 'migrate', $head];
}

function updateWindowsRecoveryRevision(array $state): string
{
    return hash('sha256', json_encode($state, JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR));
}

function updateWindowsDescribeRecovery(string $root, array $state): array
{
    [$phase] = updateWindowsRecoveryPhase($root, $state);
    $planned = ($state['version'] ?? null) === 2;
    $message = match ($phase) {
        'original' => $planned ? 'O merge foi interrompido antes de alterar a versão. Retome para concluir a recuperação.'
            : 'A atualização anterior não foi aplicada. Retome para restaurar o estado anterior do daemon.',
        'restart' => $state['migration']
            ? 'O upstream foi integrado. Confirme a migração do estado. Se estiver ativo, o daemon será parado e retomado.'
            : 'O upstream foi integrado. Confirme o reinício do daemon para carregar a nova versão.',
        'stop' => 'O controle do daemon foi interrompido. Retome para confirmar seu estado e concluir a atualização.',
        'migrate' => 'A atualização foi integrada. Retome para concluir a migração do estado.',
        'start' => $planned && !$state['migration'] ? 'Retome para confirmar a partida do daemon com a nova versão.'
            : 'O estado foi migrado. Retome para confirmar a partida do daemon.',
        default => $planned
            ? 'A branch ou os arquivos locais mudaram. Confira o estado do daemon e restabeleça a revisão Git esperada, preservando suas alterações, antes de retomar.'
            : 'A branch ou os arquivos locais mudaram desde a atualização. A recuperação foi preservada para conferência nesta tela.',
    };
    return ['revision' => updateWindowsRecoveryRevision($state), 'phase' => $phase === 'original' ? 'start' : $phase,
        'message' => $message, 'migration' => $state['migration'] ?? !$planned, 'restart' => $state['restart'] ?? false];
}

function updateWindowsRestoreOriginal(string $root, string $python, array $state, ?Closure $progress): void
{
    if ($state['restart']) {
        $status = updateWindowsCall($root, $python, 'inspect');
        if ($status !== 'running') {
            updateRequireServiceControl($root, $python);
            updateWindowsStartAfterLocalRestore($root, $python, $state, 'original', progress: $progress);
        }
    }
    updateWindowsClearRecovery($root);
}

function updateWindowsStartAfterLocalRestore(string $root, string $python, array $state, string $phase, bool $verifyPlan = true,
    ?Closure $progress = null): void
{
    if (updateWindowsRecoveryPhase($root, $state, $verifyPlan)[0] !== $phase) {
        throw new RuntimeException('O repositório mudou. Confira o estado antes de retomar o daemon.');
    }
    try {
        if (updateReadLocalJournal($root) !== null) {
            $progress?->__invoke('restore');
        }
        updateFinishLocalPreservation($root, '', deferCleanup: true);
    } catch (UpdateLocalRestoreConflict $conflict) {
        if (updateWorktreeBlocker($root, $state['branch'], allowIndexRefresh: true) !== null) {
            throw $conflict;
        }
        // Um conflito simulado deixa o daemon retomar sobre a árvore limpa.
    }
    if (updateWindowsRecoveryPhase($root, $state, $verifyPlan)[0] !== $phase) {
        throw new RuntimeException('O repositório mudou. Confira o estado antes de retomar o daemon.');
    }
    $progress?->__invoke('start');
    updateWindowsCall($root, $python, 'start');
}

function updateWindowsFinish(string $root, string $python, array $state, ?Closure $progress = null): string
{
    [$phase, $head] = updateWindowsRecoveryPhase($root, $state);
    if ($phase === 'manual') {
        throw new RuntimeException('A branch ou os arquivos locais mudaram desde a atualização. A recuperação foi preservada para conferência nesta tela.');
    }
    if ($phase === 'original') {
        updateWindowsRestoreOriginal($root, $python, $state, $progress);
        return 'Recuperação concluída. A versão anterior do Shikigami foi preservada.';
    }
    if ($state['restart']) {
        updateRequireServiceControl($root, $python);
    }
    if ($phase === 'migrate') {
        $state['phase'] = 'migrate';
        $state['head'] = $head;
        updateWindowsWriteRecovery($root, $state);
        $progress?->__invoke('migrate');
        updateWindowsCall($root, $python, 'migrate');
    }
    if ($state['restart']) {
        $state['phase'] = 'start';
        updateWindowsWriteRecovery($root, $state);
        updateWindowsStartAfterLocalRestore($root, $python, $state, 'start', progress: $progress);
    } elseif (updateWindowsRecoveryPhase($root, $state)[0] !== 'migrate') {
        throw new RuntimeException('O repositório mudou durante a migração. Confira o estado antes de continuar.');
    }
    updateWindowsClearRecovery($root);
    return $state['restart'] ? 'Shikigami atualizado e daemon retomado.' : 'Shikigami atualizado e estado migrado.';
}

/** Programa a retomada de um daemon ativo em toda integração e registra a necessidade de migração. */
function updatePlanRuntime(string $root, string $branch, string $head, string $target, string $tree, bool $migration, bool $forceMerge): ?array
{
    $restart = true;
    try {
        $restart = updateWindowsCall($root, updateWindowsPython($root), 'inspect') === 'running';
    } catch (RuntimeException) {
        // Preserve a etapa até que o estado local do daemon possa ser verificado.
    }
    if (!$migration && !$restart) {
        return null;
    }
    if ($restart && PHP_OS_FAMILY === 'Windows') {
        updateRequireServiceControl($root, updateWindowsPython($root));
    }
    return ['version' => 2, 'phase' => 'merge', 'branch' => $branch, 'before' => $head, 'target' => $target,
        'tree' => $tree, 'head' => $head, 'restart' => $restart, 'migration' => $migration, 'forceMerge' => $forceMerge];
}

function updateFinishPlannedRuntime(string $root, array $state, ?Closure $progress = null): string
{
    [$phase, $head] = updateWindowsRecoveryPhase($root, $state);
    if ($phase === 'manual') {
        throw new RuntimeException('A branch ou os arquivos locais mudaram. Confira a recuperação antes de operar o daemon.');
    }
    if ($phase === 'original') {
        updateWindowsClearRecovery($root);
        return 'Recuperação concluída. A versão anterior do Shikigami foi preservada.';
    }
    $python = updateWindowsPython($root);
    $state['head'] = $head;
    if ($phase !== 'start') {
        $status = updateWindowsCall($root, $python, 'inspect');
        if ($phase === 'restart') {
            $state['restart'] = $status === 'running';
        }
        if ($state['restart'] || $status === 'running') {
            updateRequireServiceControl($root, $python);
        }
        if ($status === 'running') {
            $state['restart'] = true;
            $state['phase'] = 'stop';
            updateWindowsWriteRecovery($root, $state);
            updateRequireRuntimePhase($root, $state, 'stop');
            try {
                $progress?->__invoke('stop');
                updateWindowsCall($root, $python, 'stop');
            } catch (UpdateCancelled $cancelled) {
                if ($phase === 'restart') {
                    $state['phase'] = 'restart';
                    updateWindowsWriteRecovery($root, $state);
                }
                throw $cancelled;
            } catch (UpdateServiceReadinessError $failure) {
                try {
                    $stopped = updateWindowsCall($root, $python, 'inspect') === 'stopped';
                } catch (RuntimeException) {
                    throw $failure;
                }
                if (!$stopped) {
                    throw $failure;
                }
            }
            updateRequireRuntimePhase($root, $state, 'stop');
        }
        if ($state['migration']) {
            $state['phase'] = 'migrate';
            updateWindowsWriteRecovery($root, $state);
            updateRequireRuntimePhase($root, $state, 'migrate');
            $progress?->__invoke('migrate');
            updateWindowsCall($root, $python, 'migrate');
            updateRequireRuntimePhase($root, $state, 'migrate');
        }
    } elseif ($state['restart']) {
        updateRequireServiceControl($root, $python);
    }
    if ($state['restart']) {
        $state['phase'] = 'start';
        updateWindowsWriteRecovery($root, $state);
        updateWindowsStartAfterLocalRestore($root, $python, $state, 'start', verifyPlan: false, progress: $progress);
        updateRequireRuntimePhase($root, $state, 'start');
    }
    if ($state['restart']) {
        $message = $state['migration'] ? 'Shikigami atualizado, estado migrado e daemon retomado.' : 'Shikigami atualizado e daemon reiniciado.';
    } else {
        $message = $state['migration'] ? 'Shikigami atualizado e estado migrado.' : 'Shikigami atualizado. O daemon permanece parado.';
    }
    if ($state['migration'] && (updateReadLocalJournal($root)['phase'] ?? null) === 'applied') {
        $message = updateFinishLocalPreservation($root, $message);
    }
    updateWindowsClearRecovery($root);
    return $message;
}

function updateRequireRuntimePhase(string $root, array $state, string $phase): void
{
    if (updateWindowsRecoveryPhase($root, $state, verifyPlan: false)[0] !== $phase) {
        throw new RuntimeException('O repositório mudou. Confira o estado antes de continuar a atualização do daemon.');
    }
}

function resumeUpdate(string $root, string $revision, bool $local, ?Closure $progress = null): string
{
    return updateWithLock($root, static function () use ($root, $revision, $progress): string {
        $progress?->__invoke('validate');
        $state = updateWindowsReadRecovery($root);
        if ($state === null || !hash_equals(updateWindowsRecoveryRevision($state), $revision)) {
            throw new RuntimeException('A recuperação exibida mudou. Recarregue a página antes de continuar.');
        }
        $message = ($state['version'] ?? null) === 2 ? updateFinishPlannedRuntime($root, $state, $progress)
            : updateWindowsFinish($root, updateWindowsPython($root), $state, $progress);
        return updateCompleteWithLocalPreservation($root, $message, $progress);
    });
}
