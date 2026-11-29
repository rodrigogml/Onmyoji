<?php

declare(strict_types=1);

$settings = $cloudflareState['settings'] ?? [];
$tunnel = $cloudflareState['tunnel'] ?? [];
$gateway = $cloudflareState['gateway'] ?? [];
$vaultProfiles = $cloudflareState['vault_profiles'] ?? [];
$vaultProfile = ($settings['credential_profile'] ?? '') ?: (count($vaultProfiles) === 1 ? $vaultProfiles[0] : '');
$installDirectory = $cloudflareState['install_directory'] ?? '';
$executable = $settings['cloudflared_executable'] ?? '';
$canConfigure = $vaultProfiles !== [];
$binaryInspection = $cloudflareResults['inspect_binary'] ?? null;
$binaryCandidates = $binaryInspection['candidates'] ?? [];
$verifiedCandidates = array_filter($binaryCandidates, static fn (array $candidate): bool => ($candidate['verified'] ?? false) === true);
$publicationOperation = $cloudflareResults['inspect_publication'] ?? [];
$publication = $publicationOperation['result'] ?? [];
$diagnostic = $cloudflareResults['diagnose'] ?? [];
$rollbackPreviews = $cloudflareState['rollback_previews'] ?? [];
$cloudflareUrl = $sectionUrl('cloudflare');
$cloudflareRevision = $cloudflareState['revision'] ?? '';
$cloudflareError = $cloudflareState['error'] ?? $cloudflareState['configuration_issue']['message'] ?? '';
$hasRevision = $cloudflareRevision !== '';
$canInspect = ($tunnel['configured'] ?? false) && ($tunnel['cloudflared_available'] ?? false);
$canConsultPublication = $hasRevision && $canInspect && ($cloudflareState['daemon_running'] ?? false);
$operationTitles = [
    'configure' => 'Salvar configuração',
    'inspect_publication' => 'Consultar publicação',
    'provision' => 'Provisionar publicação',
    'adopt_publication' => 'Reutilizar Tunnel',
    'rollback_publication' => 'Restaurar publicação',
    'install_binary' => 'Instalar executável',
    'rollback_binary' => 'Restaurar executável',
    'use_binary' => 'Usar executável existente',
];
$recentOperations = array_intersect_key($cloudflareResults, $operationTitles);
$recentOperations = array_filter($recentOperations, static fn (array $result): bool => isset($result['operation_id'], $result['state']));

$cloudflareForm = static function (string $action) use ($csrf, $cloudflareRevision, $escape): void { ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="revision" value="<?= $escape($cloudflareRevision) ?>">
    <input type="hidden" name="action" value="cloudflare:<?= $escape($action) ?>">
<?php };

$cloudflareDetails = static function (array $rows) use ($escape): void { ?>
    <dl class="detail-list">
        <?php foreach ($rows as $label => $value) : ?>
            <div class="detail-row">
                <dt><?= $escape($label) ?></dt>
                <dd><?= $escape($value) ?></dd>
            </div>
        <?php endforeach; ?>
    </dl>
<?php };

$cloudflareStateLabel = static fn (string $state): string => match ($state) {
    'queued', 'pending' => 'Aguardando',
    'running' => 'Em andamento',
    'ok', 'ready', 'passed', 'success', 'succeeded', 'completed' => 'Concluído',
    'failed', 'error' => 'Falhou',
    'warning', 'warn' => 'Atenção',
    'blocked', 'missing', 'unavailable' => 'Pendente',
    'interrupted' => 'Interrompido',
    'cancelled', 'canceled' => 'Cancelado',
    default => $state,
};
?>
<?php if ($cloudflareError !== '') : ?>
    <div class="notice notice-error cloudflare-notice" role="alert">
        <?= $icon('alert') ?>
        <span class="notice-text"><?= $escape($cloudflareError) ?></span>
    </div>
