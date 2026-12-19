<?php

declare(strict_types=1);

if ($eccovoxGatewayError !== null) {
    renderPortalMessage('error', $eccovoxGatewayError, 'eccovox-gateway-configuration', fallback: $eccovoxTab === 'gateway');
    return;
}

require __DIR__ . '/channel-media-field.php';
$channel = $eccovoxChannel;
$block = $channel . '_audio';
$settings = array_column($eccovoxGateway['forms'], null, 'id')[$block];
$byName = array_column($settings['fields'], null, 'name');
$staging = $eccovoxGateway['staging'][$channel];
$channelUrl = $eccovoxUrl('gateway', $channel);
$byName['voice_profile']['options'] = array_map(static function (string $name) use ($eccovoxGateway): array {
    return ['value' => $name, 'label' => $name === '' ? 'Sem perfil'
        : $name . (in_array($name, $eccovoxGateway['profiles'], true) ? '' : ' (indisponível)')];
}, $byName['voice_profile']['options']);
?>
<nav class="eccovox-channels" aria-label="Canais de áudio">
    <?php foreach ($channels as $id => $label) : ?>
        <a class="primary-button secondary-button" href="<?= $escape($eccovoxUrl('gateway', $id)) ?>"
           <?= $id === $channel ? ' aria-current="page"' : '' ?>><?= $escape($label) ?></a>
    <?php endforeach; ?>
</nav>
<?php $renderContentPanel('eccovox-channel', $channel === 'telegram' ? 'telegram' : 'microphone',
    'Voz e transcrição · ' . $channels[$channel], static function () use (
        $channel, $block, $settings, $byName, $staging, $channelUrl, $eccovoxGateway, $escape, $formTokens,
        $renderChannelMediaField, $capabilityField, $capabilityCheck, $eccovoxUrl
    ): void { ?>
    <form method="post" action="<?= $escape($channelUrl) ?>" data-portal-form data-eccovox-editor="gateway"
          data-portal-pending="Salvando ajustes do canal…" aria-labelledby="eccovox-channel-title">
        <?php $formTokens('channel', $settings['revision']); ?>
        <input type="hidden" name="block" value="<?= $escape($block) ?>">
        <input type="hidden" name="catalog_revision" value="<?= $escape($eccovoxGateway['catalog_revision']) ?>">
        <div class="form-fields">
            <?php $renderChannelMediaField($byName['voice_profile']); ?>
            <?php if ($eccovoxGateway['profiles'] === []) : ?>
                <p class="form-field-hint">Ative um perfil na <a href="<?= $escape($eccovoxUrl('mcp')) ?>">aba MCP</a> para vinculá-lo a este canal.</p>
            <?php endif; ?>
            <?php if ($channel === 'web') : ?><p class="form-field-hint">O perfil da Web também é usado pelo ditado.</p><?php endif; ?>
            <?php if (isset($staging['error'])) : ?>
                <p role="status"><?= $escape($staging['error']) ?></p>
            <?php else : ?>
                <?php $needsGrant = in_array($byName['voice_profile']['value'], $staging['profiles'], true); ?>
                <input type="hidden" name="staging_path" value="<?= $escape($staging['path']) ?>">
                <label class="switch-field eccovox-staging-confirm" data-eccovox-staging="<?= $escape(json_encode($staging['profiles'], JSON_THROW_ON_ERROR)) ?>"
                       <?= $needsGrant ? '' : ' hidden' ?>>
                    <span>Autorizar <?= $channel === 'web' ? 'leitura' : 'leitura e escrita' ?> na pasta temporária do canal
                        <small class="form-field-hint"><?= $escape($staging['path']) ?></small>
                    </span>
                    <input type="checkbox" name="confirm_staging" value="1"<?= $needsGrant ? ' required' : ' disabled' ?>>
                </label>
            <?php endif; ?>
            <fieldset class="eccovox-fields"><legend>Transcrição</legend>
                <div class="eccovox-form-grid">
                    <?php foreach (['transcribe_voice', 'transcribe_audio'] as $key) { $renderChannelMediaField($byName[$key]); } ?>
                </div>
            </fieldset>
            <fieldset class="eccovox-fields"><legend>Respostas em áudio</legend>
                <?php $renderChannelMediaField($byName['voice_enabled']); ?>
                <div class="eccovox-form-grid">
                    <?php
                    $capabilityField('fields[voice_name]', 'Voz', 'voices', $byName['voice_name']['value'], 'Herdar do perfil');
                    $capabilityField('fields[voice_language]', 'Idioma', 'languages', $byName['voice_language']['value'], 'Herdar do perfil');
                    foreach (['voice_format', 'voice_speed', 'voice_max_text'] as $key) { $renderChannelMediaField($byName[$key]); }
                    if ($channel === 'telegram') { $renderChannelMediaField($byName['voice_auto_off_minutes']); }
                    ?>
                </div>
                <?php
                $capabilityCheck();
                if ($channel === 'telegram') { $renderChannelMediaField($byName['voice_fallback_to_text']); }
                ?>
            </fieldset>
            <?php if ($channel === 'web') : ?>
                <details class="eccovox-fields">
                    <summary>Preferências de narração</summary>
                    <div class="eccovox-form-grid">
                        <?php foreach ($byName as $key => $field) {
                            if (str_starts_with($key, 'narration_')) { $renderChannelMediaField($field); }
                        } ?>
                    </div>
                </details>
            <?php endif; ?>
        </div>
        <footer class="form-footer"><button type="submit" class="primary-button">Salvar ajustes</button></footer>
    </form>
<?php });
