<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Envia ao backend somente os campos declarados para a operação EccoVox. */
function eccovoxCall(string $root, array $instance, string $operation, array $form = []): array
{
    $profile = ['description', 'base_url', 'allow_private_network', 'voice', 'language',
        'default_output_directory', 'readable_roots', 'writable_roots'];
    $fields = match ($operation) {
        'status' => [],
        'defaults' => ['revision', 'request_timeout_seconds', 'max_audio_bytes', 'max_text_characters'],
        'capabilities' => ['name', 'source', 'base_url', 'allow_private_network'],
        'test' => ['name'],
        'enable', 'disable' => ['name', 'revision'],
        'remove' => ['name', 'revision', 'confirm'],
        'create', 'edit' => ['name', 'revision', ...$profile],
        default => throw new RuntimeException('Operação EccoVox inválida.'),
    };
    $input = array_intersect_key($form, array_fill_keys($fields, true));
    foreach ($input as $key => $value) {
        $limit = in_array($key, ['readable_roots', 'writable_roots'], true) ? 4096 : 2048;
        if (!is_string($value) || strlen($value) > $limit || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do EccoVox inválidos.');
        }
    }
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.eccovox.web',
        'do EccoVox', $operation, 35, $input, maxInputBytes: 24576, maxOutputBytes: 1048576);
}
