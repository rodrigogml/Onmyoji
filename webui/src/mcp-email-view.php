<?php

declare(strict_types=1);

$mcpEmailUrl = $sectionUrl('mcp-email');
$accounts = $mcpEmailState['accounts'] ?? [];
$vaults = $mcpEmailState['vaults'] ?? [];
$fields = static function (string $action, string $name) use ($csrf, $mcpEmailState, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($mcpEmailState['revision'] ?? '') ?>">
    <input type="hidden" name="action" value="mcp-email:<?= $escape($action) ?>">
    <?php if ($name !== '') : ?>
        <input type="hidden" name="name" value="<?= $escape($name) ?>">
    <?php endif; ?>
<?php };

$input = static function (string $name, string $label, mixed $value, int $max, bool $required = false, string $placeholder = '') use ($escape): void { ?>
    <label class="form-field">
        <span><?= $escape($label) ?></span>
        <input type="text" name="<?= $escape($name) ?>" value="<?= $escape($value) ?>" maxlength="<?= $max ?>"
               placeholder="<?= $escape($placeholder) ?>"<?= $required ? ' required' : '' ?>>
    </label>
<?php };

$connection = static function (string $kind, array $endpoint, bool $isNew, array $account) use ($escape, $input, $vaults, $sectionUrl, $icon): void {
    $incoming = $kind === 'incoming';
    $choices = $incoming ? ['' => 'Sem recebimento', 'imap' => 'IMAP', 'pop3' => 'POP3'] : ['' => 'Sem envio', 'smtp' => 'SMTP'];
    $protocol = $endpoint['protocol'] ?? ($incoming && $isNew ? 'imap' : '');
    $security = $endpoint['security'] ?? 'tls';
    $auth = $endpoint['auth'] ?? [];
    $profile = $auth['credential_profile'] ?? '';
    ?>
    <section class="mcp-email-field-group" data-mcp-email-connection>
        <label class="form-field">
            <span><?= $incoming ? 'Recebimento' : 'Envio' ?></span>
            <select name="<?= $kind ?>[protocol]" data-mcp-email-protocol>
                <?php foreach ($choices as $value => $label) : ?>
                    <option value="<?= $escape($value) ?>"<?= $value === $protocol ? ' selected' : '' ?>><?= $escape($label) ?></option>
                <?php endforeach; ?>
            </select>
        </label>
        <fieldset class="mcp-email-fields" aria-label="<?= $incoming ? 'Configuração de recebimento' : 'Configuração de envio' ?>"
                  data-mcp-email-endpoint<?= $protocol === '' ? ' hidden disabled' : '' ?>>
            <div class="mcp-email-server">
                <?php $input($kind . '[host]', 'Servidor', $endpoint['host'] ?? '', 253, true); ?>
                <label class="form-field">
                    <span>Porta</span>
                    <input type="text" name="<?= $kind ?>[port]" inputmode="numeric" pattern="[0-9]{1,5}" maxlength="5"
                           value="<?= $escape($endpoint['port'] ?? '') ?>" data-mcp-email-port placeholder="Padrão">
                </label>
            </div>
            <label class="form-field">
                <span>Segurança</span>
                <select name="<?= $kind ?>[security]" data-mcp-email-security>
                    <option value="tls"<?= $security === 'tls' ? ' selected' : '' ?>>TLS direto</option>
                    <option value="starttls"<?= $security === 'starttls' ? ' selected' : '' ?>>STARTTLS obrigatório</option>
                </select>
            </label>
            <?php $input($kind . '[username]', 'Usuário do servidor', $endpoint['username'] ?? '', 254, placeholder: 'Usar o endereço da conta'); ?>
            <?php if (($auth['mode'] ?? '') === 'oauth2') : ?>
                <p class="mcp-email-note">OAuth configurado em <strong><?= $escape($profile) ?></strong>. Para alterar a autorização, use MCP › E-mail no configurador.</p>
                <?php if (array_key_exists('callback_url', $auth)) : ?>
                    <?php if ($auth['callback_url'] !== null) : ?>
                        <?php $callbackId = 'mcp-email-callback-' . $kind . '-' . $account['name']; ?>
                        <div class="form-field">
                            <label for="<?= $escape($callbackId) ?>">URL de retorno OAuth esperada</label>
                            <div class="mcp-email-callback">
                                <input type="text" id="<?= $escape($callbackId) ?>" value="<?= $escape($auth['callback_url']) ?>" readonly spellcheck="false">
                                <button type="button" class="primary-button secondary-button catalog-icon-button"
                                        data-oauth-copy="<?= $escape($callbackId) ?>" title="Copiar URL de retorno" aria-label="Copiar URL de retorno"><?= $icon('copy') ?></button>
                            </div>
                        </div>
                        <?php if (!$auth['redirect_matches']) : ?>
                            <p class="mcp-email-callback-warning" role="alert">A URL desta conexão difere da esperada. Confira o cadastro no configurador e no provedor antes de autorizar.</p>
                        <?php endif; ?>
                    <?php endif; ?>
                    <p class="mcp-email-note">
                        <?= $auth['callback_url'] === null ? 'Retorno OAuth indisponível. Verifique o serviço e o endereço em' : 'Host definido em' ?>
                        <a href="<?= $escape($sectionUrl('hosts') . '#hosts-oauth') ?>" target="_blank" rel="noopener noreferrer">Hosts da aplicação</a>.
                    </p>
                <?php endif; ?>
            <?php else : ?>
                <label class="form-field">
                    <span>Perfil KeePass</span>
                    <select name="<?= $kind ?>[credential_profile]" required>
                        <option value="">Selecione o perfil</option>
                        <?php foreach ($vaults as $vault) : ?>
                            <option value="<?= $escape($vault) ?>"<?= $vault === $profile ? ' selected' : '' ?>><?= $escape($vault) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <?php $input($kind . '[credential_entry_path]', 'Entrada KeePass da senha', $auth['credential_entry_path'] ?? '', 1000, true,
                    'Grupo/Entrada'); ?>
            <?php endif; ?>
            <?php if (!$incoming) : ?>
                <?php $copyHint = 'mcp-email-copy-hint-' . ($account['name'] ?? ''); ?>
                <?php foreach (['smtp_copy_cc' => 'Cópia automática (Cc)', 'smtp_copy_bcc' => 'Cópia oculta automática (Cco)'] as $key => $label) : ?>
                    <label class="form-field">
                        <span><?= $escape($label) ?></span>
                        <textarea name="<?= $key ?>" rows="2" maxlength="8192" inputmode="email"
                                  autocapitalize="none" spellcheck="false" aria-describedby="<?= $escape($copyHint) ?>"><?= $escape(implode("\n", $account[$key] ?? [])) ?></textarea>
                    </label>
                <?php endforeach; ?>
                <p class="mcp-email-note" id="<?= $escape($copyHint) ?>">Separe os endereços por vírgula ou por quebra de linha. O envio exige o aceite de todos os endereços de cópia.</p>
            <?php endif; ?>
        </fieldset>
    </section>
<?php };

