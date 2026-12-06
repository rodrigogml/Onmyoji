<?php

declare(strict_types=1);

require_once __DIR__ . '/skin.php';

function skinUploadPng(array $upload, int $maxSide): ?string
{
    if (($upload['error'] ?? UPLOAD_ERR_NO_FILE) === UPLOAD_ERR_NO_FILE) {
        return null;
    }
    $temporary = $upload['tmp_name'] ?? '';
    if (($upload['error'] ?? null) !== UPLOAD_ERR_OK || !is_string($temporary) || !is_uploaded_file($temporary)
        || ($upload['size'] ?? WEB_SKIN_IMAGE_LIMIT + 1) > WEB_SKIN_IMAGE_LIMIT) {
        throw new RuntimeException('Envie uma imagem PNG, JPEG ou WebP de até 1 MiB.');
    }
    if (!extension_loaded('gd')) {
        throw new RuntimeException('Habilite a extensão GD no PHP do painel para enviar imagens.');
    }
    $info = @getimagesize($temporary);
    if ($info === false || !in_array($info[2], [IMAGETYPE_PNG, IMAGETYPE_JPEG, IMAGETYPE_WEBP], true)
        || min($info[0], $info[1]) < 1 || max($info[0], $info[1]) > 2048) {
        throw new RuntimeException('Use PNG, JPEG ou WebP com até 2.048 pixels por lado.');
    }
    $bytes = @file_get_contents($temporary, false, null, 0, WEB_SKIN_IMAGE_LIMIT + 1);
    $image = $bytes === false || strlen($bytes) > WEB_SKIN_IMAGE_LIMIT ? false : @imagecreatefromstring($bytes);
    if ($image === false) {
        throw new RuntimeException('O PHP não conseguiu decodificar esta imagem.');
    }
    $scale = min(1, $maxSide / max($info[0], $info[1]));
    $width = max(1, (int) round($info[0] * $scale));
    $height = max(1, (int) round($info[1] * $scale));
    $png = imagecreatetruecolor($width, $height);
    imagealphablending($png, false);
    imagesavealpha($png, true);
    imagecopyresampled($png, $image, 0, 0, 0, 0, $width, $height, $info[0], $info[1]);
    ob_start();
    try {
        $encoded = @imagepng($png, null, 6);
        $result = ob_get_contents();
        if (!$encoded || $result === false || $result === '') {
            throw new RuntimeException('Não foi possível preparar a imagem.');
        }
        return $result;
    } finally {
        ob_end_clean();
    }
}

function skinPreviewPath(string $root, string $id, string $asset, bool $create): ?string
{
    $directory = webAuthDirectory($root, ['tmp', 'web-ui', 'skin-preview'], $create);
    return $directory === null ? null : $directory . DIRECTORY_SEPARATOR . $id . '-' . $asset . '.png';
}

function skinDiscardPreview(string $root, string $id): void
{
    if (isset($_SESSION['skin_previews'][$id])) {
        unset($_SESSION['skin_previews'][$id]);
        foreach (array_keys(WEB_SKIN_IMAGES) as $asset) {
            $path = skinPreviewPath($root, $id, $asset, false);
            if ($path !== null && !is_link($path) && is_file($path)) {
                @unlink($path);
            }
        }
    }
}

function skinPreviewAsset(string $root, mixed $id, mixed $asset, string $method): never
{
    $file = null;
    if (is_string($id) && preg_match('/\A[a-f0-9]{32}\z/', $id) && is_string($asset) && isset(WEB_SKIN_IMAGES[$asset])
        && ($_SESSION['skin_previews'][$id] ?? 0) > time() && in_array($method, ['GET', 'HEAD'], true)) {
        $file = skinPreviewPath($root, $id, $asset, false);
    }
    session_write_close();
    if ($file === null || is_link($file) || !is_file($file)) {
        http_response_code(404);
    } else {
        header('Content-Type: image/png');
        if ($method === 'GET') {
            readfile($file);
        }
    }
    exit;
}

