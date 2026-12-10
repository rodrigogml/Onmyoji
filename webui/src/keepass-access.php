<?php

declare(strict_types=1);

require_once __DIR__ . '/keepass-unlock.php';

const KEEPASS_ACCESS_FAILURE = 'Falha ao acessar o KeePass. Verifique a versão da ferramenta.';

function keepassScreenScope(string $section): ?string
{
    return match ($section) {
        'keepass', 'mcp-nfse' => 'settings',
        'keepass-access' => 'access',
        default => null,
    };
}

/** Confirma a autorização que originou o evento, inclusive após novo desbloqueio em outra aba. */
function keepassScreenGrant(string $root, string $scope, mixed $token): ?array
{
    if (!keepassUnlockIdentifier($token)) {
        return null;
    }
    $grant = keepassUnlockState($root, $scope);
    return $grant !== null && hash_equals($grant['grant'], $token) ? $grant : null;
}

/** Revoga a tela de origem apenas quando a navegação atravessa o seu escopo. */
function keepassScreenLeave(string $root, ?string $destination, mixed $header): void
{
    if (is_string($header) && preg_match('/\A(access|settings):([a-f0-9]{64})\z/', $header, $source) === 1
        && $destination !== $source[1] && keepassScreenGrant($root, $source[1], $source[2]) !== null) {
        keepassUnlockClear($source[1]);
    }
}

/** Exige uma autorização real da tela de configuração antes de executar uma operação de perfil. */
function keepassSettingsRequireReal(string $root): void
{
    if ((keepassUnlockState($root, 'settings')['mode'] ?? null) !== 'real') {
        throw new RuntimeException('Desbloqueie as configurações dos cofres para continuar.', 403);
    }
}

function keepassAccessSelection(array $form): array
{
    $name = $form['name'] ?? null;
    $revision = $form['revision'] ?? null;
    if (!keepassUnlockProfileName($name) || !keepassUnlockIdentifier($revision)) {
        throw new RuntimeException('Selecione um perfil da lista para continuar.');
    }
    return ['name' => $name, 'revision' => $revision];
}

/** Projeta o mesmo catálogo para qualquer sessão desbloqueada, sem consultar o banco. */
function keepassAccessPanelState(string $root, array $instance): array
{
    $state = ['configured' => keepassUnlockConfigured($root)];
    $grant = keepassUnlockState($root);
    if ($grant === null) {
        return $state;
    }

    try {
        $catalog = keepassCall($root, $instance, 'access_profiles');
        $revision = $catalog['revision'] ?? null;
        $profiles = $catalog['profiles'] ?? null;
        if (!keepassUnlockIdentifier($revision) || !is_array($profiles) || !array_is_list($profiles)
            || array_filter($profiles, 'keepassUnlockProfileName') !== $profiles) {
            throw new RuntimeException('Catálogo de cofres inválido.');
        }
        if ($grant['revision'] !== null && !hash_equals($grant['revision'], $revision)) {
            keepassUnlockClear('access');
            return $state;
        }
        return $state + ['catalog' => ['revision' => $revision, 'profiles' => $profiles]];
    } catch (RuntimeException) {
        return $state + ['catalog' => null];
    }
}

/** Retorna o índice do perfil depois de validar a autorização real no servidor. */
function keepassAccessOpen(string $root, array $form): array
{
    $deadline = hrtime(true) + 6_000_000_000;
    $grant = keepassScreenGrant($root, 'access', $form['grant'] ?? null);
    if ($grant === null) {
        throw new RuntimeException('Desbloqueie o cofre para continuar.', 403);
    }
    if ($grant['mode'] === 'real') {
        try {
            $selection = keepassAccessSelection($form);
            if ($grant['revision'] !== null && !hash_equals($grant['revision'], $selection['revision'])) {
                keepassUnlockClear('access');
            } else {
                $catalog = keepassGatewayCall($root, readInstance($root), 'catalog', [
                    'profile' => $selection['name'], 'revision' => $selection['revision'],
                ], 5);
                keepassUnlockTouch($root, $selection['revision'], $selection['name']);
                return $catalog;
            }
        } catch (RuntimeException) {
            // O erro público e o prazo de resposta são compartilhados com a sessão de disfarce.
        }
    }
    try {
        keepassUnlockTouch($root);
    } catch (RuntimeException) {
        // A revogação durante a tentativa não altera a resposta de abertura.
    }
    while (($remaining = $deadline - hrtime(true)) > 0) {
        time_nanosleep(intdiv($remaining, 1_000_000_000), $remaining % 1_000_000_000);
    }
    throw new RuntimeException(KEEPASS_ACCESS_FAILURE);
}
