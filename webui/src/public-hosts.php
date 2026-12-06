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
    if (!is_string($value) || strlen($value) > 512 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
        throw new RuntimeException('Dados de host inválidos.');
    }
    return $key === 'alias' ? $value : trim($value);
}

function submitPublicHosts(string $root, array $instance, string $action, array $form): string
{
    if (!in_array($action, ['save', 'link_tunnel'], true)) {
        throw new RuntimeException('Operação de hosts indisponível.');
    }
    $revision = publicHostField($form, 'revision');
    if (!preg_match('/\A[0-9]{1,14}\z/', $revision)) {
        throw new RuntimeException('Atualize a tela antes de continuar.');
    }
    $input = ['revision' => (int) $revision];
    if ($action === 'save') {
        $input['alias'] = publicHostField($form, 'alias');
        $input['origin'] = publicHostField($form, 'origin');
    } else {
        $parts = explode('|', publicHostField($form, 'tunnel_route'));
        if (count($parts) !== 2 || $parts[0] === '' || $parts[1] === '') {
            throw new RuntimeException('Selecione uma rota de túnel cadastrada.');
        }
        [$input['tunnel'], $input['route']] = $parts;
    }
    publicHostsCall($root, $instance, $action, $input);
    return $action === 'save' ? 'Host cadastrado.' : 'Túnel vinculado.';
}
