<?php

declare(strict_types=1);

require_once __DIR__ . '/instance.php';
require_once __DIR__ . '/windows-update.php';
require_once __DIR__ . '/update-local.php';
require_once __DIR__ . '/update-origin.php';
require_once __DIR__ . '/update-job.php';
require_once __DIR__ . '/daemon-control.php';

const WEBUI_UPDATE_UPSTREAM = 'refs/remotes/upstream/main';
const WEBUI_UPDATE_LAYOUT = 'onmyoji-daemon/src/onmyoji_daemon/state_layout.py';
const WEBUI_UPDATE_GITIGNORE_TEMPLATE = 'shikigami-template/.gitignore';
const WEBUI_UPDATE_GITIGNORE_REVIEW = 'As regras gerenciadas do .gitignore foram sincronizadas. Revise as alterações locais para continuar.';
const WEBUI_UPDATE_CACHE_SECONDS = 1800;
const WEBUI_UPDATE_DIRECTORY = 'tmp/web-ui/update';
const WEBUI_UPDATE_MERGE_MESSAGE = 'Merge de atualização do Onmyōji';

function readUpdate(string $root): array
{
    return updateReadLocalState($root, updateReadReferences($root));
}

/** Compara a versão confirmada por RPC com a instalada e vincula a confirmação ao processo observado. */
function updateDaemonVersionState(string $root, array $update, string $installed): array
{
    $daemon = [];
    try {
        $daemon = daemonControlCall($root, ['--control-status'], 5);
    } catch (RuntimeException) {
        // A consulta ao daemon é independente da consulta ao Git.
    }
    $version = $daemon['version'] ?? null;
    $known = ($daemon['reachable'] ?? false) === true && is_string($version)
        && preg_match('/\A\d{4}\.\d{2}\.\d{2}\.\d+\z/', $version) === 1;
    $versionMismatch = $known && $installed !== '' && $version !== $installed;
    $canRestart = $versionMismatch && $update['status'] === 'current' && $update['available'] !== ''
        && version_compare($installed, $update['available'], '>=')
        && ($daemon['linked'] ?? false) === true && ($daemon['installed'] ?? false) === true
        && ($daemon['active'] ?? false) === true && ($daemon['installed_version'] ?? null) === $installed;

    return [
        'version' => $known ? $version : '',
        'versionMismatch' => $versionMismatch,
        'restartRevision' => $canRestart ? hash('sha256', json_encode([
            $update['head'], $update['available'], $installed, $version, $daemon['pid'] ?? null, $daemon['started_at'] ?? null,
        ], JSON_THROW_ON_ERROR)) : '',
    ];
}

/** Recusa uma confirmação desatualizada antes de programar ou executar o reinício. */
function updateRequireDaemonRestart(string $root, string $revision): string
{
    $update = readUpdate($root);
    if (isset($update['recovery']) || isset($update['localRecovery']) || isset($update['blocked']) || !empty($update['gitignoreRevision'])) {
        throw new RuntimeException('Conclua a etapa pendente da atualização antes de reiniciar o daemon.');
    }
    $state = updateDaemonVersionState($root, $update, $update['version']);
    if ($state['restartRevision'] === '' || !hash_equals($state['restartRevision'], $revision)) {
        throw new RuntimeException('As versões exibidas mudaram. Confira o estado atual antes de continuar.');
    }
    return $update['version'];
}

/** Reinicia somente o daemon e confirma que ele carregou a versão instalada. */
function updateRestartDaemon(string $root, string $revision, Closure $progress): string
{
    return updateWithLock($root, static function () use ($root, $revision, $progress): string {
        $installed = updateRequireDaemonRestart($root, $revision);
        $progress('restart');
        $result = daemonControlCall($root, ['--action', 'restart'], 180);
        if (($result['ok'] ?? false) !== true) {
            throw new RuntimeException($result['message'] ?? 'Não foi possível confirmar o reinício do daemon.');
        }
        $progress('verify');
        $state = daemonControlCall($root, ['--control-status'], 5);
        if (($state['reachable'] ?? false) !== true || ($state['linked'] ?? false) !== true
            || ($state['version'] ?? null) !== $installed) {
            throw new RuntimeException('O daemon reiniciou, mas a versão instalada não foi confirmada em execução.');
        }
        return 'Daemon reiniciado com a versão ' . $installed . '.';
    });
}

