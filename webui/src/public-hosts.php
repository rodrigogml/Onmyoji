<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function publicHostsCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = match ($action) {
        'oauth_enable' => 25,
        'oauth_test' => 15,
        default => 10,
    };
    return webPythonOperation($root, $instance, 'onmyoji_daemon.public_hosts.web',
        'Hosts da aplicação', $action, $timeout, $input, maxOutputBytes: 1048576);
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

function submitPublicHosts(string $root, array $instance, string $action, array $form): array
{
    if ($action === 'oauth_enable') {
        if (($form['confirm'] ?? null) !== '1') {
            throw new RuntimeException('Confirme a ativação do serviço Callbacks.');
        }
        return publicHostsCall($root, $instance, $action, ['confirm' => true]);
    }
    $messages = [
        'save' => 'Host vinculado à Web UI.',
        'save_mini_app' => 'Host vinculado à Mini App.',
        'rename' => 'Alias do host atualizado.',
        'delete' => 'Host excluído do catálogo.',
    ];
    $revision = publicHostField($form, 'revision');
    if (!preg_match('/\A[0-9]{1,14}\z/', $revision)) {
        throw new RuntimeException('Atualize a tela antes de continuar.');
    }
    $input = ['revision' => (int) $revision];
    if (in_array($action, ['oauth_save', 'oauth_test', 'oauth_external_start', 'oauth_external_confirm'], true)) {
        // Só o valor vazio explícito do seletor pode remover o vínculo.
        $input['origin'] = publicHostField($form, 'origin');
        if (($form['origin'] ?? null) !== $input['origin'] || ($input['origin'] === '' && $action !== 'oauth_save')) {
            throw new RuntimeException('Selecione um host da Web UI.');
        }
        if ($action === 'oauth_external_confirm') {
            $input['nonce'] = publicHostField($form, 'nonce');
        }
        return publicHostsCall($root, $instance, $action, $input);
    }
    if (!isset($messages[$action])) {
        throw new RuntimeException('Operação de hosts indisponível.');
    }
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
    return ['message' => $messages[$action]];
}
