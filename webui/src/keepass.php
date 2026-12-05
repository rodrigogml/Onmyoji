<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

final class KeePassWebException extends RuntimeException
{
    public function __construct(public readonly string $reason, string $message)
    {
        parent::__construct($message);
    }
}

function keepassCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = match ($action) {
        'status' => 20,
        'create' => 180,
        'access_profiles', 'access_open' => 5,
        'access_diagnose' => 12,
        default => 90,
    };
    try {
        return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.credentials.web', 'KeePass', $action, $timeout, $input,
            ['password', 'password_confirmation'], maxInputBytes: 32768);
    } catch (WebPythonOperationException $error) {
        throw new KeePassWebException($error->reason, $error->getMessage());
    }
}

/** Encaminha apenas os campos da ação. Senhas seguem com os espaços originais por stdin. */
function submitKeePass(string $root, string $action, array $form): string
{
    $fields = match ($action) {
        'create' => ['mode', 'database', 'executable', 'roots', 'password', 'password_confirmation', 'confirm', 'file_revision', 'windows_target'],
        'update' => ['database', 'executable', 'roots'],
        'auth' => ['windows_target'],
        'password' => ['password', 'provider'],
        'remove' => ['confirm'],
        'test' => [],
        default => throw new RuntimeException('Operação KeePass inválida.', 400),
    };
    $revision = $form['revision'] ?? null;
    if (!is_string($revision) || preg_match('/\A[0-9a-f]{64}\z/', $revision) !== 1) {
        throw new RuntimeException('Atualize a página antes de continuar.');
    }
    $input = [];
    foreach (['name', 'revision', ...$fields] as $field) {
        if (!array_key_exists($field, $form)) {
            continue;
        }
        $value = $form[$field];
        if (!is_string($value) || strlen($value) > 16384 || !preg_match('//u', $value) || preg_match('/[\x00-\x1f\x7f]/', $value)) {
            throw new RuntimeException('Dados KeePass inválidos.', 400);
        }
        $input[$field] = $value;
    }
    if ($action !== 'test') {
        ignore_user_abort(true);
    }
    $response = keepassCall($root, readInstance($root), $action, $input);
    $message = $response['message'] ?? null;
    if (!is_string($message) || $message === '' || strlen($message) > 1000 || preg_match('/[\x00-\x1f\x7f]/', $message)) {
        throw new RuntimeException('O KeePass não confirmou o resultado da operação.');
    }
    return $message;
}
