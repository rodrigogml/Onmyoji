<?php

declare(strict_types=1);

require_once __DIR__ . '/instance.php';

const ONMYOJI_SKILL_CATALOG = 'configs/shikigami/skills.toml';

function readSkills(string $root): array
{
    $result = ['revision' => '', 'skills' => []];

    try {
        $contents = readOnmyojiFile($root, ONMYOJI_SKILL_CATALOG);
        if ($contents === null) {
            return $result;
        }

        $result['skills'] = array_map(
            static fn (array $skill): array => array_intersect_key($skill, array_flip(['id', 'source', 'enabled'])),
            array_values(parseOnmyojiSkillCatalog($contents)),
        );
        $result['revision'] = hash('sha256', $contents);
    } catch (RuntimeException) {
        $result['error'] = 'Não foi possível ler o catálogo local de skills.';
    }

    return $result;
}

function updateSkill(string $root, string $id, bool $enabled, string $revision): void
{
    if (!preg_match('/^[a-f0-9]{64}$/D', $revision)) {
        throw new RuntimeException('Atualize a página antes de alterar a skill.');
    }

    $rootPath = realpath($root);
    if ($rootPath === false || !is_dir($rootPath)) {
        throw new RuntimeException('A pasta da instância não está disponível.');
    }
    $prefix = str_ends_with($rootPath, DIRECTORY_SEPARATOR) ? $rootPath : $rootPath . DIRECTORY_SEPARATOR;
    $tempDirectory = $prefix . 'tmp';
    $tmp = resolveOnmyojiPath($rootPath, 'tmp');
    if ($tmp === null) {
        @mkdir($tempDirectory, 0700);
        $tmp = resolveOnmyojiPath($rootPath, 'tmp');
    }
    if ($tmp === null || !is_dir($tmp) || !onmyojiSkillPathMatches($tmp, $tempDirectory)) {
        throw new RuntimeException('A pasta temporária da instância está indisponível.');
    }

    $lockPath = $tmp . DIRECTORY_SEPARATOR . 'web-ui-skills.lock';
    $lock = !is_link($lockPath) ? @fopen($lockPath, 'c+b') : false;
    if ($lock === false) {
        throw new RuntimeException('Não foi possível bloquear o catálogo de skills.');
    }

    try {
        if (!flock($lock, LOCK_EX)) {
            throw new RuntimeException('Não foi possível bloquear o catálogo de skills.');
        }

        $path = resolveOnmyojiPath($root, ONMYOJI_SKILL_CATALOG);
        $contents = readOnmyojiFile($root, ONMYOJI_SKILL_CATALOG);
        if ($path === null || $contents === null || !hash_equals($revision, hash('sha256', $contents))) {
            throw new RuntimeException('O catálogo mudou. Atualize a página e tente novamente.');
        }
        $expected = $prefix . str_replace('/', DIRECTORY_SEPARATOR, ONMYOJI_SKILL_CATALOG);
        if (!onmyojiSkillPathMatches($path, $expected)) {
            throw new RuntimeException('O catálogo não está no caminho local esperado.');
        }

        $skill = parseOnmyojiSkillCatalog($contents)[$id] ?? null;
        if ($skill === null || !onmyojiSkillSourceAvailable($root, $skill['source'])) {
            throw new RuntimeException('A fonte da skill está indisponível nesta instância.');
        }
        if ($skill['enabled'] === $enabled) {
            return;
        }

        $updated = substr_replace($contents, $enabled ? 'true' : 'false', $skill['offset'], $skill['length']);
        publishOnmyojiSkillCatalog($root, $tmp, $path, $contents, $updated);
    } finally {
        fclose($lock);
    }
}

function onmyojiSkillPathMatches(string $path, string $expected): bool
{
    return PHP_OS_FAMILY === 'Windows' ? strcasecmp($path, $expected) === 0 : $path === $expected;
}

/** Indexa os registros do TOML emitido pelo setup e localiza o booleano em bytes. */
function parseOnmyojiSkillCatalog(string $contents): array
{
    $tablePattern = '~^[ \t]*\[skills[ \t]*\.[ \t]*(' . ONMYOJI_CONFIG_TOML_STRING
        . '|[A-Za-z0-9_-]+)[ \t]*\][ \t]*(?:#.*)?$~D';
    $catalog = [];
    $current = null;
    $fields = [];
    $schema = null;
    $offset = 0;

    foreach (preg_split('/(?<=\n)/', $contents, -1, PREG_SPLIT_NO_EMPTY) as $line) {
        $lineOffset = $offset;
        $offset += strlen($line);
        $line = rtrim($line, "\n");
        if (str_ends_with($line, "\r") && $contents[$offset - 1] === "\n") {
            $line = substr($line, 0, -1);
        }
        if (preg_match('/^[ \t]*(?:#.*)?$/D', $line)) {
            continue;
        }
        if (preg_match($tablePattern, $line, $table)) {
            $current = strpbrk($table[1][0], '\'"') !== false ? parseOnmyojiScalar($table[1]) : $table[1];
            if ($current === '' || isset($catalog[$current]) || preg_match('/[\x00-\x1f\x7f]/', $current)) {
                throw new RuntimeException('O catálogo contém identificadores inválidos ou repetidos.');
            }
            $catalog[$current] = ['id' => $current, 'source' => $current];
            $fields = [];
            continue;
        }

        if (!preg_match('/^[ \t]*([A-Za-z0-9_-]+)[ \t]*=[ \t]*(.+)$/D', $line, $field, PREG_OFFSET_CAPTURE)) {
            throw new RuntimeException('O catálogo usa um formato não reconhecido.');
        }
        [$key] = $field[1];
        if (isset($fields[$key])) {
            throw new RuntimeException('O catálogo contém uma chave repetida.');
        }
        $fields[$key] = true;
        [$rawValue, $valueOffset] = $field[2];
        $value = parseOnmyojiValue($rawValue);

        if ($current === null) {
            if ($key === 'skills') {
                throw new RuntimeException('O catálogo usa um formato não reconhecido.');
            }
            if ($key === 'schema_version') {
                $schema = $value;
            }
            continue;
        }

        if ($key === 'enabled' && is_bool($value)) {
            $catalog[$current]['enabled'] = $value;
            $catalog[$current]['offset'] = $lineOffset + $valueOffset;
            $catalog[$current]['length'] = $value ? 4 : 5;
        } elseif ($key === 'source') {
            if (!is_string($value)) {
                throw new RuntimeException('O catálogo contém uma fonte de skill inválida.');
            }
            $catalog[$current]['source'] = $value;
        } elseif ($key === 'mode') {
            $catalog[$current]['mode'] = $value;
        }
    }

    if ($schema !== 1) {
        throw new RuntimeException('A versão do catálogo de skills não é compatível.');
    }
    foreach ($catalog as $skill) {
        if (!isset($skill['enabled'], $skill['source']) || ($skill['mode'] ?? null) !== 'managed_copy') {
            throw new RuntimeException('O catálogo contém um registro de skill incompleto ou incompatível.');
        }
    }

    return $catalog;
}

