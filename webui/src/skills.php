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
            static fn (array $skill): array => array_intersect_key($skill, array_flip(['id', 'source', 'enabled']))
                + onmyojiSkillSourceState($root, $skill['id'], $skill['source']),
            array_values(parseOnmyojiSkillCatalog($contents)),
        );
        $result['revision'] = hash('sha256', $contents);
    } catch (RuntimeException) {
        $result['error'] = 'Não foi possível ler o catálogo local de skills.';
    }

    return $result;
}

function onmyojiSkillPathMatches(string $path, string $expected): bool
{
    return PHP_OS_FAMILY === 'Windows' ? strcasecmp($path, $expected) === 0 : $path === $expected;
}

function onmyojiSkillLocalPath(string $root, string $relative): ?string
{
    try {
        $base = realpath($root);
        if ($base === false) {
            return null;
        }
        $expected = rtrim($base, DIRECTORY_SEPARATOR) . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $relative);
        $resolved = resolveOnmyojiPath($base, $relative);

        return $resolved !== null && !is_link($expected) && onmyojiSkillPathMatches($resolved, $expected) ? $resolved : null;
    } catch (RuntimeException) {
        return null;
    }
}

function onmyojiSkillSourceState(string $root, string $id, string $source): array
{
    $sourceAvailable = false;
    $definitionAvailable = false;
    $setupAvailable = false;
    if (preg_match('/\A[A-Za-z0-9][A-Za-z0-9_-]*\z/', $id) && preg_match('/\A[A-Za-z0-9][A-Za-z0-9_-]*\z/', $source)) {
        $relative = 'shikigami-skills/' . $source;
        $base = onmyojiSkillLocalPath($root, 'shikigami-skills');
        $directory = onmyojiSkillLocalPath($root, $relative);
        $sourceAvailable = $base !== null && $directory !== null && is_dir($directory);
        if ($sourceAvailable) {
            $definitionAvailable = is_file(onmyojiSkillLocalPath($root, $relative . '/SKILL.md') ?? '');
            $setupAvailable = is_file(onmyojiSkillLocalPath($root, $relative . '/setupSkill.py') ?? '');
        }
    }

    return compact('sourceAvailable', 'definitionAvailable', 'setupAvailable');
}

/** Indexa os registros do TOML emitido pelo setup. */
function parseOnmyojiSkillCatalog(string $contents): array
{
    $tablePattern = '~^[ \t]*\[skills[ \t]*\.[ \t]*(' . ONMYOJI_CONFIG_TOML_STRING
        . '|[A-Za-z0-9_-]+)[ \t]*\][ \t]*(?:#.*)?$~D';
    $catalog = [];
    $current = null;
    $fields = [];
    $schema = null;
    foreach (preg_split('/\r?\n/', $contents, -1, PREG_SPLIT_NO_EMPTY) as $line) {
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

        if (!preg_match('/^[ \t]*([A-Za-z0-9_-]+)[ \t]*=[ \t]*(.+)$/D', $line, $field)) {
            throw new RuntimeException('O catálogo usa um formato não reconhecido.');
        }
        [, $key, $rawValue] = $field;
        if (isset($fields[$key])) {
            throw new RuntimeException('O catálogo contém uma chave repetida.');
        }
        $fields[$key] = true;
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
