<?php

declare(strict_types=1);

const WEBUI_WINDOWS_UPDATE_STATE = 'state/web-ui/windows-update.json';
const WEBUI_LINUX_UPDATE_STATE = 'state/web-ui/linux-update.json';

final class UpdateCancelled extends RuntimeException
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
        'inspect' => 20,
        'stop', 'start' => 180,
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
        && ($action !== 'inspect' || in_array($status, ['running', 'stopped', 'absent'], true))) {
        return is_string($status) ? $status : '';
    }
    if (($response['ok'] ?? null) === false) {
        $error = $response['error']['message'] ?? '';
        if (is_string($error) && $error !== '' && strlen($error) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $error)) {
            if (($response['error']['code'] ?? '') === 'uac_cancelled') {
                throw new UpdateCancelled($error);
            }
            throw new RuntimeException($error);
        }
    }
    throw new RuntimeException('Não foi possível confirmar a etapa de atualização do daemon. Verifique o estado antes de tentar novamente.');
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
    if (!is_array($state) || ($state['version'] ?? null) !== 1
        || !is_string($state['branch'] ?? null) || !str_starts_with($state['branch'], 'refs/heads/')
        || !in_array($state['phase'] ?? null, ['prepare', 'migrate', 'start'], true)
        || !is_bool($state['restart'] ?? null)) {
        return [];
    }
    foreach (['before', 'target', 'tree', 'head'] as $field) {
        if (!is_string($state[$field] ?? null) || !updateObjectId($state[$field])) {
            return [];
        }
    }
    if (($state['phase'] === 'prepare') !== ($state['head'] === $state['before'])
        || ($state['phase'] === 'start' && !$state['restart'])) {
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
function updateWindowsRecoveryPhase(string $root, array $state): array
{
    if ($state === [] || updateBranch($root) !== $state['branch']) {
        return ['manual', ''];
    }
    $head = updateCommit($root, 'HEAD');
    $beforeMerge = $state['phase'] === 'prepare' && $head === $state['before'];
    $local = $beforeMerge || $state['phase'] === 'start' ? updateReadLocalJournal($root) : null;
    if (in_array($local['phase'] ?? '', ['restoring', 'applied'], true)) {
        $pendingRestore = $local['phase'] === 'restoring' && $head !== null && updateLocalRestoreHead($root, $local) === $head;
        if ($local['before'] !== $state['before'] || $local['target'] !== $state['target']
            || (!$pendingRestore && !updateLocalRestorationMatches($root, $local, $head))) {
            return ['manual', ''];
        }
    } elseif (updateWorktreeBlocker($root, $state['branch']) !== null) {
        return ['manual', ''];
    }
    if ($state['phase'] === 'prepare' && $head === $state['before']) {
        return ['original', $head];
    }
    if ($head === null || ($state['phase'] !== 'prepare' && $head !== $state['head'])) {
        return ['manual', ''];
    }
    $tree = updateGit($root, ['rev-parse', '--verify', $head . '^{tree}']);
    if ($tree['code'] !== 0 || trim($tree['stdout']) !== $state['tree']) {
        return ['manual', ''];
    }
    if ($head === $state['target']) {
        $expected = updateGit($root, ['merge-base', '--is-ancestor', $state['before'], $head])['code'] === 0;
    } else {
        $parents = updateGit($root, ['rev-list', '--parents', '-1', $head]);
        $expected = $parents['code'] === 0 && trim($parents['stdout']) === $head . ' ' . $state['before'] . ' ' . $state['target'];
    }
    if (!$expected) {
        return ['manual', ''];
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
    $message = match ($phase) {
        'original' => 'A atualização anterior não foi aplicada. Retome para restaurar o estado anterior do daemon.',
        'migrate' => 'A atualização foi integrada. Retome para concluir a migração do estado.',
        'start' => 'O estado foi migrado. Retome para confirmar a partida do daemon.',
        default => 'A branch ou os arquivos locais mudaram desde a atualização. A recuperação foi preservada para conferência nesta tela.',
    };
    return ['revision' => updateWindowsRecoveryRevision($state), 'phase' => $phase === 'original' ? 'start' : $phase, 'message' => $message];
}

function updateWindowsRestoreOriginal(string $root, string $python, array $state): void
{
    if ($state['restart']) {
        $status = updateWindowsCall($root, $python, 'inspect');
        if ($status !== 'running') {
            updateWindowsStartAfterLocalRestore($root, $python, $state, 'original');
        }
    }
    updateWindowsClearRecovery($root);
}

function updateWindowsStartAfterLocalRestore(string $root, string $python, array $state, string $phase): void
{
    if (updateWindowsRecoveryPhase($root, $state)[0] !== $phase) {
        throw new RuntimeException('O repositório mudou. Confira o estado antes de retomar o daemon.');
    }
    try {
        updateFinishLocalPreservation($root, '', deferCleanup: true);
    } catch (UpdateLocalRestoreConflict $conflict) {
        if (updateWorktreeBlocker($root, $state['branch']) !== null) {
            throw $conflict;
        }
        // Um conflito simulado deixa o daemon retomar sobre a árvore limpa.
    }
    if (updateWindowsRecoveryPhase($root, $state)[0] !== $phase) {
        throw new RuntimeException('O repositório mudou. Confira o estado antes de retomar o daemon.');
    }
    updateWindowsCall($root, $python, 'start');
}

function updateWindowsFinish(string $root, string $python, array $state): string
{
    [$phase, $head] = updateWindowsRecoveryPhase($root, $state);
    if ($phase === 'manual') {
        throw new RuntimeException('A branch ou os arquivos locais mudaram desde a atualização. A recuperação foi preservada para conferência nesta tela.');
    }
    if ($phase === 'original') {
        updateWindowsRestoreOriginal($root, $python, $state);
        return 'Recuperação concluída. A versão anterior do Shikigami foi preservada.';
    }
    if ($phase === 'migrate') {
        $state['phase'] = 'migrate';
        $state['head'] = $head;
        updateWindowsWriteRecovery($root, $state);
        updateWindowsCall($root, $python, 'migrate');
    }
    if ($state['restart']) {
        $state['phase'] = 'start';
        updateWindowsWriteRecovery($root, $state);
        updateWindowsStartAfterLocalRestore($root, $python, $state, 'start');
    } elseif (updateWindowsRecoveryPhase($root, $state)[0] !== 'migrate') {
        throw new RuntimeException('O repositório mudou durante a migração. Confira o estado antes de continuar.');
    }
    updateWindowsClearRecovery($root);
    return $state['restart'] ? 'Shikigami atualizado e daemon retomado.' : 'Shikigami atualizado e estado migrado.';
}

function updateWindowsApply(string $root, string $branch, string $head, string $target, string $tree): string
{
    $python = updateWindowsPython($root);
    $previous = updateWindowsCall($root, $python, 'inspect');
    $state = ['version' => 1, 'phase' => 'prepare', 'branch' => $branch, 'before' => $head,
        'target' => $target, 'tree' => $tree, 'head' => $head, 'restart' => $previous === 'running'];
    updateWindowsWriteRecovery($root, $state);
    try {
        if ($state['restart']) {
            updateWindowsCall($root, $python, 'stop');
        }
    } catch (UpdateCancelled $cancelled) {
        updateWindowsClearRecovery($root);
        throw $cancelled;
    } catch (RuntimeException $failure) {
        throw new RuntimeException($failure->getMessage() . ' A atualização do Git não foi iniciada. Consulte a recuperação na Web UI.');
    }
    try {
        if (updateWindowsCall($root, $python, 'inspect') === 'running') {
            throw new RuntimeException('O daemon está ativo. A atualização do Git não foi iniciada.');
        }
        updateRequireMergeReady($root, $branch, $head, $tree);
        updateMerge($root, $branch, $head, $target);
    } catch (RuntimeException $failure) {
        updateWindowsRecoverMergeFailure($root, $python, $state, $failure);
    }
    return updateWindowsFinish($root, $python, $state);
}

function updateWindowsRecoverMergeFailure(string $root, string $python, array $state, RuntimeException $failure): never
{
    try {
        if (updateWindowsRecoveryPhase($root, $state)[0] === 'original') {
            updateWindowsRestoreOriginal($root, $python, $state);
        }
    } catch (RuntimeException) {
        throw new RuntimeException($failure->getMessage() . ' Use a recuperação da Web UI para verificar o estado do daemon.');
    }
    throw $failure;
}

function resumeUpdate(string $root, string $revision, bool $local): string
{
    if (PHP_OS_FAMILY === 'Windows' && !$local) {
        throw new RuntimeException('Abra a Web UI diretamente no computador Windows para retomar a atualização.');
    }
    return updateWithLock($root, static function () use ($root, $revision): string {
        $state = updateWindowsReadRecovery($root);
        if ($state === null || !hash_equals(updateWindowsRecoveryRevision($state), $revision)) {
            throw new RuntimeException('A recuperação exibida mudou. Recarregue a página antes de continuar.');
        }
        $message = updateWindowsFinish($root, updateWindowsPython($root), $state);
        return updateFinishLocalPreservation($root, $message);
    });
}
