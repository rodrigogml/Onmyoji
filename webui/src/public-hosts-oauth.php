<?php

declare(strict_types=1);

$oauth = $publicHostsState['oauth'];
$hostResult ??= [];
$testedOrigin ??= null;
$renderContentPanel('hosts-oauth', 'key', 'OAuth e Callbacks', static function () use (
    $oauth, $hostResult, $testedOrigin, $hostsUrl, $fields, $escape, $icon, $sectionUrl
): void {
    $options = $oauth['options'];
    $verified = array_column($options, 'verified', 'origin');
    $preferred = $oauth['preferred'];
    $selected = is_string($testedOrigin) && isset($verified[$testedOrigin]) ? $testedOrigin : $oauth['selected'];
    $pending = $preferred !== null && !isset($verified[$preferred]);
    $empty = !$options && !$preferred;
    $running = $oauth['running'];
    $canStart = !$running && !empty($oauth['can_start']);
    $challenge = isset($hostResult['url'], $hostResult['nonce']) && $selected === $testedOrigin;
    $copy = static function (string $target, string $label) use ($escape, $icon): void { ?>
        <button type="button" class="primary-button secondary-button catalog-icon-button"
                data-oauth-copy="<?= $escape($target) ?>" title="<?= $escape($label) ?>"
                aria-label="<?= $escape($label) ?>"><?= $icon('copy') ?></button>
    <?php }; ?>
    <?php if ($canStart) : ?>
        <form id="hosts-oauth-enable-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form hidden>
            <?php $fields(); ?>
            <input type="hidden" name="confirm" value="1">
        </form>
    <?php endif; ?>
    <form id="hosts-oauth-form" action="<?= $escape($hostsUrl) ?>" method="post" data-portal-form
          data-running="<?= $running ? '1' : '0' ?>"
          data-preferred="<?= $escape($preferred ?? '') ?>" data-effective="<?= $escape($oauth['effective'] ?? '') ?>">
        <?php $fields(); ?>
        <div class="form-fields">
            <div class="form-field">
                <label for="hosts-oauth-origin">Host padrão para retornos OAuth</label>
                <select id="hosts-oauth-origin" name="origin" aria-describedby="hosts-oauth-hint"
                        <?= $preferred ? '' : 'required' ?><?= $empty ? ' disabled' : '' ?>>
                    <?php if (!$preferred) : ?>
                        <option value=""><?= $empty ? 'Nenhum host disponível' : 'Selecione um host da Web UI' ?></option>
                    <?php elseif ($pending) : ?>
                        <option value="<?= $escape($preferred) ?>" disabled<?= $selected === $preferred || !$selected ? ' selected' : '' ?>><?= $escape($preferred) ?> · Indisponível</option>
                    <?php endif; ?>
                    <?php foreach ($options as $option) : ?>
                        <option value="<?= $escape($option['origin']) ?>" data-verified="<?= $option['verified'] ? '1' : '0' ?>"
                                <?= $option['origin'] === $selected ? 'selected' : '' ?>><?= $escape($option['alias'] . ' · ' . $option['origin']) ?></option>
                    <?php endforeach; ?>
                    <?php if ($preferred) : ?>
                        <option value="">Remover preferência</option>
                    <?php endif; ?>
                </select>
                <small class="form-field-hint" id="hosts-oauth-hint"><?= $empty
                    ? 'Vincule um endereço HTTPS em Hosts da Web UI para configurar os retornos.'
                    : 'A escolha vale para todos os MCPs com OAuth remoto. Cada validação vale por 24 horas.' ?></small>
                <small class="oauth-warning" data-oauth-warning hidden>Conclua as autorizações em curso antes de trocar o host. Depois, atualize as URLs de retorno nos perfis e provedores OAuth.</small>
            </div>
            <dl class="detail-list detail-list-plain" aria-live="polite">
                <div class="detail-row">
                    <dt>Serviço Callbacks</dt>
                    <dd data-ok="<?= $running ? '1' : '0' ?>"><?= $running ? 'Ativo' : 'Indisponível' ?></dd>
                </div>
                <div class="detail-row">
                    <dt>Validação HTTPS</dt>
                    <dd id="hosts-oauth-verification"><?= !empty($verified[$selected ?? '']) ? 'Confirmada' : 'Pendente' ?></dd>
                </div>
                <div class="detail-row">
                    <dt>Host em uso</dt>
                    <dd><?= $escape($oauth['effective'] ?? 'Nenhum') ?></dd>
                </div>
            </dl>
            <?php if (!$running) : ?>
                <small class="form-field-hint oauth-warning" role="status"><?= $escape($oauth['service_message'] ?? 'Inicie o serviço Callbacks antes de validar o host.') ?></small>
                <?php if ($canStart) : ?>
                    <small class="form-field-hint" id="hosts-oauth-enable-hint">O serviço permanecerá habilitado nas próximas inicializações do daemon.</small>
                <?php endif; ?>
                <div class="form-footer oauth-service-action">
                    <?php if ($canStart) : ?>
                        <button type="submit" class="primary-button" form="hosts-oauth-enable-form" name="action"
                                value="hosts:oauth_enable" aria-describedby="hosts-oauth-enable-hint"
                                data-portal-pending="Iniciando Callbacks…">Habilitar e iniciar Callbacks</button>
                    <?php else : ?>
                        <a class="primary-button secondary-button" href="<?= $escape($sectionUrl('daemon')) ?>">Abrir configurações do Daemon</a>
                    <?php endif; ?>
                </div>
            <?php elseif ($oauth['selected'] !== $oauth['effective'] && !empty($verified[$oauth['selected'] ?? ''])) : ?>
                <small class="form-field-hint">Aguarde alguns segundos e atualize a página para confirmar o host em uso.</small>
            <?php endif; ?>
            <?php if ($oauth['issue']) : ?>
                <small class="form-field-hint"><?= $escape($oauth['issue']) ?></small>
            <?php endif; ?>
            <details id="hosts-oauth-urls" hidden>
                <summary>URLs de retorno dos MCPs</summary>
                <p class="form-field-hint" data-oauth-preview>Prévia do host selecionado. Confirme o host em uso antes de autorizar os perfis.</p>
                <?php foreach ($oauth['callbacks'] as $index => $callback) : ?>
                    <div class="oauth-address">
                        <span><strong><?= $escape($callback['label']) ?></strong>
                            <code id="hosts-oauth-url-<?= $index ?>" data-oauth-path="<?= $escape($callback['path']) ?>"></code></span>
                        <?php $copy('hosts-oauth-url-' . $index, 'Copiar URL de retorno de ' . $callback['label']); ?>
                    </div>
                <?php endforeach; ?>
            </details>
            <details id="hosts-oauth-external"<?= $challenge ? ' open' : '' ?> hidden>
                <summary>Validação externa</summary>
                <p class="form-field-hint">Abra o link em um navegador fora da rede do servidor e confirme aqui em até 2 minutos.</p>
                <?php if ($challenge) : ?>
                    <div data-oauth-challenge="<?= $escape($selected) ?>" class="oauth-address">
                        <input type="hidden" name="nonce" value="<?= $escape($hostResult['nonce']) ?>">
                        <code id="hosts-oauth-link"><?= $escape($hostResult['url']) ?></code>
                        <?php $copy('hosts-oauth-link', 'Copiar link de validação externa'); ?>
                    </div>
                <?php endif; ?>
                <div class="form-footer">
                    <button type="submit" class="primary-button secondary-button" name="action" value="hosts:oauth_external_start"
                            data-portal-pending="Gerando link…"<?= !$running ? ' disabled' : '' ?>>Gerar link</button>
                    <?php if ($challenge) : ?>
                        <button type="submit" class="primary-button" name="action" value="hosts:oauth_external_confirm"
                                data-portal-pending="Confirmando validação…">Confirmar</button>
                    <?php endif; ?>
                </div>
            </details>
        </div>
        <footer class="form-footer">
            <button type="submit" class="primary-button secondary-button" name="action" value="hosts:oauth_test"
                    data-portal-pending="Testando a rota HTTPS…"<?= !$running || !$options ? ' disabled' : '' ?>>Testar</button>
            <button type="submit" class="primary-button" name="action" value="hosts:oauth_save"
                    data-portal-pending="Salvando host OAuth…"<?= $empty ? ' disabled' : '' ?>>Salvar</button>
        </footer>
    </form>
<?php }); ?>