function updateReadReferences(string $root): array
{
    $state = ['status' => 'unavailable', 'head' => '', 'version' => '', 'available' => '', 'missing' => 0, 'revision' => '',
        'localChanges' => [], 'localChangesCount' => 0, 'defaultCommitMessage' => WEBUI_UPDATE_LOCAL_COMMIT,
        'defaultMergeMessage' => WEBUI_UPDATE_MERGE_MESSAGE, 'localRevision' => '', 'preparedStash' => false,
        'originRemote' => '', 'originBranch' => '', 'publishRevision' => ''];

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
        $state['target'] = $target;
    } catch (RuntimeException $error) {
        $state['status'] = 'unavailable';
        $state['error'] = $error->getMessage();
    }

    return $state;
}

function updateReadLocalState(string $root, array $state): array
{
    $target = $state['target'] ?? null;
    unset($state['target']);
    if ($state['head'] === '') {
        return $state;
    }

    $prepared = null;
    try {
        $recovery = updateWindowsReadRecovery($root);
        if ($recovery !== null) {
            $state['recovery'] = updateWindowsDescribeRecovery($root, $recovery);
            $state['blocked'] = $state['recovery']['phase'] === 'restart'
                ? 'Conclua a etapa pendente do daemon antes de aplicar outra atualização.'
                : 'Conclua a recuperação da atualização anterior antes de aplicar outra atualização.';
        }
        $localRecovery = updateReadLocalJournal($root);
        if ($localRecovery !== null) {
            $prepared = updatePreparedLocalStash($root, $localRecovery);
            $state['preparedStash'] = $prepared !== null;
            $state['localRecovery'] = updateDescribeLocalRecovery($root, $localRecovery, $recovery !== null);
            if ($prepared === null) {
                $state['blocked'] ??= 'Conclua a recuperação das alterações locais antes de aplicar outra atualização.';
            }
        }
    } catch (RuntimeException $error) {
        $state['blocked'] = $error->getMessage();
    }

    $branch = '';
    $snapshot = null;
    $reason = $state['blocked'] ?? null;
    try {
        $branch = updateBranch($root);
        try {
            $snapshot = updateLocalSnapshot($root);
        } catch (RuntimeException $error) {
            $state['localChangesUnavailable'] = true;
            throw $error;
        }
        $state['localChanges'] = $snapshot['changes'];
        $state['localChangesCount'] = count($snapshot['changes']);
        if ($reason === null && ($state['status'] === 'available' || $snapshot['changes'] !== [])) {
            $reason = updateWorktreeStructuralBlocker($root, $branch);
            if ($reason === null && array_filter($snapshot['changes'], static fn (array $change): bool =>
                $change['untracked'] && updateLocalPrivatePath($change['path']))) {
                $policy = updateGitignorePolicyRevision($root, $target);
                if ($policy !== null && updatePendingPublish($root) === null) {
                    $state['gitignoreRevision'] = updateGitignoreReviewRevision($root, $branch, $state['head'], $policy);
                }
            }
            $reason ??= $snapshot['blocked'];
        }
        if ($reason === null && $snapshot['changes'] !== []) {
            $state['localRevision'] = updateLocalRevision($branch, $state['head'], $snapshot);
        }
        if ($state['status'] === 'available') {
            if ($reason === null && $snapshot['changes'] === []) {
                $state['revision'] = updateRevision($branch, $state['head'], $target, $snapshot, $prepared);
            } else {
                $state['blocked'] = $reason ?? 'Preserve as alterações locais antes de integrar o upstream.';
            }
        }
    } catch (RuntimeException $error) {
        $reason ??= $error->getMessage();
        if ($state['status'] === 'available') {
            $state['blocked'] = $reason;
        }
    }

    try {
        $destination = updateResolvePushDestination($root, $branch);
        $state['originRemote'] = $destination['label'];
        $state['originBranch'] = substr($destination['ref'], strlen('refs/heads/'));
        if ($snapshot === null) {
            $state['publishBlocked'] = $reason;
        } else {
            $pending = updatePendingPublish($root);
            if ($pending !== null) {
                $state['pendingPublish'] = $pending;
            }
            if ($snapshot['changes'] !== []) {
                $publishBlocker = $reason ?? updateLocalPublishPathBlocker($snapshot, $root);
                if ($publishBlocker === null) {
                    $state['publishRevision'] = updatePublishRevision($branch, $state['head'], $destination, $snapshot);
                } else {
                    $state['publishBlocked'] = $publishBlocker;
                }
            }
        }
    } catch (UpdateOriginMissing $error) {
        $state['publishBlocked'] = $error->getMessage();
    } catch (RuntimeException $error) {
        if ($state['originRemote'] === '') {
            $state['originRemote'] = $state['originBranch'] = 'Indisponível';
        }
        $state['publishBlocked'] = $error->getMessage();
    }

    return $state;
}