<?php endif; ?>
<section class="panel cloudflare-panel cloudflare-status-panel" aria-labelledby="cloudflare-status-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="cloudflare-status-title">Estado da publicação</h2>
    </header>
    <?php $cloudflareDetails([
        'Hostname público' => ($settings['hostname'] ?? '') ?: 'A configurar',
        'Daemon' => ($cloudflareState['daemon_running'] ?? false) ? 'Em execução' : 'Indisponível',
        'Gateway HTTPS' => ($gateway['ready'] ?? false) ? 'Pronto' : 'Aguardando',
        'Tunnel' => match (true) {
            ($tunnel['provisioned'] ?? false) === true => 'Provisionado',
            ($tunnel['configured'] ?? false) === true => 'Configurado',
            default => 'A configurar',
        },
        'Conector' => match (true) {
            ($tunnel['connected'] ?? false) === true => 'Conectado à Cloudflare',
            ($tunnel['running'] ?? false) === true => 'Em execução, aguardando conexão',
            default => 'Parado',
        },
        'Rotas do Tunnel' => ($tunnel['ingress_ready'] ?? false) ? 'Origem confirmada' : 'Aguardando confirmação',
    ]); ?>
    <?php if (!empty($tunnel['last_error'])) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help" role="status"><?= $escape($tunnel['last_error']) ?></p>
        </div>
    <?php endif; ?>
</section>

<?php if ($recentOperations !== []) : ?>
    <section class="panel cloudflare-panel" aria-labelledby="cloudflare-operations-title">
        <header class="panel-header">
            <?= $icon('clock') ?>
            <h2 id="cloudflare-operations-title">Operações recentes</h2>
        </header>
        <?php foreach (array_reverse($recentOperations, true) as $action => $operation) : ?>
            <div class="cloudflare-block">
                <h3><?= $escape($operationTitles[$action]) ?></h3>
                <p class="cloudflare-help" role="<?= !empty($operation['error']) ? 'alert' : 'status' ?>">
                    <?= $escape($cloudflareStateLabel($operation['state'])) ?>
                    <?php if (!empty($operation['error'])) : ?>
                        · <?= $escape($operation['error']) ?>
                    <?php elseif (!empty($operation['progress']) && $operation['state'] !== 'succeeded') : ?>
                        · <?= $escape($operation['progress']) ?>
                    <?php endif; ?>
                </p>
                <?php if (in_array($operation['state'], ['queued', 'running'], true)) : ?>
                    <form method="post" action="<?= $escape($cloudflareUrl) ?>">
                        <?php $cloudflareForm('operation_status'); ?>
                        <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
                        <button class="primary-button cloudflare-secondary-button" type="submit" aria-label="Atualizar estado: <?= $escape($operationTitles[$action]) ?>">Atualizar estado</button>
                    </form>
                <?php endif; ?>
            </div>
        <?php endforeach; ?>
    </section>
<?php endif; ?>

