<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function publicHostsCall(string $root, array $instance, string $action, array $input = []): array
{
    return webPythonOperation($root, $instance, 'onmyoji_daemon.public_hosts.web',
        'Hosts da aplicação', $action, 10, $input, maxOutputBytes: 1048576);
}

function publicHostField(array $form, string $key): string
{
    $value = $form[$key] ?? '';
    $isAlias = in_array($key, ['alias', 'new_alias'], true);
    if (!is_string($value) || strlen($value) > 512 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
        throw new RuntimeException('Dados de host inválidos.');
    }
    return $isAlias ? $value : trim($value);
}

function submitPublicHosts(string $root, array $instance, string $action, array $form): string
{
    $messages = [
        'save' => 'Host vinculado à Web UI.',
        'save_mini_app' => 'Host vinculado à Mini App.',
        'rename' => 'Alias do host atualizado.',
        'delete' => 'Host excluído do catálogo.',
    ];
    if (!isset($messages[$action])) {
        throw new RuntimeException('Operação de hosts indisponível.');
    }
    $revision = publicHostField($form, 'revision');
    if (!preg_match('/\A[0-9]{1,14}\z/', $revision)) {
        throw new RuntimeException('Atualize a tela antes de continuar.');
    }
    $input = ['revision' => (int) $revision];
    $input['alias'] = publicHostField($form, 'alias');
    if ($action === 'save' || $action === 'save_mini_app') {
        $input['origin'] = publicHostField($form, 'origin');
    }
    if ($action === 'save_mini_app') {
        $input['mini_app'] = publicHostField($form, 'mini_app');
    } elseif ($action === 'rename') {
        $input['new_alias'] = publicHostField($form, 'new_alias');
    }
    publicHostsCall($root, $instance, $action, $input);
    return $messages[$action];
}