function checkUpdate(string $root, bool $refreshUpstream = false): array
{
    $state = updateReadReferences($root);
    if ($state['status'] === 'unavailable') {
        return updateReadLocalState($root, $state);
    }

    try {
        $cache = updateReadCache($root);
        if ($refreshUpstream || !updateCacheIsRecent($cache)) {
            updateWithLock($root, static function () use ($root, $refreshUpstream) {
                if ($refreshUpstream || !updateCacheIsRecent(updateReadCache($root))) {
                    updateFetch($root);
                }
            }, upstream: true);
            $state = updateReadReferences($root);
            $cache = updateReadCache($root);
        }
        if (($cache['ok'] ?? null) === false) {
            $state = updateUnknown($state, 'Não foi possível consultar o upstream. Tente consultar novamente.');
        }
    } catch (RuntimeException $error) {
        $state = updateUnknown($state, $error->getMessage());
    }

    return updateReadLocalState($root, $state);
}

function refreshUpdate(string $root): void
{
    updateWithLock($root, static function () use ($root) {
        updateRequireUpstream($root);
        updateFetch($root);
    }, upstream: true);
}

function applyUpdate(string $root, string $revision, bool $local = false, string $preservation = '', string $message = '',
    ?Closure $progress = null): string
{
    return updateWithLock($root, static function () use ($root, $revision, $preservation, $message, $progress): string {
        $progress?->__invoke('validate');
        if (updateWindowsReadRecovery($root) !== null) {
            throw new RuntimeException('Conclua a recuperação da atualização anterior antes de aplicar outra atualização.');
        }
        updateRequireUpstream($root);
        $branch = updateBranch($root);
        $snapshot = updateLocalSnapshot($root);
        $blocker = updateWorktreeStructuralBlocker($root, $branch) ?? $snapshot['blocked'];
        if ($blocker !== null) {
            throw new RuntimeException($blocker);
        }
        if ($snapshot['changes'] !== [] || $preservation !== '') {
            throw new RuntimeException('Foram encontradas alterações locais. Preserve-as antes de integrar o upstream.');
        }
        $journal = updateReadLocalJournal($root);
        $prepared = $journal === null ? null : updatePreparedLocalStash($root, $journal);
        if ($journal !== null && $prepared === null) {
            throw new RuntimeException('Conclua a recuperação das alterações locais antes de aplicar outra atualização.');
        }
        if (updatePendingPublish($root) !== null) {
            throw new RuntimeException('Conclua o envio pendente ao origin antes de integrar o upstream.');
        }
        $head = updateCommit($root, 'HEAD');
        $target = updateCommit($root, WEBUI_UPDATE_UPSTREAM);
        if ($head === null || $target === null || !hash_equals(updateRevision($branch, $head, $target, $snapshot, $prepared), $revision)) {
            throw new RuntimeException('A atualização exibida mudou. Recarregue a página antes de continuar.');
        }
        $message = updateMergeMessage($message);

        $progress?->__invoke('fetch');
        updateWithLock($root, static fn () => updateFetch($root), upstream: true);
        if (updateCommit($root, WEBUI_UPDATE_UPSTREAM) !== $target) {
            throw new RuntimeException('O upstream mudou durante a consulta. Revise a nova versão e tente novamente.');
        }

        $ancestor = updateGit($root, ['merge-base', '--is-ancestor', $target, $head]);
        if ($ancestor['code'] === 0) {
            return 'O upstream já está integrado ao Shikigami.';
        }
        if ($ancestor['code'] !== 1) {
            throw new RuntimeException('Não foi possível conferir o histórico do upstream.');
        }
        if ($journal === null && updateSynchronizeGitignore($root, $target)) {
            return WEBUI_UPDATE_GITIGNORE_REVIEW;
        }

        $progress?->__invoke('plan');
        $tree = updatePlanMerge($root, $head, $target);
        $impact = updateRuntimeImpact($root, $head, $tree);
        $runtime = updatePlanRuntime($root, $branch, $head, $target, $tree, $impact, $message !== WEBUI_UPDATE_MERGE_MESSAGE);
        try {
            $result = updateApplyMergePlan($root, $branch, $head, $target, $tree, $message, $runtime, $prepared, $progress);
        } catch (RuntimeException $failure) {
            $pending = updateReadLocalJournal($root);
            if (updateWindowsReadRecovery($root) === null && $pending !== null && ($pending['phase'] ?? '') !== 'prepared') {
                try {
                    updateFinishLocalPreservation($root, 'Atualização interrompida.');
                } catch (RuntimeException) {
                    throw new RuntimeException($failure->getMessage() . ' Confira a cópia das alterações na recuperação da Web UI.');
                }
            }
            throw $failure;
        }
        return updateCompleteWithLocalPreservation($root, $result, $progress);
    });
}

