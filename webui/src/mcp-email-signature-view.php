<?php

declare(strict_types=1);

$signatureEditor = static function (array $account) use ($dialog, $fields, $escape, $mcpEmailUrl): void {
    $name = $account['name'];
    $signature = $account['signature'];
    $existing = $signature['image'] ?? null;
    $dialog('mcp-email-signature-' . $name, 'Assinatura · ' . $name, 'Salvar assinatura', static function () use (
        $fields, $escape, $mcpEmailUrl, $name, $signature, $existing
    ): void { ?>
        <?php $fields('signature_save', $name); ?>
        <div class="mcp-email-signature mcp-email-fields" data-signature-editor>
            <label class="form-field">
                <span>Texto da assinatura</span>
                <textarea name="signature_text" rows="3" maxlength="4000"><?= $escape($signature['text']) ?></textarea>
            </label>
            <div class="mcp-email-signature-limits">
                <?php foreach (['max_width' => ['Largura (px)', 32, 1200], 'max_height' => ['Altura (px)', 32, 600],
                    'max_kib' => ['Tamanho (KiB)', 16, 256]] as $key => [$label, $min, $max]) : ?>
                    <label class="form-field">
                        <span><?= $escape($label) ?></span>
                        <input type="number" name="<?= $key ?>" value="<?= $escape($signature[$key]) ?>"
                               min="<?= $min ?>" max="<?= $max ?>" required data-signature-limit>
                    </label>
                <?php endforeach; ?>
            </div>
            <?php if ($existing !== null) : ?>
                <div class="mcp-email-signature-saved">
                    <img src="<?= $escape($mcpEmailUrl . '&signature_image=' . rawurlencode($name) . '&v=' . $existing['sha256']) ?>"
                         alt="Imagem atual da assinatura" loading="lazy">
                    <p><?= $escape($existing['width'] . ' × ' . $existing['height'] . ' px · ' . $existing['bytes'] . ' bytes') ?></p>
                    <label><input type="checkbox" name="remove_signature_image" value="1"> Remover imagem atual</label>
                </div>
            <?php endif; ?>
            <label class="form-field">
                <span><?= $existing === null ? 'Adicionar imagem' : 'Substituir imagem' ?></span>
                <input type="file" accept="image/png,image/jpeg,image/webp" data-signature-file>
            </label>
            <p class="mcp-email-note" data-signature-status role="status" hidden></p>
            <div class="mcp-email-fields" data-signature-crop hidden>
                <canvas class="mcp-email-signature-canvas" data-signature-source aria-label="Prévia e área selecionada para recorte"></canvas>
                <p class="mcp-email-note">Arraste para recortar ou ajuste as coordenadas em pixels.</p>
                <div class="mcp-email-signature-limits">
                    <?php foreach (['x' => 'Esquerda', 'y' => 'Topo', 'width' => 'Largura', 'height' => 'Altura'] as $key => $label) : ?>
                        <label class="form-field">
                            <span><?= $escape($label) ?></span>
                            <input type="number" inputmode="numeric" data-signature-edge="<?= $key ?>">
                        </label>
                    <?php endforeach; ?>
                </div>
                <div class="mcp-email-signature-actions">
                    <button type="button" class="primary-button secondary-button" data-signature-clear>Cancelar imagem</button>
                    <button type="button" class="primary-button secondary-button" data-signature-full>Selecionar tudo</button>
                    <button type="button" class="primary-button" data-signature-prepare>Confirmar redução</button>
                </div>
                <canvas class="mcp-email-signature-canvas" data-signature-preview aria-label="Prévia antes de salvar" hidden></canvas>
            </div>
            <input type="hidden" name="signature_upload" value="">
        </div>
    <?php });
};
