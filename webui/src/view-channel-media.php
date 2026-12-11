<?php

declare(strict_types=1);

if ($channelMediaError !== null) {
    renderPortalMessage('error', $channelMediaError);
    return;
}
$channelMediaTitles = [
    'web_files' => 'Anexos das conversas Web',
    'web_audio' => 'Áudio das conversas Web',
    'telegram_options' => 'Preferências do Telegram',
    'telegram_files' => 'Anexos do Telegram',
    'telegram_audio' => 'Áudio do Telegram',
];
?>
<?php if ($section === 'telegram') :
    $telegram = $channelMedia['telegram'];
    ?>
    <section class="panel" aria-labelledby="telegram-connection">
        <header class="panel-header">
            <?= $icon('telegram') ?>
            <h2 id="telegram-connection">Bot e acesso</h2>
        </header>
        <div class="form-fields">
            <p>Recebimento de mensagens <?= $telegram['receiver_enabled'] ? 'habilitado' : 'desabilitado' ?>.</p>
            <p>Perfil KeePass <strong><?= $escape($telegram['vault_profile'] ?: 'Não configurado') ?></strong></p>
            <p>Entrada do token <strong><?= $escape($telegram['token_entry'] ?: 'Não configurada') ?></strong></p>
            <p>TOTP <strong><?= $telegram['totp_enabled'] ? 'Habilitado' : 'Desabilitado' ?></strong></p>
            <p>Use <strong>Daemon → Telegram</strong> no setup da instância para alterar as credenciais do bot, as permissões e o TOTP.</p>
        </div>
        <footer class="form-footer">
            <form method="post" action="<?= $escape($sectionUrl($section)) ?>" data-portal-form data-portal-pending="Salvando configuração…">
                <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                <input type="hidden" name="action" value="telegram:receiver">
                <input type="hidden" name="revision" value="<?= $telegram['receiver_enabled'] ? 'enabled' : 'disabled' ?>">
                <button type="submit" class="primary-button secondary-button"><?= $telegram['receiver_enabled'] ? 'Desabilitar recebimento' : 'Habilitar recebimento' ?></button>
            </form>
            <?php if ($telegram['receiver_enabled']) : ?>
                <form method="post" action="<?= $escape($sectionUrl($section)) ?>" data-portal-form data-portal-pending="Gerando PIN…">
                    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                    <input type="hidden" name="action" value="telegram:pair">
                    <input type="hidden" name="revision" value="pair">
                    <button type="submit" class="primary-button secondary-button">Gerar PIN de pareamento</button>
                </form>
            <?php endif; ?>
            <a class="primary-button secondary-button" href="<?= $escape($sectionUrl('daemon')) ?>" data-portal-nav>Ver serviço do daemon</a>
        </footer>
    </section>
<?php endif; ?>
<?php foreach ($channelMedia['forms'] as $form) :
    $id = $form['id'];
    ?>
    <form class="panel settings-form" method="post" action="<?= $escape($sectionUrl($section)) ?>"
          aria-labelledby="<?= $escape($id) ?>-title" data-portal-form data-portal-pending="Salvando configuração…">
        <header class="panel-header">
            <?= $icon(match ($id) {
                'web_files', 'telegram_files' => 'paperclip',
                'web_audio', 'telegram_audio' => 'microphone',
                default => 'sliders',
            }) ?>
            <h2 id="<?= $escape($id) ?>-title"><?= $escape($channelMediaTitles[$id]) ?></h2>
        </header>
        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
        <input type="hidden" name="revision" value="<?= $escape($form['revision']) ?>">
        <input type="hidden" name="action" value="channel-media:<?= $escape($id) ?>">
        <div class="form-fields">
            <?php if ($id === 'telegram_files') : ?>
                <p>Com os valores salvos, o bot pode receber até <?= $escape((string) $telegram['receive_mib']) ?> MiB por arquivo
                    e enviar até <?= $escape((string) $telegram['send_mib']) ?> MiB por arquivo
                    ou <?= $escape((string) $telegram['photo_mib']) ?> MiB por foto.</p>
            <?php elseif ($id === 'web_files') : ?>
                <p>Estes limites valem para as conversas Web. O acesso a arquivos locais pelo Codex CLI segue as permissões do terminal.</p>
            <?php elseif (str_ends_with($id, '_audio')) : ?>
                <p>O tamanho permitido também depende do limite de anexos do canal. O perfil EccoVox aplica seu próprio limite ao transcrever ou sintetizar.</p>
                <?php if ($channelMedia['eccovox_mib'] !== null) : ?>
                    <p>Limite do perfil EccoVox selecionado <strong><?= $escape((string) $channelMedia['eccovox_mib']) ?> MiB</strong>.</p>
                <?php endif; ?>
            <?php endif; ?>
            <?php foreach ($form['fields'] as $field) :
                $kind = $field['kind'];
                $name = 'fields[' . $field['name'] . ']';
                ?>
                <?php if ($kind === 'switch') : ?>
                    <label class="switch-field">
                        <span><?= $escape($field['label']) ?></span>
                        <input type="checkbox" role="switch" name="<?= $escape($name) ?>" value="1"<?= $field['value'] ? ' checked' : '' ?>>
                    </label>
                <?php else : ?>
                    <label class="form-field">
                        <span><?= $escape($field['label']) ?></span>
                        <?php if ($kind === 'narration') : ?>
                            <select name="<?= $escape($name) ?>">
                                <?php foreach ($field['options'] as $option) : ?>
                                    <option value="<?= $escape($option['value']) ?>"<?= $option['value'] === $field['value'] ? ' selected' : '' ?>><?= $escape($option['label']) ?></option>
                                <?php endforeach; ?>
                            </select>
                        <?php elseif (in_array($kind, ['profile', 'format'], true)) : ?>
                            <select name="<?= $escape($name) ?>">
                                <?php foreach ($field['options'] as $option) : ?>
                                    <option value="<?= $escape($option) ?>"<?= $option === $field['value'] ? ' selected' : '' ?>><?= $escape($option === '' ? 'Selecione um perfil' : $option) ?></option>
                                <?php endforeach; ?>
                            </select>
                        <?php elseif ($field['bounds'] !== []) : ?>
                            <input type="number" name="<?= $escape($name) ?>" value="<?= $escape((string) $field['value']) ?>"
                                   min="<?= $escape((string) $field['bounds'][0]) ?>" max="<?= $escape((string) $field['bounds'][1]) ?>"
                                   step="<?= $kind === 'number' ? '1' : 'any' ?>" required>
                        <?php else : ?>
                            <input type="text" name="<?= $escape($name) ?>" value="<?= $escape($field['value']) ?>" maxlength="500">
                        <?php endif; ?>
                    </label>
                <?php endif; ?>
            <?php endforeach; ?>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit">Salvar</button>
        </footer>
    </form>
<?php endforeach; ?>