<form class="panel settings-form cloudflare-panel" method="post" action="<?= $escape($cloudflareUrl) ?>" aria-labelledby="cloudflare-config-title">
    <header class="panel-header">
        <?= $icon('sliders') ?>
        <h2 id="cloudflare-config-title">Conta, zona e credencial</h2>
    </header>
    <?php $cloudflareForm('configure'); ?>
    <input type="hidden" name="confirm" value="1">
    <div class="form-fields cloudflare-fields">
        <p class="cloudflare-help" id="cloudflare-id-help">
            Copie o Account ID e o Zone ID da página do domínio no painel Cloudflare.
            <a href="https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/">Localizar os identificadores</a>.
        </p>
        <label class="cloudflare-field">
            <span>Account ID</span>
            <input name="account_id" value="<?= $escape($settings['account_id'] ?? '') ?>" aria-describedby="cloudflare-id-help" required maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
        </label>
        <label class="cloudflare-field">
            <span>Zone ID</span>
            <input name="zone_id" value="<?= $escape($settings['zone_id'] ?? '') ?>" aria-describedby="cloudflare-id-help" required maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false">
        </label>
        <label class="cloudflare-field cloudflare-field-wide">
            <span>Hostname público</span>
            <input name="hostname" value="<?= $escape($settings['hostname'] ?? '') ?>" placeholder="akuma.exemplo.com.br" required maxlength="253" autocomplete="off" autocapitalize="none" spellcheck="false">
        </label>
        <?php if ($vaultProfiles !== []) : ?>
            <label class="cloudflare-field">
                <span>Perfil KeePass</span>
                <select name="credential_profile" required>
                    <option value=""<?= in_array($vaultProfile, $vaultProfiles, true) ? '' : ' selected' ?> disabled>Selecione um perfil</option>
                    <?php foreach ($vaultProfiles as $profile) : ?>
                        <option value="<?= $escape($profile) ?>"<?= $profile === $vaultProfile ? ' selected' : '' ?>><?= $escape($profile) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        <?php else : ?>
            <p class="cloudflare-help">Cadastre um perfil KeePass no setup da instância para salvar a configuração do Tunnel.</p>
        <?php endif; ?>
        <label class="cloudflare-field">
            <span>Entrada KeePass</span>
            <input name="credential_entry_path" value="<?= $escape(($settings['credential_entry_path'] ?? '') ?: ($cloudflareState['default_entry_path'] ?? '')) ?>" aria-describedby="cloudflare-credential-help" required maxlength="512" autocomplete="off" spellcheck="false">
        </label>
        <p class="cloudflare-help" id="cloudflare-credential-help">Guarde o API Token no campo Senha da entrada KeePass. Dê a ele permissão para editar Cloudflare Tunnel nesta conta e DNS nesta zona.</p>
    </div>
    <footer class="form-footer">
        <button class="primary-button" type="submit"<?= $hasRevision && $canConfigure ? '' : ' disabled' ?>>Salvar configuração</button>
    </footer>