function skinPreviewUrl(string $id, string $asset): string
{
    return '/?skin-preview=' . $id . '&image=' . $asset;
}

function skinEditorPath(string $root, string $id, string $asset): ?string
{
    if ($id === '') {
        return null;
    }
    $file = skinPreviewPath($root, $id, $asset, false);
    return $file !== null && !is_link($file) && is_file($file) ? $file : null;
}

function skinFormConfig(array $post): array
{
    $config = skinEmptyConfig();
    $fields = [
        'brand' => ['display_name'], 'palette' => array_keys(WEB_SKIN_PALETTE),
        'background' => ['pattern'], 'pwa' => array_keys(WEB_SKIN_PWA),
    ];
    foreach ($fields as $section => $keys) {
        foreach ($keys as $key) {
            $value = $post[$section][$key] ?? '';
            if (!is_string($value)) {
                throw new RuntimeException('O formulário contém um campo inválido.');
            }
            if (($value = trim($value)) !== '' && !($section === 'background' && $value === 'default')) {
                $config[$section][$key] = in_array($section, ['palette', 'pwa'], true) ? strtolower($value) : $value;
            }
        }
    }
    return $config;
}

/** Publica as imagens identificadas pelo conteúdo antes de trocar o TOML sob o lock da Skin. */
function skinPublish(string $root, string $revision, array $config, array $uploads): void
{
    $directory = webAuthDirectory($root, ['tmp', 'web-ui'], true);
    $lockPath = $directory . DIRECTORY_SEPARATOR . 'skin.lock';
    $lock = !is_link($lockPath) ? @fopen($lockPath, 'c+b') : false;
    if ($lock === false) {
        throw new RuntimeException('A configuração de Skin está indisponível para gravação.');
    }
    try {
        if (!flock($lock, LOCK_EX)) {
            throw new RuntimeException('A configuração de Skin está indisponível para gravação.');
        }
        if (!hash_equals(skinLoad($root)['fileRevision'], $revision)) {
            throw new RuntimeException('A Skin foi alterada em outro acesso. Reabra a página antes de salvar.');
        }
        $directory = webAuthDirectory($root, ['configs', 'web-ui'], true);
        $assets = $uploads === [] ? null : webAuthDirectory($root, ['configs', 'web-ui', 'logos'], true);
        foreach ($uploads as $asset => $source) {
            $bytes = @file_get_contents($source);
            if ($bytes === false) {
                throw new RuntimeException('Uma imagem da prévia expirou. Selecione-a novamente.');
            }
            [$section, $field] = WEB_SKIN_IMAGES[$asset];
            $name = 'skin-' . hash('sha256', $bytes) . '.png';
            $destination = $assets . DIRECTORY_SEPARATOR . $name;
            if (is_link($destination) || !is_file($destination) || hash_file('sha256', $destination) !== hash('sha256', $bytes)) {
                skinWrite($root, $destination, $bytes);
            }
            $config[$section][$field] = 'logos/' . $name;
        }
        skinWrite($root, $directory . DIRECTORY_SEPARATOR . WEB_SKIN_FILE, skinSerialize($config));
    } finally {
        fclose($lock);
    }
}

function skinWrite(string $root, string $path, string $contents): void
{
    try {
        webAuthPublishFile($root, $path, $contents);
    } catch (RuntimeException $error) {
        throw new RuntimeException('Não foi possível gravar a Skin. Verifique as permissões da instância.', 0, $error);
    }
}

