<?php

declare(strict_types=1);

const ONMYOJI_CONFIG_TOML_STRING = <<<'REGEX'
"(?:[^"\\\x00-\x1f\x7f]|\\["\\bfnrt]|\\u[0-9a-fA-F]{4})*"|'[^'\x00-\x08\x0a-\x1f\x7f]*'
REGEX;

function readInstance(string $root): array
{
    $instance = [
        'name' => 'Onmyōji',
        'installed' => false,
        'executable' => '',
        'workspace' => '',
        'model' => '',
        'reasoning' => '',
        'sandbox' => '',
        'approval' => '',
        'pythonMode' => '',
        'pythonExecutable' => '',
        'pythonBase' => '',
        'writableDirectories' => [],
        'version' => '',
    ];

    try {
        $versionFile = readOnmyojiFile($root, 'onmyoji-daemon/src/onmyoji_daemon/state_layout.py');
        if ($versionFile !== null && preg_match('/^SETUP_VERSION[ \t]*=[ \t]*"(\d{4}\.\d{2}\.\d{2}\.\d+)"[ \t]*\r?$/m', $versionFile, $version)) {
            $instance['version'] = $version[1];
        }
    } catch (RuntimeException) {
        $instance['error'] = 'Não foi possível ler a versão do Onmyōji.';
    }

    try {
        $contents = readOnmyojiFile($root, 'configs/onmyoji-system.toml');
        if ($contents === null) {
            return $instance;
        }

        $fields = [
            'shikigami' => ['identity' => 'name', 'installed' => 'installed'],
            'python' => ['mode' => 'pythonMode', 'executable' => 'pythonExecutable', 'base_python' => 'pythonBase'],
            'codex' => [
                'executable' => 'executable',
                'project_directory' => 'workspace',
                'model' => 'model',
                'model_reasoning_effort' => 'reasoning',
                'sandbox_mode' => 'sandbox',
                'approval_policy' => 'approval',
                'additional_writable_directories' => 'writableDirectories',
            ],
        ];
        $values = [];
        $section = '';
        $sections = [];
        $keys = [];
        $schema = null;

        foreach (explode("\n", $contents) as $line) {
            $line = trim($line, " \t\r");
            if ($line === '' || str_starts_with($line, '#')) {
                continue;
            }
            if (preg_match('/^\[([A-Za-z0-9_-]+)\][ \t]*(?:#.*)?$/D', $line, $table)) {
                $section = $table[1];
                if (isset($sections[$section])) {
                    throw new RuntimeException();
                }
                $sections[$section] = true;
                continue;
            }
            if (!preg_match('/^([A-Za-z0-9_-]+)[ \t]*=[ \t]*(.+)$/D', $line, $field)) {
                throw new RuntimeException();
            }
            $key = $field[1];
            if (isset($keys[$section][$key])) {
                throw new RuntimeException();
            }
            $keys[$section][$key] = true;
            $value = parseOnmyojiValue($field[2]);
            if ($section === '' && $key === 'schema_version') {
                $schema = $value;
            }
            if (isset($fields[$section][$key])) {
                $name = $fields[$section][$key];
                $valid = match ($name) {
                    'installed' => is_bool($value),
                    'writableDirectories' => is_array($value) && array_is_list($value)
                        && count(array_filter($value, 'is_string')) === count($value),
                    default => is_string($value),
                };
                if (!$valid) {
                    throw new RuntimeException();
                }
                $values[$name] = $value;
            }
        }

        if (!in_array($schema, [1, 2], true)) {
            throw new RuntimeException();
        }
        if (isset($values['name'])) {
            $name = trim($values['name']);
            $values['name'] = $name !== '' ? $name : $instance['name'];
        }

        return array_replace($instance, $values);
    } catch (RuntimeException) {
        $instance['error'] = 'Não foi possível ler a configuração local da instância.';

        return $instance;
    }
}

function onmyojiPathWithin(string $path, string $directory): bool
{
    if (PHP_OS_FAMILY === 'Windows') {
        $prefix = rtrim(str_replace('\\', '/', $directory), '/') . '/';

        return strncasecmp(str_replace('\\', '/', $path), $prefix, strlen($prefix)) === 0;
    }

    return str_starts_with($path, rtrim($directory, '/') . '/');
}

function resolveOnmyojiPath(string $root, string $relative): ?string
{
    clearstatcache(true);
    $directory = realpath($root);
    if ($directory === false || !is_dir($directory)) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }

    $prefix = str_ends_with($directory, DIRECTORY_SEPARATOR) ? $directory : $directory . DIRECTORY_SEPARATOR;
    $candidate = $prefix . $relative;
    $path = realpath($candidate);
    if ($path === false && !is_link($candidate) && !file_exists($candidate)) {
        return null;
    }
    if ($path === false || !onmyojiPathWithin($path, $directory)) {
        throw new RuntimeException('O caminho não pertence à instância.');
    }

    return $path;
}

function readOnmyojiFile(string $root, string $relative): ?string
{
    $path = resolveOnmyojiPath($root, $relative);
    if ($path === null) {
        return null;
    }
    $contents = is_file($path) ? @file_get_contents($path) : false;
    if ($contents === false || str_starts_with($contents, "\xEF\xBB\xBF") || preg_match('//u', $contents) !== 1
        || preg_match('/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)/', $contents)) {
        throw new RuntimeException('Não foi possível ler o arquivo local em UTF-8.');
    }

    return $contents;
}

/** Lê escalares e listas em uma linha no formato de configuração da instância. */
function parseOnmyojiValue(string $value): mixed
{
    $scalar = '(?:' . ONMYOJI_CONFIG_TOML_STRING . '|true|false|-?(?:0|[1-9][0-9]*))';
    $array = '\[[ \t]*(?:' . $scalar . '(?:[ \t]*,[ \t]*' . $scalar . ')*[ \t]*,?)?[ \t]*\]';
    $pattern = '~^(' . $scalar . '|' . $array . ')[ \t]*(?:#.*)?$~D';
    if (!preg_match($pattern, $value, $match)) {
        throw new RuntimeException('A configuração usa um formato não reconhecido.');
    }

    if ($match[1][0] === '[') {
        preg_match_all('~' . $scalar . '~', substr($match[1], 1, -1), $items);

        return array_map('parseOnmyojiScalar', $items[0]);
    }

    return parseOnmyojiScalar($match[1]);
}

function parseOnmyojiScalar(string $value): mixed
{
    if ($value[0] === "'") {
        return substr($value, 1, -1);
    }

    try {
        return json_decode($value, true, 8, JSON_THROW_ON_ERROR);
    } catch (JsonException) {
        throw new RuntimeException('A configuração contém um valor inválido.');
    }
}
