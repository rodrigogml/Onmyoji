<?php

declare(strict_types=1);

$profileDetails = static function (array $profile) use ($section, $documentState): array {
    $details = [$profile['description']];
    if ($section === 'mcp-pdf') {
        $ocr = $profile['ocr_profile'] ?? '';
        $details[] = $ocr === '' ? 'Sem OCR vinculado' : 'OCR · ' . $ocr
            . (in_array($ocr, $documentState['ocr_profiles'], true) ? '' : ' (indisponível)');
    } elseif ($section === 'mcp-ocr') {
        $details[] = ($profile['engine'] === 'tesseract' ? 'Tesseract' : 'PaddleOCR') . ' · '
            . implode(', ', $profile['languages']) . ' · ' . $profile['dpi'] . ' DPI';
        $references = $documentState['ocr_references'][$profile['name']] ?? [];
        if ($references !== []) {
            $details[] = 'Perfis PDF vinculados · ' . implode(', ', $references)
                . ($profile['enabled'] ? ' (ficarão sem OCR ao inativar)' : ' (OCR indisponível)');
        }
    } else {
        $details[] = ($profile['allow_write'] ? 'Leitura e gravação' : 'Somente leitura')
            . ($profile['trusted_content'] ? ' · Conteúdo confiável' : '');
    }
    return $details;
};

$editor = static function (?array $profile = null) use ($dialog, $fields, $renderRoots, $escape, $section, $documentState): void {
    $name = $profile['name'] ?? null;
    $profile ??= $documentState['template'];
    $dialog($section . ($name === null ? '-add' : '-editor-' . $name),
        $name === null ? 'Adicionar perfil' : 'Editar perfil · ' . $name,
        $name === null ? 'Salvar como inativo' : 'Salvar alterações', 'Salvando perfil…',
        static function () use ($fields, $renderRoots, $escape, $section, $documentState, $name, $profile): void {
            $fields($name === null ? 'create' : 'edit');
            require __DIR__ . '/mcp-documents-editor.php';
        }, mode: 'document');
};

$renderContentPanel($section . '-profiles', $catalogIcon, 'Perfis ' . $catalogLabel, static function () use (
    $section, $catalogLabel, $documentState, $profiles, $profileDetails, $renderCatalogTable, $editor, $dialog, $fields,
    $iconButton, $activationSwitch, $icon, $escape
): void {
    $canCreate = !empty($documentState['workspace']);
    if (!$canCreate) : ?>
        <div class="form-fields">
            <p role="alert"><?= $escape($documentState['workspace_error']) ?> Confira a pasta de trabalho em Configurações → Codex CLI.</p>
        </div>
    <?php elseif ($profiles === []) : ?>
        <div class="form-fields"><p>Adicione um perfil para definir quais pastas o MCP <?= $escape($catalogLabel) ?> pode usar.</p></div>
    <?php else :
        $rows = array_map(static fn (array $profile): array => [
            'id' => $section . '-profile-' . $profile['name'], 'label' => $profile['name'],
            'details' => $profileDetails($profile), 'enabled' => $profile['enabled'],
        ], $profiles);
        $renderCatalogTable($section . '-profiles-title', 'Perfil', $rows, static function (array $row) use (
            $section, $iconButton, $activationSwitch, $icon, $escape
        ): void {
            $name = $row['label'];
            $iconButton('edit', 'Editar · ' . $name, $section . '-edit-' . $name, $section . '-editor-' . $name); ?>
            <button id="<?= $escape($section . '-diagnose-' . $name) ?>" type="button"
                    class="primary-button secondary-button catalog-icon-button" data-document-diagnose="<?= $escape($name) ?>"
                    aria-label="<?= $escape('Diagnóstico · ' . $name) ?>" title="<?= $escape('Diagnóstico · ' . $name) ?>"><?= $icon('test') ?></button>
            <?php $activationSwitch($name, $row['enabled']);
            $iconButton('delete', 'Remover · ' . $name, $section . '-remove-' . $name, $section . '-delete-' . $name);
        }, mobileCards: true);
    endif; ?>
    <footer class="form-footer catalog-footer">
        <button type="button" id="<?= $escape($section . '-add-button') ?>" class="primary-button" aria-haspopup="dialog"
                data-portal-show-dialog="<?= $escape($section . '-add') ?>"<?= $canCreate ? '' : ' disabled' ?>>Adicionar perfil</button>
    </footer>
    <?php if ($canCreate) { $editor(); }
    foreach ($profiles as $profile) {
        $editor($profile);
        $name = $profile['name'];
        $references = $documentState['ocr_references'][$name] ?? [];
        $dialog($section . '-delete-' . $name, 'Remover perfil · ' . $name, 'Confirmar remoção', 'Removendo perfil…',
            static function () use ($fields, $name, $escape, $references, $section): void {
                $fields('remove', $name);
                if ($section === 'mcp-ocr' && $references !== []) : ?>
                    <p>Os perfis PDF <?= $escape(implode(', ', $references)) ?> manterão a referência a este nome e ficarão sem OCR.</p>
                <?php endif; ?>
                <label class="form-field"><span>Digite REMOVER para confirmar</span>
                    <input type="text" name="confirm" pattern="REMOVER" autocomplete="off" spellcheck="false" required>
                    <small class="form-field-hint">As pastas e os documentos serão preservados.</small>
                </label>
            <?php }, mode: 'remove');
    }
}, classes: 'catalog-panel mcp-profile-catalog');