$button = static function (string $iconName, string $label, string $name, array $options = []) use ($escape, $icon): void {
    $title = $label . ' · ' . $name;
    $dialog = $options['dialog'] ?? null;
    ?>
    <button class="primary-button catalog-icon-button <?= $iconName === 'delete' ? 'danger-button' : 'secondary-button' ?><?= empty($options['active_monitor']) ? '' : ' mcp-email-monitor-active' ?>"
            type="<?= $dialog === null ? 'submit' : 'button' ?>" aria-label="<?= $escape($title) ?>" title="<?= $escape($title) ?>"
            <?php if (isset($options['monitor'])) : ?>data-email-monitor-account="<?= $escape($options['monitor']) ?>"<?php endif; ?>
            <?php if ($dialog !== null) : ?>data-portal-show-dialog="<?= $escape($dialog) ?>" aria-haspopup="dialog"<?php else : ?>data-portal-busy-button<?php endif; ?>>
        <span><?= $icon($iconName) ?></span>
        <?php if ($dialog === null) : ?><span data-portal-busy-label aria-hidden="true"></span><?php endif; ?>
    </button>
<?php };

$dialog = static function (string $id, string $title, string $submit, callable $body, bool $danger = false,
    string $pending = 'Salvando conta…', bool $guardChanges = false) use ($escape, $mcpEmailUrl): void { ?>
    <dialog id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id . '-title') ?>">
        <header class="panel-header">
            <h2 id="<?= $escape($id . '-title') ?>"><?= $escape($title) ?></h2>
        </header>
        <div class="portal-dialog-body">
            <form id="<?= $escape($id . '-form') ?>" action="<?= $escape($mcpEmailUrl) ?>" method="post" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="<?= $escape($pending) ?>" autocomplete="off"<?= $guardChanges ? ' data-portal-guard-unsaved' : '' ?>>
                <div class="form-fields mcp-email-form"><?php $body(); ?></div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" form="<?= $escape($id . '-form') ?>" class="primary-button<?= $danger ? ' danger-button' : '' ?>"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span><?= $escape($submit) ?></button>
        </footer>
    </dialog>
