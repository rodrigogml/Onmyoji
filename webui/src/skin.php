<?php

declare(strict_types=1);

require_once __DIR__ . '/instance.php';
require_once __DIR__ . '/auth.php';

const WEB_SKIN_IMAGE_LIMIT = 1048576;
const WEB_SKIN_FILE = 'appearance.toml';
const WEB_SKIN_PALETTE = [
    'background' => ['Fundo da página', '#0b101c', 'background'],
    'header' => ['Cabeçalho', '#0a0e17', 'header'],
    'sidebar' => ['Menu lateral', '#101622', 'sidebar'],
    'surface' => ['Painéis', '#121b2a', 'surface'],
    'surface_hover' => ['Painéis em destaque', '#1b2638', 'surface-hover'],
    'field' => ['Campos', '#0d1523', 'field'],
    'border' => ['Bordas', '#263246', 'border'],
    'border_strong' => ['Bordas de controles', '#39465d', 'border-strong'],
    'text' => ['Texto principal', '#f1f4fc', 'text'],
    'text_muted' => ['Texto secundário', '#a7b2c9', 'muted'],
    'primary' => ['Cor principal', '#f5cf74', 'primary'],
    'accent' => ['Destaque secundário', '#ff6976', 'accent'],
    'info' => ['Informação', '#a8caff', 'info'],
    'success' => ['Sucesso', '#80d6b5', 'success'],
    'warning' => ['Aviso', '#f5cf74', 'warning'],
    'error' => ['Erro', '#ff6976', 'error'],
];
const WEB_SKIN_SURFACES = ['background', 'header', 'sidebar', 'surface', 'surface_hover', 'field'];
const WEB_SKIN_PWA = [
    'theme_color' => 'Cor da barra do aplicativo',
    'background_color' => 'Cor da tela de abertura',
    'icon_background' => 'Fundo do ícone adaptável',
];
const WEB_SKIN_PATTERNS = [
    'default' => 'Padrão do Onmyōji', 'none' => 'Fundo liso', 'grid' => 'Grade', 'diagonal' => 'Linhas diagonais', 'image' => 'Imagem',
];
const WEB_SKIN_IMAGES = [
    'logo' => ['brand', 'logo', 'Logotipo do portal', 768],
    'background' => ['background', 'image', 'Imagem de fundo', 1600],
    'icon' => ['pwa', 'icon', 'Ícone do aplicativo', 768],
    'splash' => ['pwa', 'splash', 'Arte da tela de abertura no iOS', 1600],
    'menuLogo' => ['brand', 'menu_logo', 'Logotipo do botão do menu', 768],
    'loginLogo' => ['brand', 'login_logo', 'Logotipo da tela de login', 768],
];

function skinEmptyConfig(): array
{
    return ['brand' => [], 'palette' => [], 'background' => [], 'pwa' => []];
}

/** Restringe o TOML a tabelas simples, chaves da versão 1 e valores escalares. */
function skinParse(string $contents): array
{
    $config = skinEmptyConfig();
    $allowed = [
        'brand' => ['display_name', 'logo', 'menu_logo', 'login_logo'], 'palette' => array_keys(WEB_SKIN_PALETTE),
        'background' => ['pattern', 'image'], 'pwa' => [...array_keys(WEB_SKIN_PWA), 'icon', 'splash'],
    ];
    $section = '';
    $seen = [];
    $schema = null;
    foreach (explode("\n", $contents) as $line) {
        $line = trim($line, " \t\r");
        if ($line === '' || $line[0] === '#') {
            continue;
        }
        if (preg_match('/\A\[([a-z_]+)\][ \t]*(?:#.*)?\z/', $line, $table)) {
            $section = $table[1];
            if (!isset($allowed[$section]) || isset($seen[$section])) {
                throw new RuntimeException('A configuração de Skin contém uma seção inválida ou duplicada.');
            }
            $seen[$section] = true;
            continue;
        }
        if (!preg_match('/\A([a-z_]+)[ \t]*=[ \t]*(.+)\z/', $line, $field)) {
            throw new RuntimeException('A configuração de Skin contém uma linha inválida.');
        }
        $key = $field[1];
        $value = parseOnmyojiValue($field[2]);
        if ($section === '' && $key === 'schema_version' && $schema === null && is_int($value)) {
            $schema = $value;
        } elseif (!in_array($key, $allowed[$section] ?? [], true) || isset($config[$section][$key]) || !is_string($value)) {
            throw new RuntimeException('A configuração de Skin contém uma chave ou valor inválido.');
        } else {
            $config[$section][$key] = $value;
        }
    }
    if ($schema !== 1) {
        throw new RuntimeException('A versão da configuração de Skin não é reconhecida.');
    }
    return $config;
}