</form>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-binary-title">
    <header class="panel-header">
        <?= $icon('terminal') ?>
        <h2 id="cloudflare-binary-title">Executável cloudflared</h2>
    </header>
    <?php
    $binaryRows = ['Executável em uso' => $executable ?: 'A selecionar'];
    if (!empty($settings['managed_version'])) {
        $binaryRows['Versão instalada pelo Onmyōji'] = $settings['managed_version'];
    }
    if (!empty($binaryInspection['latest_version'])) {
        $binaryRows['Versão oficial estável'] = $binaryInspection['latest_version'];
    }
    $cloudflareDetails($binaryRows);
    ?>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
        <?php $cloudflareForm('inspect_binary'); ?>
        <div class="form-fields">
            <label class="cloudflare-field">
                <span>Pasta ou executável existente</span>
                <input name="path" value="<?= $escape($binaryInspection['path'] ?? $cloudflareState['inspection_path'] ?? $installDirectory) ?>" aria-describedby="cloudflare-binary-help" required maxlength="4096" autocomplete="off" spellcheck="false">
            </label>
            <p class="cloudflare-help" id="cloudflare-binary-help">Use um caminho absoluto. A interface web verifica o executável com a release oficial antes de permitir o uso. O setup local também aceita um binário em que você já confia.</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit">Verificar executável</button>
        </footer>
    </form>

    <?php if ($binaryInspection !== null) : ?>
        <?php if (count($verifiedCandidates) !== count($binaryCandidates) || $binaryCandidates === [] || !empty($binaryInspection['latest_error']) || !empty($binaryInspection['errors'])) : ?>
            <div class="cloudflare-block" role="status">
                <?php if ($binaryCandidates === []) : ?>
                    <p class="cloudflare-help">Nenhum executável válido encontrado no caminho verificado.</p>
                <?php endif; ?>
                <?php foreach (array_diff_key($binaryCandidates, $verifiedCandidates) as $candidate) : ?>
                    <p class="cloudflare-help"><?= $escape($candidate['executable']) ?> · Verificação da release oficial pendente.</p>
                <?php endforeach; ?>
                <?php foreach ($binaryInspection['errors'] ?? [] as $binaryError) : ?>
                    <p class="cloudflare-help"><?= $escape($binaryError['executable']) ?> · <?= $escape($binaryError['message']) ?></p>
                <?php endforeach; ?>
                <?php if (!empty($binaryInspection['latest_error'])) : ?>
                    <p class="cloudflare-help"><?= $escape($binaryInspection['latest_error']) ?></p>
                <?php endif; ?>
            </div>
        <?php endif; ?>
        <?php if ($verifiedCandidates !== []) : ?>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
                <?php $cloudflareForm('use_binary'); ?>
                <input type="hidden" name="confirm" value="1">
                <div class="form-fields">
                    <fieldset class="cloudflare-candidates">
                        <legend>Executáveis validados</legend>
                        <?php foreach ($verifiedCandidates as $candidate) : ?>
                            <label class="cloudflare-candidate">
                                <input type="radio" name="path" value="<?= $escape($candidate['executable']) ?>" required<?= count($verifiedCandidates) === 1 ? ' checked' : '' ?>>
                                <span><?= $escape($candidate['executable']) ?><small>Versão <?= $escape($candidate['version']) ?></small></span>
                            </label>
                        <?php endforeach; ?>
                    </fieldset>
                </div>
                <footer class="form-footer">
                    <button class="primary-button" type="submit"<?= $hasRevision ? '' : ' disabled' ?>>Usar executável selecionado</button>
                </footer>
            </form>
        <?php endif; ?>
    <?php endif; ?>

    <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
        <?php $cloudflareForm('install_binary'); ?>
        <div class="form-fields">
            <?php if ($installDirectory !== '') : ?>
                <p class="cloudflare-help">Pasta gerenciada de instalação · <?= $escape($installDirectory) ?></p>
            <?php endif; ?>
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo baixar e usar a versão estável oficial.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit"<?= $hasRevision ? '' : ' disabled' ?>><?= ($binaryInspection['update_available'] ?? false) ? 'Instalar atualização' : 'Instalar versão oficial' ?></button>
        </footer>
    </form>
    <?php if (!empty($settings['previous_executable'])) : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
            <?php $cloudflareForm('rollback_binary'); ?>
            <div class="form-fields">
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Voltar para <?= $escape($settings['previous_executable']) ?>.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button cloudflare-secondary-button" type="submit"<?= $hasRevision ? '' : ' disabled' ?>>Restaurar executável anterior</button>
            </footer>
        </form>
    <?php endif; ?>
