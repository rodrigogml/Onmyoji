<?php

declare(strict_types=1);

$nfseUrl = $sectionUrl('mcp-nfse');
$fields = static function (string $action) use ($csrf, $escape): void { ?>
    <input type="hidden" name="action" value="<?= $escape($action) ?>">
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="">
<?php };

$vault = $mcpNfseState['vault'] ?? null;
$vaults = $mcpNfseState['vaults'] ?? [];
$profiles = $mcpNfseState['profiles'] ?? [];
$profileName = in_array('default', array_column($profiles, 'profile'), true) ? '' : 'default';
$entryPrefix = $mcpNfseState['entry_prefix'] ?? '';
$entrySuffix = $mcpNfseState['entry_suffix'] ?? '';
$activeUrl = $returnToSection;
$renderContentPanel('mcp-nfse-profiles', 'file', 'Perfis', static function () use (
    $vault, $vaults, $profiles, $mcpNfseError, $nfseUrl, $activeUrl, $fields, $escape, $renderCatalogTable,
    $sectionUrl, $profileName, $entryPrefix, $entrySuffix
): void {
    if (count($vaults) > 1) { ?>
        <nav class="form-footer catalog-footer" aria-label="Perfis KeePass">
            <?php foreach ($vaults as $item) : ?>
                <a class="primary-button<?= $item === $vault ? '' : ' secondary-button' ?>"
                   href="<?= $escape($nfseUrl . '&vault_profile=' . rawurlencode($item)) ?>"<?= $item === $vault ? ' aria-current="page"' : '' ?>><?= $escape($item) ?></a>
            <?php endforeach; ?>
        </nav>
    <?php }
    if ($mcpNfseError !== null) { ?>
        <div class="form-fields"><p role="alert"><?= $escape($mcpNfseError) ?></p></div>
        <footer class="form-footer"><a class="primary-button secondary-button" href="<?= $escape($activeUrl) ?>">Tentar novamente</a></footer>
        <?php return;
    }
    if ($vault === null) { ?>
        <div class="form-fields"><p>Cadastre um perfil KeePass para começar.</p></div>
        <footer class="form-footer"><a class="primary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a></footer>
        <?php return;
    }
    if ($profiles === []) { ?>
        <div class="form-fields"><p>Nenhum perfil cadastrado.</p></div>
    <?php } else {
        $rows = array_map(static function (array $item): array {
            $cnpj = preg_replace('~^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$~D', '$1.$2.$3/$4-$5', $item['cnpj']);
            $expiration = preg_replace('~^(\d{4})-(\d{2})-(\d{2})(?:T|$).*~D', '$3/$2/$1', $item['expires_at']);
            return ['id' => 'mcp-nfse-profile-' . $item['profile'], 'label' => $item['profile'],
                'details' => [$item['subject'], 'CNPJ ' . $cnpj, 'Validade até ' . $expiration,
                    'KeePass · ' . $item['vault_profile'] . ' · ' . $item['entry_path']]];
        }, $profiles);
        $renderCatalogTable('mcp-nfse-profiles-title', 'Perfil', $rows, static function (array $row) use (
            $activeUrl, $vault, $fields, $escape
        ): void { ?>
            <form action="<?= $escape($activeUrl) ?>" method="post" data-portal-form data-portal-pending="Testando comunicação com o ADN…">
                <?php $fields('mcp-nfse:test'); ?>
                <input type="hidden" name="profile" value="<?= $escape($row['label']) ?>">
                <input type="hidden" name="vault_profile" value="<?= $escape($vault) ?>">
                <button type="submit" id="mcp-nfse-test-<?= $escape($row['label']) ?>" class="primary-button secondary-button"
                        aria-label="<?= $escape('Testar comunicação · ' . $row['label']) ?>" data-portal-busy-button="keep-label">
                    <span data-portal-busy-label aria-hidden="true"></span>Testar comunicação
                </button>
            </form>
        <?php });
    } ?>
    <footer class="form-footer catalog-footer">
        <button type="button" id="mcp-nfse-add-button" class="primary-button" data-portal-show-dialog="mcp-nfse-add" aria-haspopup="dialog">Adicionar perfil</button>
    </footer>
    <dialog id="mcp-nfse-add" data-portal-dialog aria-labelledby="mcp-nfse-add-title" data-portal-fallback-focus="mcp-nfse-add-button">
        <header class="panel-header"><h2 id="mcp-nfse-add-title">Adicionar perfil</h2></header>
        <div class="portal-dialog-body">
            <form id="mcp-nfse-form" action="<?= $escape($activeUrl) ?>" method="post" autocomplete="off" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="Salvando perfil…">
                <?php $fields('mcp-nfse:save'); ?>
                <div class="form-fields">
                    <label class="form-field"><span>Nome do perfil</span>
                        <input name="profile" type="text" value="<?= $escape($profileName) ?>" required maxlength="40"
                               pattern="[a-z0-9][a-z0-9_\-]{0,39}" data-keepass-entry-profile
                               placeholder="Ex. empresa-matriz" autocomplete="off" autocapitalize="none" spellcheck="false">
                    </label>
                    <label class="form-field"><span>CNPJ do certificado</span>
                        <input name="cnpj" type="text" required maxlength="18" placeholder="00.000.000/0000-00" inputmode="numeric">
                    </label>
                    <label class="form-field"><span>Perfil KeePass</span>
                        <select name="vault_profile" required>
                            <?php foreach ($vaults as $item) : ?>
                                <option value="<?= $escape($item) ?>"<?= $item === $vault ? ' selected' : '' ?>><?= $escape($item) ?></option>
                            <?php endforeach; ?>
                        </select>
                    </label>
                    <label class="switch-field">
                        <span>Personalizar entrada KeePass</span>
                        <input type="checkbox" name="customize_credential_entry_path" value="1" data-keepass-entry-customize
                               aria-controls="mcp-nfse-entry">
                    </label>
                    <label class="form-field"><span>Caminho da entrada KeePass</span>
                        <input id="mcp-nfse-entry" type="text" name="credential_entry_path"
                               value="<?= $profileName !== '' ? $escape($entryPrefix . $profileName . $entrySuffix) : '' ?>"
                               maxlength="<?= MCP_NFSE_ENTRY_LENGTH ?>" placeholder="Preencha o nome do perfil"
                               data-keepass-entry-prefix="<?= $escape($entryPrefix) ?>" data-keepass-entry-suffix="<?= $escape($entrySuffix) ?>"
                               data-keepass-entry-name="profile" data-keepass-entry-require-profile
                               autocomplete="off" autocapitalize="none" spellcheck="false" required disabled>
                        <small id="mcp-nfse-entry-hint" class="form-field-hint keepass-entry-automatic-hint">
                            Caminho gerado automaticamente. Ative Personalizar entrada KeePass para editar.
                        </small>
                    </label>
                    <label class="form-field"><span>Certificado A1</span>
                        <input type="file" id="mcp-nfse-certificate" accept=".pfx,.p12" required
                               data-portal-json-file="pfx" data-max-bytes="<?= MCP_NFSE_UPLOAD_BYTES ?>" aria-describedby="mcp-nfse-file-hint">
                        <small id="mcp-nfse-file-hint" class="form-field-hint">Arquivo .pfx ou .p12 de até 64 KiB.</small>
                    </label>
                    <label class="form-field"><span>Senha do arquivo</span>
                        <input type="text" data-portal-secret="password" autocomplete="off" autocapitalize="off"
                               autocorrect="off" maxlength="256" spellcheck="false" hidden>
                        <small class="form-field-hint">Deixe em branco se o arquivo foi gerado sem senha.</small>
                    </label>
                </div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" id="mcp-nfse-save" form="mcp-nfse-form" class="primary-button"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Salvar perfil</button>
        </footer>
    </dialog>
<?php }, classes: 'catalog-panel');