function updateMergeMessage(string $message): string
{
    if (strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message) || preg_match('//u', $message) !== 1) {
        throw new RuntimeException('Informe uma mensagem de merge válida, em uma linha de até 1000 bytes.');
    }
    $message = trim($message);
    return $message === '' ? WEBUI_UPDATE_MERGE_MESSAGE : $message;
}

function updatePlanMerge(string $root, string $head, string $target): string
{
    $result = updateGit($root, ['merge-tree', '--write-tree', '--name-only', '--no-messages', '-z', $head, $target], 20);
    $records = explode("\0", $result['stdout']);
    $tree = array_shift($records);
    if ($result['code'] === 1) {
        throw new RuntimeException(updateMergeConflictMessage($records));
    }
    if ($result['code'] !== 0 || !updateObjectId($tree)) {
        throw new RuntimeException('Não foi possível simular o merge. Verifique o histórico e a versão do Git no host.');
    }
    return $tree;
}

/** Limita o tamanho do diagnóstico para manter o registro da atualização legível pela Web UI. */
function updateMergeConflictMessage(array $records): string
{
    $paths = array_unique(array_filter($records, static fn (string $path): bool => $path !== ''));
    $shown = [];
    $bytes = 0;
    foreach ($paths as $path) {
        $display = '“' . updateLocalDisplayPath($path) . '”';
        $bytes += strlen($display);
        if ($bytes > 1600 || count($shown) === 5) {
            break;
        }
        $shown[] = $display;
    }
    $message = 'A atualização teria conflitos. O merge foi interrompido.';
    if ($shown !== []) {
        $message .= ' Arquivos em conflito: ' . implode(', ', $shown) . '.';
    }
    if (count($shown) < count($paths)) {
        $message .= ' Consulte o Git para ver a lista completa.';
    }
    return $message;
}