</section>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-diagnosis-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="cloudflare-diagnosis-title">Diagnóstico</h2>
    </header>
    <?php if (empty($diagnostic['checks'])) : ?>
        <div class="cloudflare-block">
            <p class="cloudflare-help">Verifique o daemon, o KeePass, o Gateway, o executável e a conexão do Tunnel.</p>
        </div>
    <?php else : ?>
        <dl class="detail-list" aria-live="polite">
            <?php foreach ($diagnostic['checks'] as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd><?= $escape($cloudflareStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?><?php if (!empty($check['action'])) : ?><br><span class="cloudflare-help"><?= $escape($check['action']) ?></span><?php endif; ?></dd>
                </div>
            <?php endforeach; ?>
        </dl>
    <?php endif; ?>
    <form method="post" class="form-footer" action="<?= $escape($cloudflareUrl) ?>">
        <?php $cloudflareForm('diagnose'); ?>
        <button class="primary-button cloudflare-secondary-button" type="submit">Executar diagnóstico</button>
    </form>
</section>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-publish-title">
    <header class="panel-header">
        <?= $icon('globe') ?>
        <h2 id="cloudflare-publish-title">Preparar ou recuperar publicação</h2>
    </header>
    <div class="cloudflare-block">
        <p class="cloudflare-help">Consulte o hostname na Cloudflare para criar uma publicação ou reutilizar o Tunnel existente.</p>
        <?php if (!$canInspect) : ?>
            <p class="cloudflare-help">Salve a configuração e selecione ou instale o executável para consultar a publicação.</p>
        <?php elseif (!($cloudflareState['daemon_running'] ?? false)) : ?>
            <p class="cloudflare-help">Inicie o daemon da instância para preparar a publicação.</p>
        <?php endif; ?>
    </div>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
        <?php $cloudflareForm('inspect_publication'); ?>
        <div class="form-fields">
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo iniciar o Gateway e o serviço do Tunnel, se necessário.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit"<?= $canConsultPublication ? '' : ' disabled' ?>>Consultar publicação</button>
        </footer>
    </form>

    <?php if ($publication !== []) : ?>
        <?php $existingPublication = ($publication['status'] ?? '') === 'existing'; ?>
        <div class="cloudflare-block" role="status">
            <h3><?= $existingPublication ? 'Publicação existente' : 'Nova publicação' ?></h3>
            <?php if (!empty($publication['message'])) : ?>
                <p class="cloudflare-help"><?= $escape($publication['message']) ?></p>
            <?php endif; ?>
            <?php
            $publicationRows = [
                'Hostname público' => $publication['hostname'] ?? '',
                'Origem do Gateway' => $publication['new_origin'] ?? '',
            ];
            if ($existingPublication) {
                $publicationRows['Tunnel existente'] = ($publication['tunnel_name'] ?? '') . ' · ' . ($publication['tunnel_id'] ?? '');
                $publicationRows['Origem atual'] = ($publication['current_origin'] ?? '') ?: 'Sem origem';
                $publicationRows['DNS'] = ($publication['dns_action'] ?? '') === 'reuse' ? 'Reutilizar CNAME existente' : 'Criar CNAME';
            }
            $cloudflareDetails($publicationRows);
            ?>
        </div>
        <?php
        $publicationPreviewId = $existingPublication ? ($publication['preview_id'] ?? '') : ($publicationOperation['operation_id'] ?? '');
        ?>
        <?php if (in_array($publication['status'] ?? '', ['new', 'existing'], true) && $publicationPreviewId !== '') : ?>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
                <?php $cloudflareForm($existingPublication ? 'adopt_publication' : 'provision'); ?>
                <input type="hidden" name="preview_id" value="<?= $escape($publicationPreviewId) ?>">
                <div class="form-fields">
                    <label class="cloudflare-confirmation">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span><?= $existingPublication ? 'Autorizo reutilizar o Tunnel e aplicar a origem e a CA deste Gateway.' : 'Autorizo criar o Tunnel, a rota e o registro DNS desta publicação.' ?></span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button" type="submit"<?= $hasRevision ? '' : ' disabled' ?>><?= $existingPublication ? 'Reutilizar Tunnel' : 'Provisionar publicação' ?></button>
                </footer>
            </form>
        <?php endif; ?>
    <?php endif; ?>

    <?php if ($rollbackPreviews !== []) : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($cloudflareUrl) ?>">
            <?php $cloudflareForm('rollback_publication'); ?>
            <div class="form-fields">
                <label class="cloudflare-field">
                    <span>Publicação anterior</span>
                    <select name="preview_id" required>
                        <option value="" selected disabled>Selecione uma recuperação</option>
                        <?php foreach ($rollbackPreviews as $preview) : ?>
                            <option value="<?= $escape($preview['preview_id']) ?>"><?= $escape($preview['hostname'] . ' · ' . $preview['tunnel_name'] . ' · ' . substr($preview['preview_id'], 0, 8)) ?></option>
                        <?php endforeach; ?>
                    </select>
                </label>
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Autorizo restaurar a configuração anterior desta publicação.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button cloudflare-secondary-button" type="submit"<?= $hasRevision ? '' : ' disabled' ?>>Restaurar publicação anterior</button>
            </footer>
        </form>
    <?php endif; ?>
</section>
