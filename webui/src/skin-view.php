<?php

declare(strict_types=1);

require_once __DIR__ . '/skin-pwa.php';

$skinForm = $skinEditor['config'] ?? $skin['config'];
$skinErrors = $skinEditor['errors'] ?? [];
$skinImages = $skinEditor['images'] ?? [];
$hasSkinPreview = ($skinEditor['preview'] ?? null) !== null;
$skinPreview = $skinEditor['preview'] ?? $skin;
$inheritedSkin = $skinForm;
foreach (['info', 'success', 'warning', 'error'] as $stateColor) {
    unset($inheritedSkin['palette'][$stateColor]);
}
$inheritedColors = skinPalette($inheritedSkin);
$previewUploads = $hasSkinPreview ? $skinImages : [];
$previewLogo = $previewUploads['logo']['url'] ?? skinAssetUrl(
    $skin, $hasSkinPreview && $skinPreview['logoPath'] === null ? 'skin-default-logo' : 'logo',
);
$previewMenuLogo = $previewUploads['menuLogo']['url'] ?? (
    $skinPreview['menuLogoPath'] === null ? $previewLogo : skinMenuLogoUrl($skin)
);
$previewLoginLogo = $previewUploads['loginLogo']['url'] ?? (
    $hasSkinPreview && $skinPreview['loginLogoPath'] === null
        ? skinAssetUrl($skin, 'skin-default-logo') : skinLoginLogoUrl($skin)
);
$previewIcon = $previewUploads['splash']['url'] ?? $previewUploads['icon']['url'] ?? match (true) {
    $skinPreview['splashPath'] !== null => skinAssetUrl($skin, 'skin-splash'),
    !$hasSkinPreview, $skinPreview['iconPath'] !== null => skinPwaAssetUrl($skin, 'pwa-icon-192.png'),
    ($skinEditor['reset'] ?? false) => skinPwaAssetUrl([], 'pwa-icon-192.png'),
    default => $previewLogo,
};
$previewName = $skinPreview['displayName'] ?? $brandName;
$renderSkinError = static function (string $key) use ($skinErrors, $escape): void {
    if (isset($skinErrors[$key])) { ?>
        <p class="skin-error" id="skin-error-<?= $escape($key) ?>"><?= $escape($skinErrors[$key]) ?></p>
    <?php }
};
$describeSkinError = static fn (string $key): string => isset($skinErrors[$key])
    ? ' aria-invalid="true" aria-describedby="skin-error-' . $key . '"' : '';
$renderSkinColor = static function (string $section, string $key, string $label, string $fallback) use (
    $skinForm, $escape, $renderSkinError, $describeSkinError,
): void {
    $value = $skinForm[$section][$key] ?? '';
    $swatch = preg_match('/\A#[a-f0-9]{6}\z/i', $value) ? $value : $fallback;
    ?>
    <div class="skin-color-row" data-skin-color>
        <label for="skin-<?= $escape($key) ?>"><?= $escape($label) ?></label>
        <input type="color" value="<?= $escape($swatch) ?>" aria-label="<?= $escape('Selecionar cor • ' . $label) ?>" data-skin-swatch>
        <input type="text" id="skin-<?= $escape($key) ?>" name="<?= $escape($section . '[' . $key . ']') ?>"
               value="<?= $escape($value) ?>" placeholder="<?= $escape(strtoupper($fallback)) ?>" data-skin-hex
               maxlength="7" pattern="#[0-9a-fA-F]{6}" spellcheck="false" autocomplete="off"<?= $describeSkinError($key) ?>>
        <button class="primary-button secondary-button" type="button" data-skin-default
                aria-label="<?= $escape('Herdar cor • ' . $label) ?>">Herdar</button>
        <?php $renderSkinError($key); ?>
    </div>
    <?php
};
$renderSkinImage = static function (string $asset) use (
    $skin, $skinImages, $escape, $renderSkinError, $describeSkinError,
): void {
    [, , $label] = WEB_SKIN_IMAGES[$asset];
    $pending = isset($skinImages[$asset]['url']);
    $saved = $skin[$asset . 'Path'] !== null;
    ?>
    <div class="skin-file form-field">
        <label for="skin-file-<?= $escape($asset) ?>"><?= $escape($label) ?></label>
        <input type="file" id="skin-file-<?= $escape($asset) ?>" name="<?= $escape($asset) ?>"
               accept="image/png,image/jpeg,image/webp"<?= $describeSkinError($asset . '_image') ?>>
        <?php if ($pending || $saved) : ?>
            <?php if ($pending) : ?><span class="skin-help">Imagem pronta para salvar.</span><?php endif; ?>
            <label class="skin-remove"><input type="checkbox" name="remove[<?= $escape($asset) ?>]" value="1"
                                             <?= ($skinImages[$asset]['removed'] ?? false) ? 'checked' : '' ?>> Remover imagem personalizada</label>
        <?php endif; ?>
        <?php $renderSkinError($asset . '_image'); ?>
    </div>
    <?php
};