function updateApplyMergePlan(string $root, string $branch, string $head, string $target, string $tree, string $message,
    ?array $runtime, ?array $prepared, ?Closure $progress): string
{
    updateRequireMergeReady($root, $branch, $head, $tree);
    if ($prepared !== null) {
        updateUsePreparedLocalStash($root, $prepared, $target);
    }
    if ($runtime !== null) {
        updateWindowsWriteRecovery($root, $runtime);
    }
    try {
        $progress?->__invoke('merge');
        $merged = updateMerge($root, $branch, $head, $target, message: $message);
    } catch (RuntimeException $failure) {
        if ($runtime !== null && updateWindowsRecoveryPhase($root, $runtime)[0] === 'original') {
            updateWindowsClearRecovery($root);
        }
        throw $failure;
    }
    if (!updateMergedTreeMatches($root, $merged, $head, $target, $tree, $message === WEBUI_UPDATE_MERGE_MESSAGE)) {
        throw new RuntimeException('O commit produzido divergiu do plano de merge. Confira o repositório antes de continuar.');
    }
    if ($runtime === null) {
        return 'Upstream integrado. Shikigami atualizado.';
    }
    $runtime['phase'] = 'restart';
    $runtime['head'] = $merged;
    updateWindowsWriteRecovery($root, $runtime);
    return updateFinishPlannedRuntime($root, $runtime, $progress);
}

function updateCompleteWithLocalPreservation(string $root, string $message, ?Closure $progress): string
{
    $local = updateReadLocalJournal($root);
    if ($local !== null && ($local['phase'] ?? null) !== 'applied') {
        $progress?->__invoke('restore');
    }
    $result = updateFinishLocalPreservation($root, $message);
    $progress?->__invoke('verify');
    return $result;
}

function updateRequireMergeReady(string $root, string $branch, string $head, string $tree): void
{
    if (updateBranch($root) !== $branch || updateCommit($root, 'HEAD') !== $head) {
        throw new RuntimeException('A branch mudou. Recarregue a página antes de continuar.');
    }
    $snapshot = updateLocalSnapshot($root);
    if ($snapshot['changes'] === []) {
        updateRefreshLocalIndex($root, $branch, $head, $snapshot);
    }
    updateRequireCleanWorktree($root, $branch);
    updateCheckAddedPaths($root, $head, $tree);
}

