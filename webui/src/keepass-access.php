<?php

declare(strict_types=1);

require_once __DIR__ . '/keepass-unlock.php';

const KEEPASS_ACCESS_FAILURE = 'Falha ao acessar o KeePass. Verifique a versão da ferramenta.';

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
            keepassUnlockClear();
            return $state;
        }
        return $state + ['catalog' => ['revision' => $revision, 'profiles' => $profiles]];
    } catch (RuntimeException) {
        return $state + ['catalog' => null];
    }
}

/** A ponte recebe a seleção somente depois de validar a autorização real no servidor. */
function keepassAccessOpen(string $root, array $form): void
{
    $deadline = hrtime(true) + 6_000_000_000;
    $grant = keepassUnlockState($root);
    if ($grant === null) {
        throw new RuntimeException('Desbloqueie o cofre para continuar.', 403);
    }
    if ($grant['mode'] === 'real') {
        try {
            $selection = keepassAccessSelection($form);
            if ($grant['revision'] !== null && !hash_equals($grant['revision'], $selection['revision'])) {
                keepassUnlockClear();
            } else {
                keepassCall($root, readInstance($root), 'access_open', $selection);
                keepassUnlockTouch($root, $selection['revision'], $selection['name']);
                return;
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

function keepassAccessDiagnose(string $root, array $form): void
{
    $grant = keepassUnlockState($root);
    if (($grant['mode'] ?? null) !== 'real') {
        throw new RuntimeException('Desbloqueie a ferramenta para executar o diagnóstico.', 403);
    }
    $selection = keepassAccessSelection($form);
    if ($grant['revision'] !== null && !hash_equals($grant['revision'], $selection['revision'])) {
        keepassUnlockClear();
        throw new RuntimeException('Desbloqueie a ferramenta para executar o diagnóstico.', 403);
    }
    $result = keepassCall($root, readInstance($root), 'access_diagnose', $selection);
    $state = $result['state'] ?? null;
    if (!in_array($state, ['ready', 'incompatible', 'unavailable', 'open_failed'], true)) {
        throw new RuntimeException('O diagnóstico do KeePass não confirmou o resultado.');
    }
    $version = $result['version'] ?? '';
    keepassUnlockTouch($root);
    $_SESSION['keepassAccessDiagnostic'] = [
        'grant' => $grant['grant'],
        'profile' => $selection['name'],
        'revision' => $selection['revision'],
        'version' => is_string($version) && preg_match('/\A[0-9][0-9A-Za-z.+-]{0,63}\z/', $version) === 1 ? $version : '',
        'list' => ($result['capabilities']['list'] ?? null) === true,
        'totp' => ($result['capabilities']['totp'] ?? null) === true,
        'state' => $state,
    ];
}

/** Consome o resultado somente na mesma sessão de acesso real que executou o diagnóstico. */
function keepassAccessDiagnostic(string $root): ?array
{
    $result = $_SESSION['keepassAccessDiagnostic'] ?? null;
    unset($_SESSION['keepassAccessDiagnostic']);
    $grant = $result === null ? null : keepassUnlockState($root);
    return ($grant['mode'] ?? null) === 'real' && $grant['grant'] === $result['grant'] ? $result : null;
}