function skinSerialize(array $config): string
{
    $contents = "schema_version = 1\n";
    foreach ($config as $section => $values) {
        if ($values !== []) {
            $contents .= "\n[$section]\n";
            foreach ($values as $key => $value) {
                $contents .= $key . ' = ' . json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR) . "\n";
            }
        }
    }
    return $contents;
}

function skinLuminance(string $color): float
{
    $channels = array_map(static function (string $channel): float {
        $value = hexdec($channel) / 255;
        return $value <= 0.04045 ? $value / 12.92 : (($value + 0.055) / 1.055) ** 2.4;
    }, str_split(substr($color, 1), 2));
    return $channels[0] * 0.2126 + $channels[1] * 0.7152 + $channels[2] * 0.0722;
}

function skinContrast(string $one, string $two): float
{
    $a = skinLuminance($one) + 0.05;
    $b = skinLuminance($two) + 0.05;
    return max($a, $b) / min($a, $b);
}

function skinPalette(array $config): array
{
    $defaults = array_map(static fn (array $field): string => $field[1], WEB_SKIN_PALETTE);
    $overrides = array_filter($config['palette'], static fn (string $value): bool => preg_match('/\A#[a-f0-9]{6}\z/i', $value) === 1);
    $palette = array_replace($defaults, $overrides);
    $light = skinLuminance($palette['background']) > 0.179;
    $lightStates = ['warning' => '#86550c', 'error' => '#ad203e', 'success' => '#12634f', 'info' => '#16488f'];
    foreach ($lightStates as $key => $lightColor) {
        if (isset($overrides[$key])) {
            continue;
        }
        $color = $light ? $lightColor : $defaults[$key];
        foreach (WEB_SKIN_SURFACES as $surface) {
            if (skinContrast($color, $palette[$surface]) < 4.5) {
                $color = $palette['text'];
                break;
            }
        }
        $palette[$key] = $color;
    }
    return $palette;
}

function skinValidate(array $config): array
{
    $errors = [];
    $name = $config['brand']['display_name'] ?? null;
    if ($name !== null && !preg_match('/\A[^\p{C}]{1,64}\z/u', $name)) {
        $errors['display_name'] = 'Use até 64 caracteres no nome de exibição.';
    }
    foreach (['palette' => WEB_SKIN_PALETTE, 'pwa' => WEB_SKIN_PWA] as $section => $fields) {
        foreach ($fields as $key => $label) {
            if (isset($config[$section][$key]) && !preg_match('/\A#[a-f0-9]{6}\z/i', $config[$section][$key])) {
                $errors[$key] = 'Informe uma cor hexadecimal no formato #RRGGBB.';
            }
        }
    }
    if (isset($config['background']['pattern']) && !isset(WEB_SKIN_PATTERNS[$config['background']['pattern']])) {
        $errors['pattern'] = 'Selecione um padrão de fundo disponível.';
    }
    if ($errors !== []) {
        return $errors;
    }
    $palette = skinPalette($config);
    $roles = ['text' => 4.5, 'text_muted' => 4.5, 'primary' => 4.5, 'accent' => 3];
    foreach (['info', 'success', 'warning', 'error'] as $key) {
        if (isset($config['palette'][$key])) {
            $roles[$key] = 4.5;
        }
    }
    foreach ($roles as $ink => $minimum) {
        $incompatible = [];
        foreach (WEB_SKIN_SURFACES as $surface) {
            if (skinContrast($palette[$ink], $palette[$surface]) < $minimum) {
                $incompatible[] = WEB_SKIN_PALETTE[$surface][0];
            }
        }
        if ($incompatible !== []) {
            $errors[$ink] = 'Aumente o contraste com ' . implode(', ', $incompatible) . ' para pelo menos ' . str_replace('.', ',', (string) $minimum) . ':1.';
        }
    }
    if (isset($config['palette']['border_strong'])
        && (skinContrast($palette['border_strong'], $palette['field']) < 3 || skinContrast($palette['border_strong'], $palette['surface']) < 3)) {
        $errors['border_strong'] = 'Aumente o contraste com Campos e Painéis para pelo menos 3:1.';
    }
    return $errors;
}

