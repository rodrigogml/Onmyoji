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
        'save' => 'Host cadastrado.',
        'link_tunnel' => 'Túnel vinculado.',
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
    if ($action === 'link_tunnel') {
        $parts = explode('|', publicHostField($form, 'tunnel_route'));
        if (count($parts) !== 2 || $parts[0] === '' || $parts[1] === '') {
            throw new RuntimeException('Selecione uma rota de túnel cadastrada.');
        }
        [$input['tunnel'], $input['route']] = $parts;
    } else {
        $input['alias'] = publicHostField($form, 'alias');
        if ($action === 'save') {
            $input['origin'] = publicHostField($form, 'origin');
        } elseif ($action === 'rename') {
            $input['new_alias'] = publicHostField($form, 'new_alias');
        }
    }
    publicHostsCall($root, $instance, $action, $input);
    return $messages[$action];
}