function onmyojiSkillSourceAvailable(string $root, string $source): bool
{
    if ($source === '' || $source === '.' || $source === '..' || strpbrk($source, '/\\:') !== false
        || preg_match('/[\x00-\x1f\x7f]/', $source)) {
        return false;
    }
    if (PHP_OS_FAMILY === 'Windows' && (strpbrk($source, '<>"|?*') !== false || rtrim($source, '. ') !== $source)) {
        return false;
    }

    $directory = resolveOnmyojiPath($root, 'shikigami-skills');
    $path = resolveOnmyojiPath($root, 'shikigami-skills/' . $source);
    if ($directory === null || $path === null || !is_dir($path) || !onmyojiPathWithin($path, $directory)) {
        return false;
    }

    foreach (['SKILL.md', 'setupSkill.py'] as $marker) {
        $markerPath = resolveOnmyojiPath($root, 'shikigami-skills/' . $source . '/' . $marker);
        if ($markerPath !== null && is_file($markerPath) && onmyojiPathWithin($markerPath, $path)) {
            return true;
        }
    }

    return false;
}

function publishOnmyojiSkillCatalog(string $root, string $tmp, string $path, string $previous, string $contents): void
{
    $staged = $tmp . DIRECTORY_SEPARATOR . 'web-ui-skills-' . bin2hex(random_bytes(16)) . '.tmp';
    $temporary = @fopen($staged, 'x+b');
    if ($temporary === false) {
        throw new RuntimeException('Não foi possível preparar a gravação do catálogo.');
    }

    try {
        try {
            if (fwrite($temporary, $contents) !== strlen($contents) || !fflush($temporary) || !fsync($temporary)) {
                throw new RuntimeException('Não foi possível preparar a gravação do catálogo.');
            }
        } finally {
            fclose($temporary);
        }

        if (resolveOnmyojiPath($root, ONMYOJI_SKILL_CATALOG) !== $path
            || readOnmyojiFile($root, ONMYOJI_SKILL_CATALOG) !== $previous) {
            throw new RuntimeException('O catálogo mudou. Atualize a página e tente novamente.');
        }

        if (PHP_OS_FAMILY === 'Windows') {
            replaceOnmyojiWindowsFile($staged, $path);
        } else {
            $original = @stat($path);
            $candidate = @stat($staged);
            if ($original === false || $candidate === false || $original['dev'] !== $candidate['dev']
                || ($original['uid'] !== $candidate['uid'] && !@chown($staged, $original['uid']))
                || ($original['gid'] !== $candidate['gid'] && !@chgrp($staged, $original['gid']))
                || !@chmod($staged, $original['mode'] & 07777) || !@rename($staged, $path)) {
                throw new RuntimeException('Não foi possível publicar o catálogo mantendo as permissões.');
            }
        }
    } finally {
        if (is_file($staged)) {
            @unlink($staged);
        }
    }
}

/** O ReplaceFile do Windows mantém a ACL do destino ao substituir o arquivo. */
function replaceOnmyojiWindowsFile(string $source, string $destination): void
{
    $powershell = getenv('SystemRoot') . '\\System32\\WindowsPowerShell\\v1.0\\powershell.exe';
    $command = <<<'POWERSHELL'
$ErrorActionPreference = 'Stop'
$paths = [Console]::In.ReadToEnd() | ConvertFrom-Json
[System.IO.File]::Replace($paths.source, $paths.destination, [System.Management.Automation.Language.NullString]::Value)
POWERSHELL;
    $process = is_file($powershell) && function_exists('proc_open') ? @proc_open(
        [$powershell, '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', $command],
        [['pipe', 'r'], ['file', 'NUL', 'wb'], ['file', 'NUL', 'wb']],
        $pipes,
        null,
        null,
        ['bypass_shell' => true],
    ) : false;

    if (!is_resource($process)) {
        throw new RuntimeException('Não foi possível publicar o catálogo mantendo as permissões.');
    }

    $payload = json_encode(['source' => $source, 'destination' => $destination]);
    $written = $payload === false ? false : @fwrite($pipes[0], $payload);
    fclose($pipes[0]);
    $exitCode = proc_close($process);
    if ($written === false || $written !== strlen($payload) || $exitCode !== 0) {
        throw new RuntimeException('Não foi possível publicar o catálogo mantendo as permissões.');
    }
}