function skinLocalImage(string $root, string $relative): ?string
{
    if (!preg_match('~\Alogos/[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\.png\z~', $relative)) {
        return null;
    }
    $directory = webAuthDirectory($root, ['configs', 'web-ui', 'logos'], false);
    $file = $directory === null ? null : $directory . DIRECTORY_SEPARATOR . basename($relative);
    if ($file === null || is_link($file) || !is_file($file) || filesize($file) > 12582912) {
        return null;
    }
    $info = @getimagesize($file);
    return $info !== false && $info[2] === IMAGETYPE_PNG && max($info[0], $info[1]) <= 2048 ? $file : null;
}

function skinAssetContaining(string $root, string $relative): ?string
{
    try {
        return skinLocalImage($root, $relative);
    } catch (RuntimeException) {
        return null;
    }
}

/** Resolve o tema independentemente da autenticação e do estado do daemon. */
function skinLoad(string $root): array
{
    $config = skinEmptyConfig();
    $notices = [];
    $contents = null;
    try {
        $directory = webAuthDirectory($root, ['configs', 'web-ui'], false);
        $file = $directory === null ? null : $directory . DIRECTORY_SEPARATOR . WEB_SKIN_FILE;
        if ($file !== null && (file_exists($file) || is_link($file))) {
            $contents = !is_link($file) && is_file($file) ? @file_get_contents($file, false, null, 0, 16385) : false;
            if ($contents === false || strlen($contents) > 16384 || preg_match('//u', $contents) !== 1) {
                throw new RuntimeException('A configuração de Skin está indisponível ou não está em UTF-8.');
            }
            $parsed = skinParse($contents);
            if (($errors = skinValidate($parsed)) !== []) {
                throw new RuntimeException('A configuração de Skin contém valores inválidos. ' . reset($errors));
            }
            $config = $parsed;
        }
    } catch (RuntimeException $error) {
        $notices[] = $error->getMessage();
    }

    $paths = [];
    $versions = [];
    foreach (WEB_SKIN_IMAGES as $key => [$section, $field, $label]) {
        $relative = $config[$section][$field] ?? null;
        $path = $relative === null ? null : skinAssetContaining($root, $relative);
        $paths[$key . 'Path'] = $path;
        $versions[$key] = $path === null ? '' : @hash_file('sha256', $path);
        if ($relative !== null && $path === null) {
            $notices[] = $label . ' indisponível. O portal usa o recurso padrão.';
        }
    }
    $pattern = $config['background']['pattern'] ?? 'default';
    if ($pattern === 'image' && $paths['backgroundPath'] === null) {
        $pattern = 'default';
    }

    $themeConfig = $config;
    $themeContents = $contents ?? '';
    $imageDigests = $versions;
    $menuLogoRevision = substr((string) $versions['menuLogo'], 0, 20);
    $loginLogoRevision = substr((string) $versions['loginLogo'], 0, 20);
    unset($versions['menuLogo'], $versions['loginLogo']);
    if (isset($themeConfig['brand']['menu_logo']) || isset($themeConfig['brand']['login_logo'])) {
        unset($themeConfig['brand']['menu_logo'], $themeConfig['brand']['login_logo']);
        // Os logotipos específicos têm revisão própria, independente do cache do tema e do PWA.
        $themeContents = preg_replace('/^[ \t]*(?:menu_logo|login_logo)[ \t]*=[^\n]*(?:\n|$)/m', '', $themeContents) ?? $themeContents;
        if ($themeConfig['brand'] === []) {
            $themeContents = preg_replace('/(?:\r?\n)?^[ \t]*\[brand\][^\n]*(?:\n|$)/m', '', $themeContents) ?? $themeContents;
            if ($themeConfig === skinEmptyConfig()) {
                $themeContents = '';
            }
        }
    }

    return $paths + [
        'config' => $config, 'palette' => skinPalette($config), 'displayName' => $config['brand']['display_name'] ?? null,
        'pwa' => array_intersect_key($config['pwa'], WEB_SKIN_PWA), 'pattern' => $pattern,
        'custom' => $themeConfig !== skinEmptyConfig(), 'notices' => $notices,
        'revision' => substr(hash('sha256', $themeContents . implode('', $versions)), 0, 20),
        'menuLogoRevision' => $menuLogoRevision,
        'loginLogoRevision' => $loginLogoRevision,
        'assetDigests' => $imageDigests,
        'fileRevision' => hash('sha256', $contents === null ? 'absent' : 'file:' . $contents),
    ];
}