<?php };

$editor = static function (?array $account = null) use ($dialog, $fields, $input, $connection, $escape): void {
    $name = $account['name'] ?? '';
    $creating = $name === '';
    $dialog($creating ? 'mcp-email-add' : 'mcp-email-edit-' . $name, $creating ? 'Adicionar conta' : 'Editar conta · ' . $name,
        $creating ? 'Salvar como inativa' : 'Salvar alterações', static function () use ($account, $creating, $name, $fields, $input, $connection, $escape): void {
        $fields($creating ? 'create' : 'edit', $name);
        if ($creating) {
            $input('name', 'Nome interno', '', 100, true, 'Ex. suporte');
        }
        $input('address', 'Endereço de e-mail', $account['address'] ?? '', 254, true);
        $input('display_name', 'Nome exibido no remetente', $account['display_name'] ?? '', 200, true);
        $input('description', 'Quando usar esta conta', $account['description'] ?? '', 240, true);
        $connection('incoming', $account['incoming'] ?? [], $creating, $account ?? []);
        $connection('smtp', $account['smtp'] ?? [], $creating, $account ?? []);
        ?>
        <details class="mcp-email-advanced">
            <summary>Opções avançadas</summary>
            <div class="mcp-email-fields">
                <?php foreach (['inbox' => 'Entrada IMAP', 'sent' => 'Enviados IMAP', 'drafts' => 'Rascunhos IMAP', 'trash' => 'Lixeira IMAP', 'archive' => 'Arquivo IMAP'] as $key => $label) : ?>
                    <?php $input($key, $label, $account['folders'][$key] ?? ($creating && $key === 'inbox' ? 'INBOX' : ''), 1000); ?>
                <?php endforeach; ?>
                <label class="form-field">
                    <span>Cópia de enviados</span>
                    <select name="sent_copy">
                        <?php foreach (['server' => 'Gerenciada pelo servidor', 'append' => 'Salvar via IMAP', 'none' => 'Não salvar cópia'] as $value => $label) : ?>
                            <option value="<?= $value ?>"<?= ($account['sent_copy'] ?? 'server') === $value ? ' selected' : '' ?>><?= $escape($label) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="form-field">
                    <span>Remetentes adicionais (De)</span>
                    <textarea name="allowed_senders" rows="2" maxlength="8192" placeholder="Um por linha"
                              aria-describedby="<?= $escape('mcp-email-senders-hint-' . $name) ?>"><?= $escape(implode("\n", $account['allowed_senders'] ?? [])) ?></textarea>
                </label>
                <p class="mcp-email-note" id="<?= $escape('mcp-email-senders-hint-' . $name) ?>">Endereços alternativos que podem aparecer no campo De. O servidor SMTP também precisa autorizar o uso desses endereços.</p>
                <?php foreach (['readable_roots' => 'Diretórios para ler anexos', 'writable_roots' => 'Diretórios para salvar anexos'] as $key => $label) : ?>
                    <label class="form-field">
                        <span><?= $escape($label) ?></span>
                        <textarea name="<?= $key ?>" rows="2" maxlength="8192" placeholder="Um por linha"><?= $escape(implode("\n", $account[$key] ?? [])) ?></textarea>
                    </label>
                <?php endforeach; ?>
            </div>
        </details>
    <?php }, guardChanges: true);
};

require __DIR__ . '/mcp-email-signature-view.php';
require __DIR__ . '/mcp-email-monitor-view.php';

