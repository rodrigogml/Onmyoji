<?php

declare(strict_types=1);

require __DIR__ . '/keepass-screen-fields.php';

$nfseUrl = $sectionUrl('mcp-nfse');
$fields = static function (string $action, ?string $grant = null) use ($csrf, $escape): void { ?>
    <input type="hidden" name="action" value="<?= $escape($action) ?>">
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="">
    <?php if ($grant !== null) : ?>
        <input type="hidden" name="grant" value="<?= $escape($grant) ?>">
    <?php endif; ?>
<?php };

if ($keepassSettingsMode !== 'real') {
    $renderContentPanel('mcp-nfse-gate', 'safe', 'Acesso ao KeePass', static function () use (
        $keepassSettingsMode, $keepassAccessError, $fields, $renderKeepassSecret, $nfseUrl, $sectionUrl, $escape
    ): void {
        if ($keepassAccessError !== null || $keepassSettingsMode === 'decoy') { ?>
            <div class="form-fields"><p role="alert"><?= $escape($keepassAccessError ?? 'Não foi possível localizar a ferramenta KeePassXC. Verifique a instalação.') ?></p></div>
        <?php } elseif ($keepassSettingsMode === 'initial') { ?>
            <div class="form-fields"><p>Configure as senhas de acesso aos cofres para cadastrar certificados.</p></div>
            <footer class="form-footer"><a class="primary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar acesso aos cofres</a></footer>
        <?php } else { ?>
            <form class="form-fields" id="mcp-nfse-unlock" action="<?= $escape($nfseUrl) ?>" method="post" autocomplete="off" data-portal-form>
                <?php $fields('keepass-settings:unlock'); ?>
                <?php $renderKeepassSecret('password', 'Senha de acesso ao KeePass'); ?>
            </form>
            <footer class="form-footer">
                <button class="primary-button" type="submit" form="mcp-nfse-unlock" data-portal-pending="Desbloqueando…">Desbloquear</button>
            </footer>
        <?php }
    });
    return;
}

$vault = $mcpNfseState['vault'] ?? null;
$vaults = $mcpNfseState['vaults'] ?? [];
$profiles = $mcpNfseState['profiles'] ?? [];
$activeUrl = $returnToSection;
$grant = $keepassGrant['grant'];

$renderContentPanel('mcp-nfse-profiles', 'file', 'Certificados A1 · Produção Restrita', static function () use (
    $vault, $vaults, $profiles, $mcpNfseError, $nfseUrl, $activeUrl, $fields, $grant, $escape, $renderCatalogTable, $sectionUrl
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
        <div class="form-fields"><p>Cadastre um perfil KeePass para guardar o certificado A1.</p></div>
        <footer class="form-footer"><a class="primary-button" href="<?= $escape($sectionUrl('keepass')) ?>">Configurar cofre KeePass</a></footer>
        <?php return;
    }
    if ($profiles === []) { ?>
        <div class="form-fields"><p>Nenhum certificado A1 cadastrado neste perfil KeePass.</p></div>
    <?php } else {
        $rows = array_map(static function (array $item): array {
            $cnpj = preg_replace('~^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$~D', '$1.$2.$3/$4-$5', $item['cnpj']);
            $expiration = preg_replace('~^(\d{4})-(\d{2})-(\d{2})(?:T|$).*~D', '$3/$2/$1', $item['expires_at']);
            return ['id' => 'mcp-nfse-profile-' . $item['profile'], 'label' => $item['profile'],
                'details' => [$item['subject'], 'CNPJ ' . $cnpj, 'Validade até ' . $expiration]];
        }, $profiles);
        $renderCatalogTable('mcp-nfse-profiles-title', 'Perfil fiscal', $rows, static function (array $row) use (
            $activeUrl, $vault, $grant, $fields, $escape
        ): void { ?>
            <form action="<?= $escape($activeUrl) ?>" method="post" data-portal-form data-portal-pending="Testando comunicação com o ADN…">
                <?php $fields('mcp-nfse:test', $grant); ?>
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
        <button type="button" id="mcp-nfse-add-button" class="primary-button" data-portal-show-dialog="mcp-nfse-add" aria-haspopup="dialog">Cadastrar certificado</button>
    </footer>
    <dialog id="mcp-nfse-add" data-portal-dialog aria-labelledby="mcp-nfse-add-title">
        <header class="panel-header"><h2 id="mcp-nfse-add-title">Cadastrar certificado A1</h2></header>
        <div class="portal-dialog-body">
            <form id="mcp-nfse-form" action="<?= $escape($activeUrl) ?>" method="post" autocomplete="off" data-portal-form
                  data-portal-refresh-dialog data-portal-pending="Salvando certificado no KeePass…">
                <?php $fields('mcp-nfse:save', $grant); ?>
                <input type="hidden" name="vault_profile" value="<?= $escape($vault) ?>">
                <div class="form-fields">
                    <label class="form-field"><span>Perfil fiscal</span>
                        <input name="profile" type="text" required maxlength="40" pattern="[a-z0-9][a-z0-9_\-]{0,39}"
                               placeholder="Ex. empresa-matriz" autocomplete="off" autocapitalize="none" spellcheck="false">
                    </label>
                    <label class="form-field"><span>CNPJ do certificado</span>
                        <input name="cnpj" type="text" required maxlength="18" placeholder="00.000.000/0000-00" inputmode="numeric">
                    </label>
                    <label class="form-field"><span>Perfil KeePass</span><input type="text" value="<?= $escape($vault) ?>" readonly></label>
                    <label class="form-field"><span>Arquivo do certificado</span>
                        <input type="file" id="mcp-nfse-certificate" accept=".pfx,.p12" required
                               data-portal-json-file="pfx" data-max-bytes="<?= MCP_NFSE_UPLOAD_BYTES ?>" aria-describedby="mcp-nfse-file-hint">
                        <small id="mcp-nfse-file-hint" class="form-field-hint">Arquivo .pfx ou .p12 de até 64 KiB.</small>
                    </label>
                    <label class="form-field"><span>Senha do arquivo</span>
                        <input type="password" data-portal-secret="password" autocomplete="new-password" maxlength="256" spellcheck="false">
                        <small class="form-field-hint">Deixe em branco se o arquivo foi gerado sem senha.</small>
                    </label>
                </div>
            </form>
        </div>
        <footer class="form-footer">
            <button type="button" class="primary-button secondary-button" data-portal-close-dialog>Cancelar</button>
            <button type="submit" id="mcp-nfse-save" form="mcp-nfse-form" class="primary-button"
                    data-portal-busy-button="keep-label"><span data-portal-busy-label aria-hidden="true"></span>Salvar no KeePass</button>
        </footer>
    </dialog>
<?php }, classes: 'catalog-panel');