function panelAssetUrl(string $file): string
{
    $digest = @hash_file('sha256', __DIR__ . '/../public/' . $file);
    return '/' . $file . ($digest === false ? '' : '?v=' . substr($digest, 0, 16));
}

function skinAssetUrl(array $skin, string $asset): string
{
    return $skin['publicAssets'][$asset] ?? '/?asset=' . $asset . '&v=' . $skin['revision'];
}

function skinMenuLogoUrl(array $skin): string
{
    return isset($skin['menuLogoPath'])
        ? ($skin['publicAssets']['menu-logo'] ?? '/?asset=menu-logo&v=' . $skin['menuLogoRevision'])
        : skinAssetUrl($skin, 'logo');
}

function skinLoginLogoUrl(array $skin): string
{
    return $skin['publicAssets']['login-logo'] ?? '/?asset=login-logo&v=' . $skin['loginLogoRevision'];
}

/** Publica apenas os recursos da Skin salva que o portal já entrega sem sessão. */
function skinPanelAssets(string $root, array $skin): array
{
    $proxyToken = getenv('ONMYOJI_WEBUI_PROXY_TOKEN', true);
    if (is_string($proxyToken) && $proxyToken !== '' && ($_SERVER['HTTP_X_ONMYOJI_STATIC_ASSETS'] ?? '') !== '1') {
        return $skin;
    }
    $defaultLogo = $root . '/etc/ID Visual/logo_small.png';
    $defaultDigest = is_file($defaultLogo) ? @hash_file('sha256', $defaultLogo) : false;
    $images = [
        'logo' => ['logo', $defaultLogo], 'menu-logo' => ['menuLogo', null],
        'login-logo' => ['loginLogo', $defaultLogo], 'skin-default-logo' => [null, $defaultLogo],
        'skin-background' => ['background', null], 'skin-splash' => ['splash', null],
    ];
    try {
        $directory = webAuthDirectory($root, ['state', 'web-ui', 'public-skin'], true);
        foreach ($images as $asset => [$key, $fallback]) {
            $source = $skin[$key . 'Path'] ?? $fallback;
            $digest = ($key === null ? null : ($skin['assetDigests'][$key] ?? null)) ?: ($fallback === null ? false : $defaultDigest);
            if ($source !== null && is_string($digest)) {
                $name = $digest . '.png';
                $target = $directory . DIRECTORY_SEPARATOR . $name;
                if (!is_file($target) || is_link($target)) {
                    $bytes = @file_get_contents($source, false, null, 0, 12582913);
                    if ($bytes === false || strlen($bytes) > 12582912 || hash('sha256', $bytes) !== $digest) {
                        continue;
                    }
                    webAuthPublishFile($root, $target, $bytes);
                }
                $skin['publicAssets'][$asset] = '/assets/brand/' . $name;
            }
        }
        if ($skin['custom']) {
            $css = skinCss($skin);
            $name = hash('sha256', $css) . '.css';
            $target = $directory . DIRECTORY_SEPARATOR . $name;
            if (!is_file($target) || is_link($target)) {
                webAuthPublishFile($root, $target, $css);
            }
            $skin['publicAssets']['skin-css'] = '/assets/brand/' . $name;
        }
    } catch (RuntimeException) {
        // A rota pública anterior continua disponível se o estado estiver sem permissão de escrita.
    }
    return $skin;
}