$renderContentPanel('mcp-email-accounts', 'user', 'Contas de e-mail', static function () use (
    $accounts, $vaults, $fields, $button, $dialog, $editor, $signatureEditor, $monitorEditor, $mcpEmailUrl, $mcpEmailError, $renderCatalogTable, $escape
): void {
    if ($mcpEmailError !== null) { ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpEmailError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($mcpEmailUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    }
    $rows = [];
    foreach ($accounts as $account) {
        $protocols = array_filter([$account['incoming']['protocol'] ?? null, $account['smtp']['protocol'] ?? null]);
        $rows[] = ['id' => 'mcp-email-account-' . $account['name'], 'label' => $account['name'], 'account' => $account,
            'details' => [$account['address'], strtoupper(implode(' · ', $protocols))]];
    }
    if ($rows === []) : ?>
        <div class="form-fields"><p>Cadastre uma conta para receber por IMAP ou POP3 ou enviar por SMTP.</p></div>
    <?php else :
        $renderCatalogTable('mcp-email-accounts-title', 'Conta', $rows, static function (array $row) use ($fields, $button, $mcpEmailUrl, $escape): void {
            $account = $row['account'];
            $name = $account['name'];
            $active = $account['enabled'];
            $monitoring = $active && $account['monitoring'];
            $toggleLabel = $active ? 'Inativar conta' : 'Ativar conta';
            $button('edit', 'Editar', $name, ['dialog' => 'mcp-email-edit-' . $name]); ?>
            <?php if (isset($account['incoming'])) : ?>
                <?php $button('clock', $monitoring ? 'Checagem automática ativa' : 'Checagem automática', $name,
                    ['dialog' => 'mcp-email-monitor', 'monitor' => $name, 'active_monitor' => $monitoring]); ?>
            <?php endif; ?>
            <form method="post" action="<?= $escape($mcpEmailUrl) ?>" data-portal-form>
                <?php $fields('test', $name); $button('test', 'Testar conexão', $name); ?>
            </form>
            <?php if (isset($account['smtp'])) : ?>
                <?php $button('signature', 'Assinatura', $name, ['dialog' => 'mcp-email-signature-' . $name]); ?>
            <?php endif; ?>
            <form method="post" action="<?= $escape($mcpEmailUrl) ?>" data-portal-form>
                <?php $fields($active ? 'disable' : 'enable', $name); ?>
                <button class="primary-button secondary-button catalog-icon-button activation-switch"
                        id="mcp-email-active-<?= $escape($name) ?>" type="submit" role="switch"
                        aria-checked="<?= $active ? 'true' : 'false' ?>" aria-label="<?= $escape('Ativação da conta ' . $name) ?>"
                        title="<?= $escape($toggleLabel) ?>" data-portal-busy-button>
                    <span class="activation-switch-icon" aria-hidden="true"></span>
                    <span data-portal-busy-label aria-hidden="true"></span>
                </button>
            </form>
            <?php $button('delete', 'Remover', $name, ['dialog' => 'mcp-email-remove-' . $name]); ?>
        <?php }, renderStatus: static function (array $row) use ($escape): void {
            $account = $row['account'];
            $missing = ($account['incoming']['vault_missing'] ?? false) || ($account['smtp']['vault_missing'] ?? false);
            echo $account['enabled'] ? 'Ativa' : 'Inativa';
            if ($missing) : ?><small class="catalog-row-detail">Perfil KeePass indisponível</small><?php endif;
            if ($account['monitoring']) :
                $interval = $account['monitoring_interval'];
                ?><small class="catalog-row-detail">Checagem a cada <?= $escape(substr($interval, 0, -1)) ?> <?= str_ends_with($interval, 'H') ? 'h' : 'min' ?></small><?php
            endif;
        });
    endif;
    ?>
    <footer class="form-footer catalog-footer">
        <?php if (array_filter($accounts, static fn (array $account): bool => $account['enabled'] && $account['monitoring'] && isset($account['incoming']))) : ?>
            <form method="post" action="<?= $escape($mcpEmailUrl) ?>" data-portal-form data-portal-pending="Solicitando checagem…">
                <?php $fields('check_now', ''); ?>
                <button class="primary-button secondary-button" id="mcp-email-check-now" type="submit">Checar Agora</button>
            </form>
        <?php endif; ?>
        <?php if ($vaults === []) : ?>
            <a class="primary-button secondary-button" href="?menu=settings&amp;section=keepass">Configurar cofre KeePass</a>
        <?php else : ?>
            <button class="primary-button" id="mcp-email-add-button" type="button" data-portal-show-dialog="mcp-email-add" aria-haspopup="dialog">Adicionar conta</button>
        <?php endif; ?>
    </footer>
    <?php
    if ($vaults !== []) {
        $editor();
    }
    if (array_filter($accounts, static fn (array $account): bool => isset($account['incoming']))) {
        $monitorEditor();
    }
    foreach ($accounts as $account) {
        $name = $account['name'];
        $editor($account);
        if (isset($account['smtp'])) {
            $signatureEditor($account);
        }
        $dialog('mcp-email-remove-' . $name, 'Remover conta', 'Confirmar remoção', static function () use ($fields, $name, $escape): void {
            $fields('remove', $name); ?>
            <input type="hidden" name="confirm" value="1">
            <p>Remover a conta <strong><?= $escape($name) ?></strong> e sua checagem automática? A entrada KeePass e o histórico de submissões serão preservados.</p>
        <?php }, true);
    }
}, classes: 'catalog-panel mcp-email-catalog');
