<?php

declare(strict_types=1);

$excel = $section === 'mcp-excel';
$executable = static function (string $key, string $label) use ($profile, $documentState, $escape): void {
    $default = $documentState['template'][$key];
    $current = $profile[$key]; ?>
    <label class="form-field"><span><?= $escape($label) ?></span>
        <select name="<?= $escape($key) ?>">
            <option value="<?= $escape($default) ?>"><?= $escape($default) ?> (padrão)</option>
            <?php if ($current !== $default) : ?>
                <option value="<?= $escape($current) ?>" selected><?= $escape($current ?: 'Sem caminho definido') ?> (salvo)</option>
            <?php endif; ?>
        </select>
    </label>
<?php };
$toggle = static function (string $key, string $label) use ($profile, $escape): void { ?>
    <label class="switch-field"><span><?= $escape($label) ?></span>
        <input type="checkbox" name="<?= $escape($key) ?>" value="1"<?= !empty($profile[$key]) ? ' checked' : '' ?>>
    </label>
<?php };
?>
<label class="form-field"><span>Nome do perfil</span>
    <input name="name" type="text" value="<?= $escape($name ?? $documentState['suggested_name']) ?>" maxlength="100"
           spellcheck="false" autocapitalize="none" <?= $name === null ? 'pattern="[A-Za-z0-9_\-]+" required' : 'readonly' ?>>
</label>
<label class="form-field"><span>Quando usar este perfil</span>
    <input name="description" type="text" value="<?= $escape($profile['description']) ?>" maxlength="240" required>
</label>
<div class="mcp-profile-section">
    <strong>Pastas do workspace</strong>
    <p class="form-field-hint">Use caminhos absolutos em <?= $escape($documentState['workspace']) ?>, sem links simbólicos.
        Ao salvar, o MCP criará as pastas que faltarem.</p>
    <div class="mcp-profile-section-fields">
        <div class="mcp-profile-editor-grid">
            <?php $renderRoots('readable_roots', 'Pastas de leitura', $profile['readable_roots'], 'Uma pasta por linha.', $excel);
            $renderRoots('writable_roots', 'Pastas de gravação', $profile['writable_roots'], 'Uma pasta por linha.', $excel); ?>
        </div>
        <label class="form-field"><span>Pasta de trabalho temporário</span>
            <input name="work_directory" type="text" value="<?= $escape($profile['work_directory']) ?>" maxlength="2048" required spellcheck="false">
            <small class="form-field-hint">Use uma subpasta exclusiva. Não coloque pastas de leitura ou gravação dentro dela.</small>
        </label>
    </div>
</div>
<?php if ($section === 'mcp-pdf') :
    $linked = $profile['ocr_profile'];
    $missing = $linked !== '' && !in_array($linked, $documentState['ocr_profiles'], true); ?>
    <label class="form-field"><span>Perfil OCR</span>
        <select name="ocr_profile">
            <option value="">Nenhum</option>
            <?php if ($missing) : ?><option value="<?= $escape($linked) ?>" selected><?= $escape($linked) ?> (indisponível)</option><?php endif; ?>
            <?php foreach ($documentState['ocr_profiles'] as $option) : ?>
                <option value="<?= $escape($option) ?>"<?= $linked === $option ? ' selected' : '' ?>><?= $escape($option) ?></option>
            <?php endforeach; ?>
        </select>
        <small class="form-field-hint"><?= $missing
            ? 'Para voltar a usar OCR, escolha outro perfil ou ative um perfil com o mesmo nome na tela OCR.'
            : 'Para reconhecer texto em digitalizações, escolha um perfil ativo da tela OCR.' ?></small>
    </label>
    <details class="mcp-profile-section">
        <summary>Conversão e validação PDF/A</summary>
        <div class="mcp-profile-section-fields">
            <div class="mcp-profile-editor-grid">
                <?php $executable('ghostscript_path', 'Ghostscript'); $executable('verapdf_path', 'veraPDF'); ?>
            </div>
            <small class="form-field-hint">Selecione um executável disponível na instalação local.</small>
            <label class="form-field"><span>Arquivo de perfil ICC (opcional)</span>
                <input name="icc_profile_path" type="text" maxlength="2048" value="<?= $escape($profile['icc_profile_path']) ?>" spellcheck="false">
                <small class="form-field-hint">Use um arquivo existente no workspace ou em configs/mcp/pdf/resources.</small>
            </label>
        </div>
    </details>
<?php elseif ($section === 'mcp-ocr') : ?>
    <label class="form-field"><span>Motor de reconhecimento</span>
        <select name="engine">
            <option value="tesseract"<?= $profile['engine'] === 'tesseract' ? ' selected' : '' ?>>Tesseract</option>
            <option value="paddleocr"<?= $profile['engine'] === 'paddleocr' ? ' selected' : '' ?>>PaddleOCR</option>
        </select>
    </label>
    <div class="mcp-profile-editor-grid">
        <label class="form-field"><span>Idiomas</span>
            <input name="languages" type="text" value="<?= $escape(implode(';', $profile['languages'])) ?>" maxlength="2048" required spellcheck="false">
            <small class="form-field-hint">Separe os códigos com ponto e vírgula, como por;eng.</small>
        </label>
        <label class="form-field"><span>Resolução (DPI)</span>
            <input name="dpi" type="number" value="<?= $escape($profile['dpi']) ?>" min="72" max="600" step="1" required>
            <small class="form-field-hint">De 72 a 600 DPI</small>
        </label>
        <?php $toggle('rotate_pages', 'Girar páginas automaticamente'); $toggle('deskew', 'Corrigir inclinação'); ?>
    </div>
    <details class="mcp-profile-section">
        <summary>Executável, idiomas e modelos</summary>
        <div class="mcp-profile-section-fields">
            <?php $executable('tesseract_path', 'Tesseract'); ?>
            <small class="form-field-hint">Selecione um executável disponível na instalação local.</small>
            <label class="form-field"><span>Pasta de idiomas do Tesseract (opcional)</span>
                <input name="tessdata_dir" type="text" maxlength="2048" value="<?= $escape($profile['tessdata_dir']) ?>" spellcheck="false">
                <small class="form-field-hint">Informe o caminho absoluto ou deixe em branco para usar a pasta padrão.</small>
            </label>
            <label class="form-field"><span>Pasta dos modelos do PaddleOCR</span>
                <input name="advanced_model_directory" type="text" maxlength="2048" value="<?= $escape($profile['advanced_model_directory']) ?>" spellcheck="false">
                <small class="form-field-hint">Use a pasta state/mcp/ocr/models da instância ou uma subpasta dela.</small>
            </label>
        </div>
    </details>
<?php else : ?>
    <div class="mcp-profile-section" data-document-policies>
        <strong>Permissões do Excel</strong>
        <div class="mcp-profile-section-fields">
            <?php foreach (MCP_EXCEL_POLICIES as $key => $label) :
                if ($key === 'allow_macros') : ?>
                    <p class="mcp-document-warning">Macros, suplementos e conteúdo ativo sem inspeção podem executar código
                        com as permissões do usuário e acessar arquivos fora das pastas autorizadas.
                        Habilite essas opções apenas para arquivos de origem confiável.</p>
                <?php endif;
                $toggle($key, $label);
            endforeach; ?>
        </div>
    </div>
<?php endif; ?>
