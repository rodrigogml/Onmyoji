<?php

declare(strict_types=1);

function buildUpdateGuide(array $update, bool $local, ?array $job): array
{
    $available = $update['status'] === 'available';
    $current = $update['status'] === 'current';
    $version = $update['available'];
    $guide = [
        'stage' => $current ? 'current' : 'unavailable',
        'title' => $available ? 'Atualização disponível' : 'Atualização do Shikigami',
        'message' => match (true) {
            $available && $version !== '' => 'Há uma nova versão disponível, ' . $version . '.',
            $available => 'Há uma nova revisão disponível no upstream.',
            $current => 'Você já está executando a última versão disponível.',
            default => 'Consulte o upstream para verificar a versão disponível.',
        },
        'detail' => '',
        'dialogTitle' => 'Atualização do sistema',
        'dialogMessage' => '',
        'failure' => ($job['status'] ?? null) === 'error'
            && ($available || isset($update['recovery']) || isset($update['localRecovery'])) ? $job['message'] : '',
        'revision' => '',
        'canOpen' => $available,
        'canRun' => false,
        'canPublish' => false,
        'publishRevision' => '',
        'publishBlocked' => '',
        'mergeMessage' => $update['defaultMergeMessage'] ?? 'Merge upstream/main',
        'commitMessage' => $update['defaultCommitMessage'] ?? 'Configurações do Shikigami',
        'job' => $job,
        'actions' => [],
    ];
    if (in_array($job['status'] ?? null, ['queued', 'running'], true)) {
        return ['stage' => 'busy', 'title' => 'Atualização em andamento', 'message' => $job['message']] + $guide;
    }

    $recovery = $update['recovery'] ?? null;
    if ($recovery !== null) {
        $restart = $recovery['phase'] === 'restart';
        $canControl = PHP_OS_FAMILY !== 'Windows' || $local;
        $canRun = $canControl && $recovery['phase'] !== 'manual';
        $migrationOnly = $restart && ($recovery['restart'] ?? true) === false;
        $label = $migrationOnly ? 'Concluir instalação' : 'Reiniciar daemon';
        return [
            'stage' => $restart ? 'restart' : 'recovery',
            'title' => $restart ? 'Instalação pendente' : 'Atualização pendente',
            'dialogTitle' => $restart ? 'Completar a instalação do Shikigami' : 'Retomar a atualização',
            'message' => $recovery['message'],
            'detail' => $canControl ? '' : 'Abra esta tela no próprio computador Windows para concluir esta etapa.',
            'revision' => $recovery['revision'],
            'canOpen' => true,
            'canRun' => $canRun,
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
        'stage' => 'merge', 'dialogTitle' => 'Baixar a atualização do Shikigami',
        'dialogMessage' => 'A cópia local está pronta para incorporar upstream/main à branch atual.',
        'revision' => $update['revision'], 'canRun' => true,
    ] + $guide;
}