function updateMerge(string $root, string $branch, string $head, string $target, bool $fastForward = false, string $message = WEBUI_UPDATE_MERGE_MESSAGE): string
{
    try {
        $options = $fastForward ? ['--ff-only']
            : [$message === WEBUI_UPDATE_MERGE_MESSAGE ? '--ff' : '--no-ff', '--strategy=ort', '--cleanup=verbatim', '-m', $message];
        updateGit($root, [...updateGitIdentityArguments($root), 'merge', '--no-edit', '--no-stat', '--no-overwrite-ignore', ...$options, $target], 25);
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
    if ($currentBranch === $branch && $currentHead === $head) {
        updateRequireCleanWorktree($root, $branch);
    }

    throw new RuntimeException('O Git não concluiu a atualização. Confira o estado do repositório antes de tentar novamente.');
}

function updateUnknown(array $state, string $message): array
{
    $state['status'] = 'unknown';
    $state['available'] = '';
    $state['missing'] = 0;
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
        // O cache evita repetir falhas nas consultas em segundo plano.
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

function updateRevision(string $branch, string $head, string $target, array $snapshot, ?array $prepared = null): string
{
    $changes = $snapshot['changes'] === [] ? '' : "\0" . $snapshot['revision'];
    $stash = $prepared === null ? '' : "\0" . $prepared['id'] . "\0" . $prepared['stash'];
    return hash('sha256', $branch . "\0" . $head . "\0" . $target . $changes . $stash);
}

/** Confere a árvore e os pais do commit esperado, inclusive após uma interrupção. */
function updateMergedTreeMatches(string $root, string $head, string $before, string $target, string $tree, bool $allowFastForward = true): bool
{
    $actual = updateGit($root, ['rev-parse', '--verify', $head . '^{tree}']);
    if ($actual['code'] !== 0 || trim($actual['stdout']) !== $tree) {
        return false;
    }
    if ($head === $target) {
        return $allowFastForward && updateGit($root, ['merge-base', '--is-ancestor', $before, $head])['code'] === 0;
    }
    $parents = updateGit($root, ['rev-list', '--parents', '-1', $head]);
    return $parents['code'] === 0 && trim($parents['stdout']) === "$head $before $target";
}

function updateBlob(string $root, string $object, string $path): ?string
{
    $result = updateGit($root, ['cat-file', 'blob', $object . ':' . $path]);
    return $result['code'] === 0 ? $result['stdout'] : null;
}

/** Detecta se o commit oferece política, preservando o suporte a templates antigos sem Python. */
function updateGitignorePolicyAvailable(string $root, ?string $revision): bool
{
    if ($revision === null) {
        return false;
    }
    $template = updateBlob($root, $revision, WEBUI_UPDATE_GITIGNORE_TEMPLATE);
    return $template !== null && (str_contains($template, '# BEGIN ONMYOJI MANAGED GITIGNORE')
        || str_contains($template, '# END ONMYOJI MANAGED GITIGNORE'));
}

function updateGitignorePolicyRevision(string $root, ?string $target = null): ?string
{
    $target ??= updateCommit($root, WEBUI_UPDATE_UPSTREAM);
    if (updateGitignorePolicyAvailable($root, $target)) {
        return $target;
    }
    $head = updateCommit($root, 'HEAD');
    return $head !== $target && updateGitignorePolicyAvailable($root, $head) ? $head : null;
}

/** A política usa o template de uma revisão imutável, sem executar código do upstream consultado. */
function updateApplyGitignorePolicy(string $root, string $revision): bool
{
    $relative = 'webui/gitignore_update.py';
    $helper = resolveOnmyojiPath($root, $relative);
    $expected = realpath($root) . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $relative);
    if ($helper === null || !is_file($helper) || !updateSamePath($helper, $expected)) {
        throw new RuntimeException('O componente local de sincronização do .gitignore está indisponível.');
    }
    $result = updateProcess($root, [updateWindowsPython($root), '-I', '-B', '-X', 'utf8', $helper, $revision], 20);
    $response = json_decode($result['stdout'], true, 8);
    if ($result['code'] === 0 && ($response['ok'] ?? null) === true && is_bool($response['changed'] ?? null)) {
        return $response['changed'];
    }
    $message = $response['message'] ?? '';
    if (is_string($message) && $message !== '' && strlen($message) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw new RuntimeException($message);
    }
    throw new RuntimeException('Não foi possível sincronizar as regras gerenciadas do .gitignore.');
}

function updateSynchronizeGitignore(string $root, ?string $target = null): bool
{
    $revision = updateGitignorePolicyRevision($root, $target);
    return $revision !== null && updateApplyGitignorePolicy($root, $revision);
}

function updateGitignoreReviewRevision(string $root, string $branch, string $head, string $policy): string
{
    $name = $root . DIRECTORY_SEPARATOR . '.gitignore';
    $local = file_exists($name) || is_link($name) ? updateLocalFingerprint($root, '.gitignore') : '';
    return hash('sha256', implode("\0", ['gitignore-review', $branch, $head, $policy, $local]));
}

/** Repara a política antes da revisão normal quando o próprio estado impede abrir a atualização. */
function updateRepairGitignore(string $root, string $revision): string
{
    return updateWithLock($root, static function () use ($root, $revision): string {
        updateRequirePreservationReady($root);
        if (updatePendingPublish($root) !== null) {
            throw new RuntimeException('Conclua o envio pendente ao origin antes de sincronizar o .gitignore.');
        }
        $branch = updateBranch($root);
        $blocker = updateWorktreeStructuralBlocker($root, $branch);
        if ($blocker !== null) {
            throw new RuntimeException($blocker);
        }
        $head = updateCommit($root, 'HEAD');
        $policy = updateGitignorePolicyRevision($root);
        if ($head === null || $policy === null || !hash_equals(updateGitignoreReviewRevision($root, $branch, $head, $policy), $revision)) {
            throw new RuntimeException('A revisão do .gitignore mudou. Recarregue a página antes de sincronizar.');
        }
        return updateApplyGitignorePolicy($root, $policy) ? WEBUI_UPDATE_GITIGNORE_REVIEW
            : 'As regras gerenciadas do .gitignore já estão atualizadas.';
    });
}

function updateVersion(string $root, string $commit): string
{
    $source = updateBlob($root, $commit, WEBUI_UPDATE_LAYOUT);
    return $source !== null && preg_match('/^SETUP_VERSION[ \t]*=[ \t]*[\'"](\d{4}\.\d{2}\.\d{2}\.\d+)[\'"][ \t]*\r?$/m', $source, $match)
        ? $match[1] : '';
}

function updateWorktreeStructuralBlocker(string $root, string $branch): ?string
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
    foreach (['MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'REBASE_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer', 'BISECT_LOG', 'index.lock'] as $operation) {
        if (file_exists($gitDirectory . '/' . $operation)) {
            return 'Conclua a operação Git em andamento antes de atualizar.';
        }
    }

    $tracked = updateGit($root, ['ls-files', '-z', '--', WEBUI_UPDATE_DIRECTORY]);
    if ($tracked['code'] !== 0) {
        return 'Não foi possível confirmar o estado do repositório.';
    }
    return $tracked['stdout'] === '' ? null : 'A área temporária da atualização contém arquivos rastreados pelo Git.';
}

function updateWorktreeBlocker(string $root, string $branch, bool $allowIndexRefresh = false): ?string
{
    $reason = updateWorktreeStructuralBlocker($root, $branch);
    if ($reason !== null) {
        return $reason;
    }
    $status = updateGit($root, ['status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none',
        '--', '.', ':(exclude)' . WEBUI_UPDATE_DIRECTORY, ...updateLocalRuntimeExclusions($root)]);
    if ($status['code'] !== 0) {
        return 'Não foi possível confirmar o estado do repositório.';
    }
    if ($status['stdout'] !== '') {
        if ($allowIndexRefresh && updateLocalSnapshot($root)['changes'] === []) {
            return null;
        }
        return 'As alterações locais mudaram. Recarregue a página antes de continuar.';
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
    if ($result['code'] !== 0) {
        throw new RuntimeException('Não foi possível conferir os destinos dos arquivos novos.');
    }
    updateCheckAddedDestinations($root, $result['stdout']);
}

function updateCheckAddedDestinations(string $root, string $names): void
{
    $directory = realpath($root);
    if ($directory === false) {
        throw new RuntimeException('Não foi possível conferir os destinos dos arquivos novos.');
    }
    clearstatcache(true);

    foreach (explode("\0", $names) as $relative) {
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
                throw new RuntimeException('A atualização substituiria um arquivo local em ' . updateLocalDisplayPath($relative) . '.');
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

function updateWithLock(string $root, callable $action, bool $upstream = false): mixed
{
    $path = updateDirectory($root) . DIRECTORY_SEPARATOR . ($upstream ? 'upstream.lock' : 'operation.lock');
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

function updateGit(string $root, array $arguments, int $timeout = 5, ?string $index = null): array
{
    $git = updateExecutable('git', $root);
    if ($git === null) {
        throw new RuntimeException('Git executável não encontrado no PATH do servidor.');
    }
    $windows = PHP_OS_FAMILY === 'Windows' ? ['-c', 'core.longpaths=true'] : [];
    return updateProcess($root, [$git, '--no-replace-objects', '--no-optional-locks', ...$windows, '-c', 'core.fsmonitor=false',
        '-c', 'credential.interactive=false', '-c', 'merge.autoStash=false', '-c', 'rerere.enabled=false',
        '-c', 'submodule.recurse=false', '-c', 'protocol.ext.allow=never', '-c', 'maintenance.auto=false', '-C', $root, ...$arguments], $timeout, $index);
}

function updateProcess(string $root, array $arguments, int $timeout, ?string $index = null): array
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
        if ($index !== null) {
            $environment['GIT_INDEX_FILE'] = $index;
        }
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
