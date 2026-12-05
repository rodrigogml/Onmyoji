<?php

declare(strict_types=1);

require_once __DIR__ . '/keepass-gateway.php';

function keepassVaultUuid(mixed $value): bool
{
    return is_string($value) && preg_match('/\A[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\z/', $value) === 1;
}

function keepassVaultArguments(string $action, array $form): array
{
    if ($action === 'catalog') {
        return [];
    }
    if ($action === 'browse' || $action === 'search') {
        $offset = $form['offset'] ?? '0';
        if (!is_string($offset) || preg_match('/\A[0-9]{1,9}\z/', $offset) !== 1) {
            throw new RuntimeException('Página inválida.', 400);
        }
        if ($action === 'search') {
            $query = $form['query'] ?? null;
            if (!is_string($query) || strlen($query) > 1024
                || preg_match('/\A[^\x00-\x08\x0a-\x1f\x7f]{1,256}\z/u', $query) !== 1
                || preg_match('/(*UCP)\S/u', $query) !== 1) {
                throw new RuntimeException('Informe até 256 caracteres para buscar no cofre.', 400);
            }
            return ['query' => $query, 'offset' => (int) $offset];
        }
        $group = $form['group_id'] ?? '';
        if ($group !== '' && !keepassVaultUuid($group)) {
            throw new RuntimeException('Seleção de pasta inválida.', 400);
        }
        return ['group_id' => $group === '' ? null : $group, 'offset' => (int) $offset];
    }
    $entry = $form['entry_id'] ?? null;
    if (!keepassVaultUuid($entry)) {
        throw new RuntimeException('Seleção de entrada inválida.', 400);
    }
    if ($action === 'details') {
        return ['entry_id' => $entry];
    }
    $field = $form['field'] ?? null;
    if (!in_array($field, ['username', 'password', 'totp', 'custom'], true)) {
        throw new RuntimeException('Campo da entrada inválido.', 400);
    }
    $arguments = ['entry_id' => $entry, 'field' => $field];
    if ($field === 'custom') {
        $key = $form['key'] ?? null;
        if (!is_string($key) || strlen($key) > 1024 || preg_match('/\A[^\x00-\x1f\x7f]+\z/u', $key) !== 1
            || preg_match('/(*UCP)\S/u', $key) !== 1) {
            throw new RuntimeException('Campo da entrada inválido.', 400);
        }
        $arguments['key'] = $key;
    }
    return $arguments;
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
            'secret_not_found' => 'O campo solicitado não está disponível para esta entrada.',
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
    $serverTimeMs = (int) floor(microtime(true) * 1000);
    portalJson(['ok' => true, 'data' => $data, 'serverTime' => intdiv($serverTimeMs, 1000), 'serverTimeMs' => $serverTimeMs]);
}