$renderContentPanel('skin-settings', 'palette', 'Identidade visual', static function () use (
    $skin, $skinForm, $skinEditor, $skinErrors, $skinPreview, $previewMenuLogo, $previewLoginLogo, $previewIcon,
    $previewName, $inheritedColors,
    $renderSkinError, $describeSkinError, $renderSkinColor, $renderSkinImage, $escape, $csrf, $icon,
): void { ?>
    <form class="skin-form" method="post" action="/?section=skin&amp;menu=settings" enctype="multipart/form-data">
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="<?= $escape($skin['fileRevision']) ?>">
        <input type="hidden" name="preview_id" value="<?= $escape($skinEditor['id'] ?? '') ?>">
        <?php if ($skinEditor['reset'] ?? false) : ?><input type="hidden" name="reset_all" value="1"><?php endif; ?>
        <div class="form-fields">
            <?php if ($skinErrors !== []) : ?>
                <p class="skin-error" role="alert">Revise os campos sinalizados para aplicar a Skin.</p>
                <?php $renderSkinError('form'); ?>
            <?php endif; ?>
            <?php foreach ($skin['notices'] as $notice) : ?>
                <p class="skin-help" role="status"><?= $escape($notice) ?></p>
            <?php endforeach; ?>
            <div class="skin-grid">
                <div class="skin-controls">
                    <fieldset>
                        <legend>Marca</legend>
                        <div class="form-field">
                            <label for="skin-display-name">Nome de exibição</label>
                            <input type="text" id="skin-display-name" name="brand[display_name]"
                                   maxlength="64" value="<?= $escape($skinForm['brand']['display_name'] ?? '') ?>"<?= $describeSkinError('display_name') ?>>
                            <?php $renderSkinError('display_name'); ?>
                        </div>
                        <?php $renderSkinImage('logo'); ?>
                        <?php $renderSkinImage('menuLogo'); ?>
                        <p class="skin-help">O botão do menu herda o logotipo do portal. Use um PNG transparente para mostrar a cor do cabeçalho.</p>
                        <?php $renderSkinImage('loginLogo'); ?>
                        <p class="skin-help">A tela de login usa o logotipo padrão do Onmyōji quando este campo está vazio.</p>
                        <p class="skin-help">Imagens PNG, JPEG ou WebP de até 1 MiB e 2.048 pixels por lado.</p>
                        <?php if (!extension_loaded('gd')) : ?>
                            <p class="skin-help">O envio de imagens exige a extensão GD do PHP.</p>
                        <?php endif; ?>
                    </fieldset>
                    <fieldset>
                        <legend>Fundos, bordas e cores</legend>
                        <p class="skin-help">Campos de cor vazios herdam a paleta do Onmyōji.</p>
                        <?php foreach (WEB_SKIN_PALETTE as $key => [$label, $fallback]) : ?>
                            <?php $renderSkinColor('palette', $key, $label, in_array($key, ['info', 'success', 'warning', 'error'], true) ? $inheritedColors[$key] : $fallback); ?>
                        <?php endforeach; ?>
                        <div class="form-field">
                            <label for="skin-pattern">Padrão de fundo</label>
                            <select id="skin-pattern" name="background[pattern]"<?= $describeSkinError('pattern') ?>>
                                <?php foreach (WEB_SKIN_PATTERNS as $key => $label) : ?>
                                    <option value="<?= $escape($key) ?>"<?= ($skinForm['background']['pattern'] ?? 'default') === $key ? ' selected' : '' ?>><?= $escape($label) ?></option>
                                <?php endforeach; ?>
                            </select>
                            <?php $renderSkinError('pattern'); ?>
                        </div>
                        <?php $renderSkinImage('background'); ?>
                    </fieldset>
                    <fieldset>
                        <legend>Aplicativo instalado</legend>
                        <p class="skin-help">As cores abaixo herdam o fundo da Skin. O ícone herda o logotipo.</p>
                        <?php foreach (WEB_SKIN_PWA as $key => $label) : ?>
                            <?php $renderSkinColor('pwa', $key, $label, $skinPreview['palette']['background']); ?>
                        <?php endforeach; ?>
                        <?php $renderSkinImage('icon'); ?>
                        <?php $renderSkinImage('splash'); ?>
                    </fieldset>
                </div>
                <aside class="skin-preview" aria-labelledby="skin-preview-title">
                    <h2 id="skin-preview-title"><?= ($skinEditor['preview'] ?? null) !== null ? 'Prévia da Skin' : 'Skin em uso' ?></h2>
                    <div class="skin-preview-chrome">
                        <img class="skin-preview-logo" src="<?= $escape($previewMenuLogo) ?>" alt="" width="32" height="32">
                        <strong><?= $escape($previewName) ?></strong>
                    </div>
                    <div class="skin-preview-selection"><span class="skin-preview-mark" aria-hidden="true"></span> Visão geral</div>
                    <section class="skin-preview-panel" aria-label="Amostra de painel">
                        <strong>Configurações</strong>
                        <p class="skin-help">Texto secundário</p>
                        <div class="skin-preview-field">Campo de texto</div>
                        <span class="primary-button">Ação principal</span>
                        <div class="skin-preview-status">
                            <span data-status="success"><?= $icon('check') ?> Sucesso</span>
                            <span data-status="info"><?= $icon('info') ?> Informação</span>
                            <span data-status="warning"><?= $icon('alert') ?> Aviso</span>
                            <span data-status="error"><?= $icon('error') ?> Erro</span>
                        </div>
                    </section>
                    <div class="skin-preview-login">
                        <img src="<?= $escape($previewLoginLogo) ?>" alt="Logotipo da tela de login">
                    </div>
                    <div class="skin-preview-pwa" aria-label="Amostra da abertura do aplicativo">
                        <div class="skin-preview-app-bar"></div>
                        <img class="skin-preview-app-icon" src="<?= $escape($previewIcon) ?>" alt="" width="56" height="56">
                        <span><?= $escape($previewName) ?></span>
                    </div>
                </aside>
            </div>
        </div>
        <footer class="form-footer skin-form-actions">
            <button class="primary-button secondary-button" name="action" value="skin:restore" formnovalidate>Restaurar padrão</button>
            <button class="primary-button secondary-button" name="action" value="skin:discard" formnovalidate>Cancelar</button>
            <button class="primary-button secondary-button" name="action" value="skin:preview">Pré-visualizar</button>
            <button class="primary-button" name="action" value="skin:save">Salvar</button>
        </footer>
    </form>
<?php });
