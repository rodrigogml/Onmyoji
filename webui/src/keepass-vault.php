<?php

declare(strict_types=1);

require_once __DIR__ . '/keepass-gateway.php';

function keepassVaultUuid(mixed $value): bool
{
    return is_string($value) && preg_match('/\A[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\z/', $value) === 1;
}

function keepassVaultArguments(string $action, array $form): array
{
    if ($action === 'browse') {
        $group = $form['group_id'] ?? '';
        $offset = $form['offset'] ?? '0';
        if (($group !== '' && !keepassVaultUuid($group)) || !is_string($offset) || preg_match('/\A[0-9]{1,9}\z/', $offset) !== 1) {
            throw new RuntimeException('Seleção de pasta inválida.', 400);
        }
        return ['group_id' => $group === '' ? null : $group, 'offset' => (int) $offset];
    }
    $entry = $form['entry_id'] ?? null;
    $field = $form['field'] ?? null;
    if (!keepassVaultUuid($entry) || !in_array($field, ['username', 'password', 'totp'], true)) {
        throw new RuntimeException('Seleção de entrada inválida.', 400);
    }
    return ['entry_id' => $entry, 'field' => $field];
}

function keepassVaultError(string $text, int $status): never
{
    portalJson(['ok' => false, 'message' => ['kind' => 'error', 'text' => $text]], $status);
}

function keepassVaultSelectionGrant(string $root, array $form): ?array
{
    $grant = keepassScreenGrant($root, 'access', $form['grant'] ?? null);
    if (($grant['mode'] ?? null) !== 'real' || $grant['selected'] === null || $grant['revision'] === null
        || ($form['profile'] ?? null) !== $grant['selected']) {
        return null;
    }
    return $grant;
}

function keepassVaultSelectProfile(string $root, array $form): void
{
    if (keepassVaultSelectionGrant($root, $form) === null) {
        throw new RuntimeException('Desbloqueie a ferramenta para selecionar um cofre.', 403);
    }
    keepassUnlockForgetProfile($root);
}

/** Entrega conteúdo somente à autorização real que abriu o perfil, inclusive após a consulta. */
function keepassVaultRespond(string $root, string $action, array $form): never
{
    $token = $form['grant'] ?? null;
    $grant = keepassVaultSelectionGrant($root, $form);
    $locked = 'Desbloqueie a ferramenta e abra o cofre para continuar.';
    if ($grant === null) {
        keepassVaultError($locked, 403);
    }
    try {
        $arguments = keepassVaultArguments($action, $form);
        $data = keepassGatewayCall($root, readInstance($root), $action, $arguments + [
            'profile' => $grant['selected'], 'revision' => $grant['revision'],
        ], 10);
        if (keepassScreenGrant($root, 'access', $token) === null) {
            keepassVaultError($locked, 403);
        }
        keepassUnlockTouch($root);
    } catch (KeePassWebException $error) {
        if ($error->reason === 'stale_revision') {
            keepassUnlockClear('access');
            keepassVaultError('Os perfis mudaram. Desbloqueie a ferramenta novamente.', 403);
        }
        $message = match ($error->reason) {
            'group_not_found', 'entry_not_found', 'entry_denied' => 'A pasta ou entrada não está disponível neste perfil.',
            'invalid_totp', 'totp_invalid', 'totp_missing' => 'O código TOTP não está disponível para esta entrada.',
            default => 'Não foi possível consultar este conteúdo do cofre.',
        };
        keepassVaultError($message, 422);
    } catch (RuntimeException $error) {
        if ($error->getCode() === 400) {
            keepassVaultError($error->getMessage(), 400);
        }
        if (keepassScreenGrant($root, 'access', $token) === null) {
            keepassVaultError($locked, 403);
        }
        keepassVaultError('Não foi possível consultar este conteúdo do cofre.', 422);
    }
    portalJson(['ok' => true, 'data' => $data, 'serverTime' => time()]);
}
