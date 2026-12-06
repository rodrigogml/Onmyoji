<?php

declare(strict_types=1);

$signatureEditor = static function (array $account) use ($dialog, $fields, $escape, $icon, $mcpEmailUrl): void {
    $name = $account['name'];
    $signature = $account['signature'];
    $existing = $signature['image'] ?? null;
    $text = $signature['text'];
    $before = $text;
    $after = '';
    if ($existing !== null) {
        if (isset($signature['image_offset'])) {
            $characters = preg_split('//u', $text, -1, PREG_SPLIT_NO_EMPTY);
            $before = implode('', array_slice($characters, 0, $signature['image_offset']));
            $after = implode('', array_slice($characters, $signature['image_offset']));
        } elseif ($text !== '') {
            $before .= "\n";
        }
    }
    $renderImage = static function (?array $image) use ($escape, $icon, $mcpEmailUrl, $name): void { ?><span
        class="mcp-email-signature-image" contenteditable="false" data-signature-image>
        <?php if ($image !== null) : ?>
            <img src="<?= $escape($mcpEmailUrl . '&signature_image=' . rawurlencode($name) . '&v=' . $image['sha256']) ?>"
                 alt="Imagem da assinatura" loading="lazy" draggable="false">
        <?php endif; ?>
        <button type="button" class="primary-button secondary-button" data-signature-remove title="Remover imagem"
                aria-label="Remover imagem"><?= $icon('close') ?></button>
    </span><?php };
    $dialog('mcp-email-signature-' . $name, 'Assinatura · ' . $name, 'Salvar assinatura', static function () use (
        $fields, $escape, $icon, $name, $signature, $existing, $before, $after, $renderImage
    ): void { ?>
        <?php $fields('signature_save', $name); ?>
        <div class="mcp-email-signature mcp-email-fields" data-signature-editor>
            <div class="mcp-email-signature-composer">
                <div class="mcp-email-signature-toolbar">
                    <span id="<?= $escape('signature-content-' . $name) ?>">Conteúdo da assinatura</span>
                    <button type="button" class="primary-button secondary-button" data-signature-choose>
                        <?= $icon('signature') ?><span data-signature-choose-label><?= $existing === null ? 'Inserir imagem' : 'Substituir imagem' ?></span>
                    </button>
                    <input type="file" accept="image/png,image/jpeg,image/webp" data-signature-file hidden>
                </div>
                <div class="mcp-email-signature-writing" contenteditable="true" role="textbox" aria-multiline="true"
                     aria-labelledby="<?= $escape('signature-content-' . $name) ?>" data-signature-writing><?php
                    echo $escape($before);
                    if ($existing !== null) {
                        $renderImage($existing);
                    }
                    echo $escape($after);
                ?></div>
            </div>
            <template data-signature-image-template><?php $renderImage(null); ?></template>
            <div class="mcp-email-signature-feedback">
                <p class="mcp-email-note" data-signature-saved<?= $existing === null ? ' hidden' : '' ?>><?= $existing === null ? '' : $escape($existing['width'] . ' × ' . $existing['height'] . ' px · ' . $existing['bytes'] . ' bytes') ?></p>
                <p class="mcp-email-note" data-signature-status role="status" hidden></p>
            </div>
            <section class="mcp-email-signature-crop mcp-email-fields" data-signature-crop hidden aria-label="Ajustar imagem">
                <p class="mcp-email-note">Use as alças para redimensionar. Arraste pelo centro para mover o recorte.</p>
                <div class="mcp-email-crop-stage">
                    <div class="mcp-email-crop-viewport" data-signature-viewport>
                        <canvas data-signature-source aria-hidden="true"></canvas>
                        <div class="mcp-email-crop-selection" data-signature-selection tabindex="0"
                             role="group" aria-label="Área selecionada. Mova com as setas.">
                            <?php foreach (['nw' => 'superior esquerda', 'ne' => 'superior direita',
                                'sw' => 'inferior esquerda', 'se' => 'inferior direita'] as $corner => $label) : ?>
                                <button type="button" class="mcp-email-crop-handle" data-signature-handle="<?= $corner ?>"
                                        aria-label="<?= $escape('Redimensionar pelo canto ' . $label) ?>"></button>
                            <?php endforeach; ?>
                        </div>
                    </div>
                </div>
                <details class="mcp-email-signature-details">
                    <summary>Coordenadas exatas do recorte</summary>
                    <div class="mcp-email-signature-limits">
                        <?php foreach (['x' => 'Esquerda (px)', 'y' => 'Topo (px)', 'width' => 'Largura (px)', 'height' => 'Altura (px)'] as $key => $label) : ?>
                            <label class="form-field">
                                <span><?= $escape($label) ?></span>
                                <input type="number" inputmode="numeric" data-signature-edge="<?= $key ?>">
                            </label>
                        <?php endforeach; ?>
                    </div>
                </details>
                <div class="mcp-email-signature-actions">
                    <button type="button" class="primary-button secondary-button" data-signature-full>Selecionar tudo</button>
                    <button type="button" class="primary-button" data-signature-prepare>Inserir imagem reduzida</button>
                </div>
            </section>
            <button type="button" class="mcp-email-signature-cancel primary-button secondary-button" data-signature-clear hidden>Cancelar seleção da imagem</button>
            <details class="mcp-email-signature-details">
                <summary>Limites da imagem</summary>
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
            </details>
            <input type="hidden" name="signature_text" value="<?= $escape($signature['text']) ?>">
            <input type="hidden" name="image_offset" value="<?= $escape($signature['image_offset'] ?? '') ?>">
            <input type="hidden" name="remove_signature_image" value="">
            <input type="hidden" name="signature_upload" value="">
        </div>
    <?php });
};
