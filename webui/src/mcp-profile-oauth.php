<?php

declare(strict_types=1);

$callback = $mcpProfileState['oauth_callback'] ?? null;
$google = $section === 'mcp-google';
$renderContentPanel($section . '-authorization', 'key', 'Autorização OAuth', static function () use (
    $callback, $google, $section, $catalogLabel, $mcpProfileState, $sectionUrl, $escape, $icon
): void { ?>
    <div class="form-fields mcp-oauth-info">
        <?php if ($callback !== null) : ?>
            <div class="oauth-address">
                <span><strong>URL de retorno</strong>
                    <code id="<?= $escape($section) ?>-callback"><?= $escape($callback) ?></code>
                </span>
                <button type="button" class="primary-button secondary-button catalog-icon-button"
                        data-oauth-copy="<?= $escape($section) ?>-callback" title="Copiar URL de retorno"
                        aria-label="Copiar URL de retorno"><?= $icon('copy') ?></button>
            </div>
        <?php else : ?>
            <p class="mcp-oauth-warning">Retorno HTTPS indisponível. Inicie o serviço Callbacks e valide o host da Web UI.</p>
        <?php endif; ?>
        <a href="<?= $escape($sectionUrl('hosts') . '#hosts-oauth') ?>">Configurar em Hosts da aplicação</a>
        <p><?= $google
            ? 'Cadastre a URL de retorno em um cliente OAuth do tipo Aplicativo da Web no Google Cloud. Para o setup local, mantenha o cliente de computador em outra entrada KeePass.'
            : 'Cadastre a URL de retorno no aplicativo do Spotify. A autorização usa PKCE. A porta local do perfil se aplica apenas ao setup pelo terminal.' ?></p>
        <p>Salve o perfil, use o botão de chave para autorizar no <?= $escape($catalogLabel) ?> e teste a conexão antes de ativar.</p>
        <details class="mcp-profile-section">
            <summary>Permissões solicitadas (<?= count($mcpProfileState['scopes']) ?>)</summary>
            <ul>
                <?php foreach ($mcpProfileState['scopes'] as $scope) : ?>
                    <li><code><?= $escape($scope) ?></code></li>
                <?php endforeach; ?>
            </ul>
        </details>
    </div>
<?php }); ?>
<?php foreach ($profiles as $profile) :
    $name = $profile['name'];
    $id = $section . '-oauth-' . $name;
    $ready = $callback !== null && !$profile['vault_missing'];
    ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog data-portal-fit-viewport data-mcp-oauth
            aria-labelledby="<?= $escape($id) ?>-title">
        <header class="panel-header"><h2 id="<?= $escape($id) ?>-title">Autorizar <?= $escape($catalogLabel . ' · ' . $name) ?></h2></header>
        <div class="portal-dialog-body">
            <form method="post" action="<?= $escape($catalogUrl) ?>" class="form-fields mcp-oauth-info"
                  data-provider="<?= $escape($section) ?>" data-callback="<?= $escape($callback ?? '') ?>">
                <?php $fields('oauth_active', $name); ?>
                <?php if ($profile['vault_missing']) : ?>
                    <p class="mcp-oauth-warning">O perfil KeePass está indisponível. Confira a entrada antes de autorizar.</p>
                <?php elseif (!$callback) : ?>
                    <p>Confira o serviço Callbacks e valide o host de retorno em
                        <a href="<?= $escape($sectionUrl('hosts') . '#hosts-oauth') ?>" target="_blank"
                           rel="noopener noreferrer">Hosts da aplicação</a>. Depois, atualize esta página.</p>
                <?php else : ?>
                    <p>Confira a URL de retorno cadastrada no <?= $escape($catalogLabel) ?>.</p>
                    <code><?= $escape($callback) ?></code>
                    <p>O link inclui o Client ID. Ao concluir, você substitui o token de renovação
                        <?= $google
                            ? 'do identificador ' . $escape($profile['oauth_profile']) . ' nas notas da entrada KeePass.'
                            : 'no campo escolhido da entrada KeePass.' ?></p>
                <?php endif; ?>
                <p role="status" aria-live="polite" data-oauth-status></p>
                <a class="primary-button" data-oauth-consent target="_blank" rel="noopener noreferrer"
                   referrerpolicy="no-referrer" hidden>Continuar no <?= $escape($catalogLabel) ?> ↗</a>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Fechar</button>
            <button type="button" class="primary-button secondary-button" data-oauth-action="active" hidden>Consultar estado</button>
            <button type="button" class="primary-button danger-button" data-oauth-action="cancel" hidden>Cancelar autorização</button>
            <?php if ($ready) : ?>
                <button type="button" class="primary-button" data-oauth-action="start" disabled>Gerar link</button>
            <?php endif; ?>
        </footer>
    </dialog>
<?php endforeach; ?>