function skinEdit(string $root, array $skin, string $action, string $revision, array $post, array $files): array
{
    $id = $post['preview_id'] ?? '';
    $state = ['config' => $skin['config'], 'errors' => [], 'preview' => null, 'images' => [], 'id' => '', 'reset' => false];
    try {
        if (!in_array($action, ['skin:preview', 'skin:save', 'skin:restore', 'skin:discard'], true) || !is_string($id)) {
            throw new RuntimeException('Operação de Skin inválida.');
        }
        foreach ($_SESSION['skin_previews'] ?? [] as $key => $expires) {
            if ($expires <= time()) {
                skinDiscardPreview($root, $key);
            }
        }
        if ($id !== '' && (!preg_match('/\A[a-f0-9]{32}\z/', $id) || !isset($_SESSION['skin_previews'][$id]))) {
            throw new RuntimeException('A prévia expirou. Selecione as imagens novamente.');
        }
        if ($action === 'skin:discard') {
            skinDiscardPreview($root, $id);
            skinRedirect();
        }
        if (!hash_equals($skin['fileRevision'], $revision)) {
            throw new RuntimeException('A Skin foi alterada em outro acesso. Reabra a página antes de salvar.');
        }
        $restore = $action === 'skin:restore';
        if ($restore) {
            skinDiscardPreview($root, $id);
            $id = '';
        }
        $state['config'] = $restore ? skinEmptyConfig() : skinFormConfig($post);
        $state['reset'] = $restore || ($post['reset_all'] ?? null) === '1';
        $state['id'] = $id;
        $uploads = [];
        $candidate = $skin;
        foreach (WEB_SKIN_IMAGES as $asset => [$section, $field, , $maxSide]) {
            try {
                $remove = ($post['remove'][$asset] ?? null) === '1';
                $path = skinEditorPath($root, $id, $asset);
                if ($remove && $path !== null) {
                    @unlink($path);
                    $path = null;
                }
                $bytes = $restore || $remove ? null : skinUploadPng($files[$asset] ?? [], $maxSide);
                if ($bytes !== null) {
                    if ($id === '') {
                        if (count($_SESSION['skin_previews'] ?? []) >= 8) {
                            skinDiscardPreview($root, array_key_first($_SESSION['skin_previews']));
                        }
                        $state['id'] = $id = bin2hex(random_bytes(16));
                        $_SESSION['skin_previews'][$id] = time() + 1800;
                    }
                    $path = skinPreviewPath($root, $id, $asset, true);
                    skinWrite($root, $path, $bytes);
                }
                if ($path !== null) {
                    $uploads[$asset] = $path;
                    $state['images'][$asset] = ['url' => skinPreviewUrl($id, $asset), 'removed' => false];
                } elseif (!$state['reset'] && !$remove && isset($skin['config'][$section][$field])) {
                    $state['config'][$section][$field] = $skin['config'][$section][$field];
                } else {
                    $candidate[$asset . 'Path'] = null;
                    $state['images'][$asset] = ['url' => null, 'removed' => $remove];
                }
            } catch (RuntimeException $error) {
                $state['errors'][$asset . '_image'] = $error->getMessage();
            }
        }
        $state['errors'] += skinValidate($state['config']);
        $candidate['config'] = $state['config'];
        $candidate['palette'] = skinPalette($state['config']);
        $candidate['displayName'] = $state['config']['brand']['display_name'] ?? null;
        $candidate['pwa'] = array_intersect_key($state['config']['pwa'], WEB_SKIN_PWA);
        $candidate['pattern'] = $state['config']['background']['pattern'] ?? 'default';
        if ($candidate['pattern'] === 'image' && $candidate['backgroundPath'] === null && !isset($uploads['background'])) {
            $state['errors']['background_image'] ??= 'Selecione uma imagem ou escolha outro padrão de fundo.';
        }
        if ($state['errors'] === []) {
            if ($action === 'skin:save') {
                skinPublish($root, $revision, $state['config'], $uploads);
                skinDiscardPreview($root, $id);
                $_SESSION['message'] = ['kind' => 'success', 'text' => 'Skin salva.'];
                skinRedirect();
            }
            $state['preview'] = $candidate;
        }
    } catch (RuntimeException $error) {
        $state['errors']['form'] = $error->getMessage();
    }
    if ($state['errors'] !== []) {
        http_response_code(422);
    }
    return $state;
}

function skinRedirect(): never
{
    header('Location: /?section=skin&menu=settings', true, 303);
    exit;
}
