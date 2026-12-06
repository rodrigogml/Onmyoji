<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

function publicHostsCall(string $root, array $instance, string $action, array $input = []): array
{
    return webPythonOperation($root, $instance, 'onmyoji_daemon.public_hosts.web',
        'Hosts da aplicação', $action, $action === 'probe' ? 16 : 10, $input, maxOutputBytes: 1048576);
}

function publicHostField(array $form, string $key): string
{
    $value = $form[$key] ?? '';
    if (!is_string($value) || strlen($value) > 512 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
        throw new RuntimeException('Dados de host inválidos.');
    }
    return trim($value);
}

function submitPublicHosts(string $root, array $instance, string $action, array $form, ?array &$results): array
{
    $fields = match ($action) {
        'save' => ['alias', 'source', 'origin', 'tunnel_route'],
        'set_default' => ['service', 'host'],
        'probe', 'start_external' => ['alias', 'service'],
        'confirm_external' => ['alias', 'service', 'nonce'],
        'preview_import' => [],
        'apply_import' => ['preview_id'],
        default => throw new RuntimeException('Operação de hosts indisponível.'),
    };
    $input = [];
    foreach ($fields as $field) {
        $input[$field] = publicHostField($form, $field);
    }
    if (!in_array($action, ['preview_import', 'apply_import'], true)) {
        $revision = publicHostField($form, 'revision');
        if (!preg_match('/\A[0-9]{1,14}\z/', $revision)) {
            throw new RuntimeException('Atualize a tela antes de continuar.');
        }
        $input['revision'] = (int) $revision;
    }
    if ($action === 'save') {
        $input = match ($input['source']) {
            'direct' => array_intersect_key($input, array_flip(['alias', 'origin', 'revision'])),
            'tunnel' => (static function (array $values): array {
                $parts = explode('|', $values['tunnel_route']);
                if (count($parts) !== 2 || $parts[0] === '' || $parts[1] === '') {
                    throw new RuntimeException('Selecione uma rota de túnel cadastrada.');
                }
                return ['alias' => $values['alias'], 'revision' => $values['revision'], 'tunnel' => $parts[0], 'route' => $parts[1]];
            })($input),
            default => throw new RuntimeException('Escolha a forma de acesso ao host.'),
        };
    }
    if ($action === 'set_default' && $input['host'] === '') {
        $input['host'] = null;
    }
    if (in_array($action, ['apply_import', 'confirm_external'], true) && ($form['confirm'] ?? null) !== '1') {
        throw new RuntimeException('Confirme a operação para continuar.');
    }
    if ($action === 'apply_import') {
        $input['confirm'] = true;
    }
    $data = publicHostsCall($root, $instance, $action, $input);
    if (in_array($action, ['preview_import', 'start_external'], true)) {
        $results[$action] = $data;
    } elseif ($action === 'apply_import') {
        unset($results['preview_import']);
    } elseif ($action === 'confirm_external') {
        unset($results['start_external']);
    }
    $text = match ($action) {
        'save' => 'Host salvo.',
        'set_default' => 'Padrão do serviço salvo.',
        'preview_import' => 'Prévia de importação preparada.',
        'apply_import' => 'Importação concluída.',
        'start_external' => 'Link de validação criado.',
        default => $data['message'] ?? 'Validação concluída.',
    };
    $kind = $action === 'probe' && ($data['code'] ?? '') !== 'verified' ? 'warning' : 'success';
    return ['text' => $text, 'kind' => $kind];
}