function skinCss(array $skin, string $selector = ':root', ?string $backgroundUrl = null): string
{
    $palette = $skin['palette'];
    $variables = [];
    $paletteChanged = $skin['config']['palette'] !== [];
    foreach (WEB_SKIN_PALETTE as $key => [, , $token]) {
        $variables[$token] = $palette[$key];
    }
    if ($paletteChanged) {
        $variables['skin-color-strength'] = '100%';
        $variables['skin-color-scheme'] = skinLuminance($palette['background']) > 0.179 ? 'light' : 'dark';
        $variables['primary-ink'] = skinContrast('#000000', $palette['primary']) >= skinContrast('#ffffff', $palette['primary'])
            ? '#000000' : '#ffffff';
        $variables['primary-hover-tint'] = $variables['primary-ink'] === '#ffffff' ? '#000000' : '#ffffff';
    } elseif ($selector !== ':root') {
        $variables['skin-color-strength'] = '0%';
        $variables['skin-color-scheme'] = 'dark';
        $variables['primary-ink'] = '#17130c';
        $variables['primary-hover-tint'] = '#ffffff';
    }
    $variables['skin-background-image'] = match ($skin['pattern']) {
        'grid' => 'linear-gradient(to right, color-mix(in srgb, var(--border) 45%, transparent) 1px, transparent 1px), '
            . 'linear-gradient(to bottom, color-mix(in srgb, var(--border) 45%, transparent) 1px, transparent 1px)',
        'diagonal' => 'repeating-linear-gradient(135deg, transparent 0 12px, color-mix(in srgb, var(--border) 40%, transparent) 12px 13px)',
        'image' => 'linear-gradient(color-mix(in srgb, var(--background) 88%, transparent), color-mix(in srgb, var(--background) 88%, transparent)), '
            . 'url("' . ($backgroundUrl ?? skinAssetUrl($skin, 'skin-background')) . '")',
        'none' => 'none',
        default => 'var(--workspace-background-image)',
    };
    $variables['skin-background-size'] = match ($skin['pattern']) {
        'grid' => '32px 32px', 'image' => 'cover', 'default' => '100% 27rem', default => 'auto',
    };
    $variables['skin-background-repeat'] = in_array($skin['pattern'], ['grid', 'diagonal'], true) ? 'repeat' : 'no-repeat';
    $variables['skin-preview-pwa-background'] = $skin['pwa']['background_color'] ?? $palette['background'];
    $variables['skin-preview-pwa-bar'] = $skin['pwa']['theme_color'] ?? $palette['background'];
    $variables['skin-preview-pwa-text'] = skinLuminance($variables['skin-preview-pwa-background']) > 0.179 ? '#000000' : '#ffffff';
    if ($skin['pattern'] === 'default' && $selector === ':root') {
        unset($variables['skin-background-image'], $variables['skin-background-size'], $variables['skin-background-repeat']);
    }
    $css = $selector . " {\n";
    foreach ($variables as $token => $value) {
        $css .= '    --' . $token . ': ' . $value . ";\n";
    }
    return $css . "}\n";
}

function skinPublicAsset(string $root, array $skin, mixed $asset, string $method): never
{
    $file = match ($asset) {
        'logo' => $skin['logoPath'] ?? $root . '/etc/ID Visual/logo_small.png',
        'menu-logo' => $skin['menuLogoPath'] ?? $skin['logoPath'] ?? $root . '/etc/ID Visual/logo_small.png',
        'login-logo' => $skin['loginLogoPath'] ?? $root . '/etc/ID Visual/logo_small.png',
        'skin-default-logo' => $root . '/etc/ID Visual/logo_small.png',
        'skin-background' => $skin['backgroundPath'],
        'skin-splash' => $skin['splashPath'],
        default => null,
    };
    if ($method === 'POST' || ($asset !== 'skin-css' && ($file === null || !is_file($file)))) {
        http_response_code(404);
        exit;
    }
    header('Cache-Control: private, no-cache');
    header('Content-Type: ' . ($asset === 'skin-css' ? 'text/css; charset=UTF-8' : 'image/png'));
    if ($method === 'GET') {
        if ($asset === 'skin-css') {
            echo skinCss($skin);
        } else {
            readfile($file);
        }
    }
    exit;
}
