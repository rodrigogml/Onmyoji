<?php

declare(strict_types=1);

function buildUpdateGuide(array $update, ?array $job, bool $hasNewerVersion, string $restartRevision): array
{
    $available = $update['status'] === 'available';
    $current = $update['status'] === 'current';
    $version = $update['available'];
    $guide = [
        'stage' => $current ? 'current' : 'unavailable',
        'title' => match (true) {
            $hasNewerVersion => 'Atualização disponível',
            $available => 'Integração do upstream pendente',
            default => 'Atualização do Shikigami',
        },
        'message' => match (true) {
            $hasNewerVersion => 'Há uma nova versão disponível, ' . $version . '.',
            $available => 'Há commits do upstream pendentes de integração.',
            $current => 'Todos os commits do upstream estão integrados ao Shikigami.',
            default => 'Consulte o upstream para verificar a versão disponível.',
        },
        'detail' => '',
        'dialogTitle' => 'Atualização do sistema',
        'dialogMessage' => '',
        'revision' => '',
        'canOpen' => $available,
        'restartOnly' => false,
        'canRun' => false,
        'canPublish' => false,
        'publishRevision' => '',
        'publishBlocked' => '',
        'mergeMessage' => $update['defaultMergeMessage'] ?? WEBUI_UPDATE_MERGE_MESSAGE,
        'commitMessage' => $update['defaultCommitMessage'] ?? 'Configurações do Shikigami',
        'job' => $job,
        'actions' => [],
    ];
    if (in_array($job['status'] ?? null, ['queued', 'running'], true)) {
        $restartOnly = ($job['operation'] ?? null) === 'restart';
        return ['stage' => 'busy', 'title' => $restartOnly ? 'Reinício do daemon em andamento' : 'Atualização em andamento',
            'message' => $job['message'], 'restartOnly' => $restartOnly] + $guide;
    }

    $recovery = $update['recovery'] ?? null;
    if ($recovery !== null) {
        $restart = $recovery['phase'] === 'restart';
        $canRun = $recovery['phase'] !== 'manual';
        $migrationOnly = $restart && ($recovery['restart'] ?? true) === false;
        $label = $migrationOnly ? 'Concluir instalação' : 'Reiniciar daemon';
        return [
            'stage' => $restart ? 'restart' : 'recovery',
            'title' => $restart ? 'Instalação pendente' : 'Atualização pendente',
            'dialogTitle' => $restart ? 'Completar a instalação do Shikigami' : 'Retomar a atualização',
            'message' => $recovery['message'],
            'revision' => $recovery['revision'],
            'canOpen' => true,
            'canRun' => $canRun,
            'restartOnly' => $restart && !$migrationOnly && empty($recovery['migration']) && $restartRevision !== '',
            'actions' => $canRun ? [[
                'id' => 'update:resume', 'label' => $restart ? $label : 'Retomar atualização', 'revision' => $recovery['revision'],
            ]] : [],
        ] + $guide;
    }

    $localRecovery = $update['localRecovery'] ?? null;
    if ($localRecovery !== null && (empty($update['preparedStash']) || !$available || $update['revision'] === '')) {
        $actions = [];
        if (!empty($localRecovery['canRestore'])) {
            $actions[] = ['id' => 'update:restore-local', 'label' => 'Reaplicar alterações', 'revision' => $localRecovery['revision']];
        }
        if (!empty($localRecovery['canKeep'])) {
            $actions[] = ['id' => 'update:keep-backup', 'label' => 'Manter cópia no Git', 'revision' => $localRecovery['revision']];
        }
        return [
            'stage' => 'recovery', 'title' => 'Atualização pendente', 'dialogTitle' => 'Recuperar alterações locais',
            'message' => $localRecovery['message'], 'canOpen' => true, 'canRun' => $actions !== [], 'actions' => $actions,
        ] + $guide;
    }

    if (!empty($update['gitignoreRevision'])) {
        return [
            'stage' => 'gitignore', 'dialogTitle' => 'Sincronizar o .gitignore', 'canOpen' => true, 'canRun' => true,
            'detail' => 'Sincronize as exclusões gerenciadas para retirar os arquivos operacionais da revisão de alterações.',
            'actions' => [['id' => 'update:synchronize-gitignore', 'label' => 'Sincronizar exclusões', 'revision' => $update['gitignoreRevision']]],
        ] + $guide;
    }
    if ($restartRevision !== '' && !isset($update['blocked'])) {
        return [
            'stage' => 'restart', 'title' => 'Reinício do daemon pendente', 'dialogTitle' => 'Reiniciar daemon',
            'message' => 'Reinicie o daemon para carregar a versão instalada.',
            'dialogMessage' => 'O daemon e os módulos habilitados serão reiniciados para carregar a versão instalada.',
            'canOpen' => true, 'canRun' => true, 'restartOnly' => true,
            'actions' => [['id' => 'update:restart-daemon', 'label' => 'Reiniciar daemon', 'revision' => $restartRevision]],
        ] + $guide;
    }
    if (!$available) {
        return ['detail' => $update['blocked'] ?? ''] + $guide;
    }
    if (isset($update['pendingPublish'])) {
        $revision = $update['pendingPublish']['revision'];
        return [
            'stage' => 'publish', 'dialogTitle' => 'Concluir o envio ao origin', 'canRun' => true, 'revision' => $revision,
            'dialogMessage' => 'O commit foi criado. Conclua o envio ao repositório do Shikigami para continuar.',
            'actions' => [['id' => 'update:retry-push', 'label' => 'Tentar push novamente', 'revision' => $revision]],
        ] + $guide;
    }
    $localRevision = $update['localRevision'] ?? '';
    if ($localRevision !== '') {
        $publishRevision = $update['publishRevision'] ?? '';
        return [
            'stage' => 'local', 'dialogTitle' => 'Preservar alterações locais',
            'dialogMessage' => 'Salve as alterações locais para continuar com a atualização.',
            'revision' => $localRevision, 'canRun' => true, 'canPublish' => $publishRevision !== '',
            'publishRevision' => $publishRevision, 'publishBlocked' => $update['publishBlocked'] ?? '',
        ] + $guide;
    }
    if ($update['revision'] === '') {
        return ['stage' => 'blocked', 'dialogTitle' => 'Preparar a atualização do Shikigami',
            'detail' => $update['blocked'] ?? ''] + $guide;
    }
    return [
        'stage' => 'merge',
        'dialogTitle' => $hasNewerVersion ? 'Baixar a atualização do Shikigami' : 'Integrar alterações do upstream',
        'dialogMessage' => 'O painel integra o upstream à branch atual e reinicia o daemon quando necessário.',
        'revision' => $update['revision'], 'canRun' => true,
    ] + $guide;
}
