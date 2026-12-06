<?php

declare(strict_types=1);

$signatureEditor = static function (array $account) use ($dialog, $fields, $escape, $icon, $mcpEmailUrl, $mcpEmailState): void {
    $name = $account['name'];
    $signature = $account['signature'];
    $limits = $mcpEmailState['signature_limits'];
    $cropId = 'mcp-email-signature-crop-' . $name;
    $text = $signature['text'];
    $images = $signature['images'] ?? [];
    if (isset($signature['image'])) {
        if (!isset($signature['image_offset']) && $text !== '') {
            $text .= "\n";
        }
        $images = [[...$signature['image'], 'offset' => $signature['image_offset'] ?? count(preg_split('//u', $text, -1, PREG_SPLIT_NO_EMPTY))]];
    }
    $renderImage = static function (?array $image) use ($escape, $icon, $mcpEmailUrl, $name): void { ?><span
        class="mcp-email-signature-image" contenteditable="false" data-signature-image<?= $image === null ? '' : ' data-signature-asset="' . $escape($image['sha256']) . '"' ?>>
        <?php if ($image !== null) : ?>
            <img src="<?= $escape($mcpEmailUrl . '&signature_image=' . rawurlencode($name) . '&v=' . $image['sha256']) ?>"
                 alt="Imagem da assinatura" width="<?= $escape($image['width']) ?>" height="<?= $escape($image['height']) ?>"
                 loading="lazy" draggable="false">
        <?php endif; ?>
        <button type="button" class="primary-button secondary-button" data-signature-remove title="Remover imagem"
                aria-label="Remover imagem"><?= $icon('close') ?></button>
    </span><?php };
    $dialog('mcp-email-signature-' . $name, 'Assinatura · ' . $name, 'Salvar assinatura', static function () use (
        $fields, $escape, $icon, $name, $cropId, $text, $images, $renderImage
    ): void { ?>
        <?php $fields('signature_save', $name); ?>
        <div class="mcp-email-signature mcp-email-fields" data-signature-editor data-signature-crop-id="<?= $escape($cropId) ?>">
            <div class="mcp-email-signature-composer">
                <div class="mcp-email-signature-toolbar">
                    <span id="<?= $escape('signature-content-' . $name) ?>">Conteúdo da assinatura</span>
                    <button type="button" class="primary-button secondary-button catalog-icon-button" data-signature-choose
                            aria-label="Inserir imagem" title="Inserir imagem"><?= $icon('image') ?></button>
                    <input type="file" accept="image/png,image/jpeg,image/webp" data-signature-file hidden>
                </div>
                <div class="mcp-email-signature-writing" contenteditable="true" role="textbox" aria-multiline="true"
                     aria-labelledby="<?= $escape('signature-content-' . $name) ?>" data-signature-writing><?php
                    $characters = preg_split('//u', $text, -1, PREG_SPLIT_NO_EMPTY);
                    $start = 0;
                    foreach ($images as $image) {
                        echo $escape(implode('', array_slice($characters, $start, $image['offset'] - $start)));
                        $renderImage($image);
                        $start = $image['offset'];
                    }
                    echo $escape(implode('', array_slice($characters, $start)));
                ?></div>
            </div>
            <template data-signature-image-template><?php $renderImage(null); ?></template>
            <div class="mcp-email-signature-feedback">
                <p class="mcp-email-note" data-signature-status role="status" hidden></p>
            </div>
            <input type="hidden" name="signature_text">
            <input type="hidden" name="signature_items">
        </div>
    <?php }); ?>
    <dialog id="<?= $escape($cropId) ?>" data-portal-dialog data-signature-crop class="mcp-email-signature"
            aria-labelledby="<?= $escape($cropId . '-title') ?>"
            data-max-width="<?= $escape($limits['max_width']) ?>" data-max-height="<?= $escape($limits['max_height']) ?>"
            data-max-kib="<?= $escape($limits['max_kib']) ?>">
        <header class="panel-header">
            <h2 id="<?= $escape($cropId . '-title') ?>">Recortar imagem</h2>
        </header>
        <div class="portal-dialog-body mcp-email-signature-crop-body mcp-email-fields">
            <p class="mcp-email-note" data-signature-crop-status role="status"></p>
            <div class="mcp-email-fields" data-signature-crop-controls hidden>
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
                <div class="mcp-email-signature-size">
                    <p class="mcp-email-note" data-signature-original></p>
                    <p class="mcp-email-note" data-signature-output-size></p>
                    <p class="mcp-email-note">Máximo de <?= $escape($limits['max_width'] . ' × ' . $limits['max_height'] . ' px e ' . $limits['max_kib'] . ' KiB') ?></p>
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
                </div>
            </div>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-signature-clear autofocus>Cancelar</button>
            <button type="button" class="primary-button" data-signature-prepare disabled>Inserir imagem</button>
        </footer>
    </dialog>
<?php };
