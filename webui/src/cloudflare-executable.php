<?php

declare(strict_types=1);

$settings = $cloudflareState['settings'] ?? [];
$binaryUrl = $cloudflareUrl('executavel');
$binaryInspection = $cloudflareResults['inspect_binary'] ?? null;
$binaryDiagnostic = $cloudflareResults['diagnose_executable']['checks'] ?? [];
$candidateMap = array_column($binaryInspection['candidates'] ?? [], null, 'executable');
$versionErrors = array_column($cloudflareState['binary_candidate_errors'] ?? [], null, 'executable');
foreach ($cloudflareState['binary_candidates'] ?? [] as $candidate) {
    $path = $candidate['executable'];
    $inspected = $candidateMap[$path] ?? [];
    if (empty($candidate['version']) && !empty($inspected['version'])
        && (!isset($versionErrors[$path]) || ($versionErrors[$path]['code'] ?? '') === 'unverified_executable')) {
        $candidate['version'] = $inspected['version'];
        $candidate['verified'] = $inspected['verified'] ?? false;
        $candidate['selectable'] = $inspected['selectable'] ?? $candidate['verified'];
        unset($versionErrors[$path]);
    }
    $candidateMap[$path] = $candidate;
}
$installDirectory = $cloudflareState['install_directory'] ?? '';
$managedInstalled = ($cloudflareState['managed_installed'] ?? false) === true;
$managedUninstallBlocked = ($cloudflareState['managed_uninstall_blocked'] ?? false) === true;
$binaryAvailable = ($cloudflareState['active_binary_available'] ?? $cloudflareState['tunnel']['cloudflared_available'] ?? false) === true;
$resolvedActive = $cloudflareState['active_binary'] ?? ($binaryAvailable ? ($cloudflareState['inspection_path'] ?? '') : '');
$activeBinary = $resolvedActive ?: ($settings['cloudflared_executable'] ?? '');
$activeBinaryRevision = $cloudflareState['active_binary_revision'] ?? '';
$binarySource = ($cloudflareState['active_binary_source'] ?? '') ?: match (true) {
    !empty($settings['managed_version']) => 'managed',
    $binaryAvailable => 'system',
    default => '',
};
$updateOperation = $cloudflareResults['update_binary'] ?? [];
$activeVersion = '';
$hasActiveOption = $binaryAvailable && $resolvedActive !== '';
if ($hasActiveOption) {
    $candidate = $candidateMap[$resolvedActive] ?? ['executable' => $resolvedActive, 'source' => $binarySource, 'selectable' => false];
    $versionError = $versionErrors[$resolvedActive]['code'] ?? null;
    if ($versionError === null || $versionError === 'unverified_executable') {
        $activeVersion = ($cloudflareState['active_binary_version'] ?? '') ?: ($candidate['version'] ?? '');
        $updated = cloudflareCompletedBinaryUpdate($cloudflareResults);
        $updatedVersion = $updated['version'] ?? null;
        if ($activeVersion === '' && ($updated['executable'] ?? null) === $resolvedActive
            && in_array($updated['status'] ?? null, ['updated', 'already_current'], true)
            && is_string($updatedVersion) && preg_match('/\Av?\d{4}\.\d+\.\d+\z/', $updatedVersion)) {
            $activeVersion = ltrim($updatedVersion, 'v');
            unset($versionErrors[$resolvedActive]);
        }
    }
    $candidateMap[$resolvedActive] = array_replace($candidate, ['active' => true, 'version' => $activeVersion]);
}
$binaryErrors = array_replace(array_column($binaryInspection['errors'] ?? [], null, 'executable'), $versionErrors);
$selectable = array_filter(
    array_diff_key($candidateMap, $versionErrors),
    static fn (array $candidate): bool => !empty($candidate['version']) && ($candidate['selectable'] ?? $candidate['verified'] ?? false) === true,
);
$versionOptions = array_intersect_key($candidateMap, $selectable + ($hasActiveOption ? [$resolvedActive => true] : []));
$binarySourceLabel = static fn (string $source): string => match ($source) {
    'managed' => 'Instalação gerenciada',
    'system' => 'Sistema',
    'manual' => 'Caminho manual',
    default => '',
};
$runningConnectors = array_column(array_filter(
    $cloudflareState['management']['tunnels'] ?? [],
    static fn (array $tunnel): bool => ($tunnel['running'] ?? false) === true,
), 'name');
$integratedConnectorRunning = ($cloudflareState['tunnel']['running'] ?? false) === true;
$selectionOperation = $cloudflareResults['use_binary'] ?? [];
$installationOperation = $cloudflareResults['install_binary'] ?? [];
$uninstallationOperation = $cloudflareResults['uninstall_binary'] ?? [];
$binaryBusy = in_array($selectionOperation['state'] ?? '', ['queued', 'running'], true)
    || in_array($installationOperation['state'] ?? '', ['queued', 'running'], true)
    || in_array($updateOperation['state'] ?? '', ['queued', 'running'], true)
    || in_array($uninstallationOperation['state'] ?? '', ['queued', 'running'], true);
$canChangeBinary = $cloudflareRevision !== '' && !$binaryBusy;
$wantBinaryFragment = static fn (string $name): bool => ($cloudflareFragments ?? null) === null
    || in_array('cloudflare-executable-' . $name, $cloudflareFragments, true);

$renderBinaryConfirmation = static function (
    string $id, string $form, string $title, string $confirm, string $description, bool $includeCandidate = false,
    bool $destructive = false, string $targetPath = '',
) use ($runningConnectors, $integratedConnectorRunning, $escape, $icon): void { ?>
    <dialog class="cloudflare-dialog" id="<?= $escape($id) ?>" data-portal-dialog aria-labelledby="<?= $escape($id) ?>-title">
        <header class="panel-header">
            <?= $icon('terminal') ?>
            <h2 id="<?= $escape($id) ?>-title"><?= $escape($title) ?></h2>
        </header>
        <div class="portal-dialog-body">
            <div class="cloudflare-block">
                <p class="cloudflare-help"><?= $escape($description) ?></p>
                <?php if ($includeCandidate) : ?>
                    <p class="cloudflare-binary-path" data-cloudflare-binary-candidate></p>
                <?php elseif ($targetPath !== '') : ?>
                    <p class="cloudflare-binary-path"><?= $escape($targetPath) ?></p>
                <?php endif; ?>
                <?php if (!$destructive && ($runningConnectors !== [] || $integratedConnectorRunning)) : ?>
                    <div data-cloudflare-binary-impacts>
                        <?php if ($integratedConnectorRunning) : ?>
                            <p class="cloudflare-help">A troca do executável reinicia o conector da publicação integrada.</p>
                        <?php endif; ?>
                        <?php if ($runningConnectors !== []) : ?>
                            <p class="cloudflare-help">Os conectores <?= $escape(implode(', ', $runningConnectors)) ?> adotam a nova versão ao reiniciar.</p>
                        <?php endif; ?>
                    </div>
                <?php endif; ?>
            </div>
        </div>
        <footer class="form-footer">
            <form method="dialog">
                <button class="primary-button secondary-button" type="submit" data-portal-close-dialog autofocus>Cancelar</button>
            </form>
            <button class="primary-button<?= $destructive ? ' danger-button' : '' ?>" type="submit" form="<?= $escape($form) ?>" data-cloudflare-binary-confirmation-submit><?= $escape($confirm) ?></button>
        </footer>
    </dialog>
<?php };

?>
<?php if ($wantBinaryFragment('current')) : ?>
<?php $renderContentPanel('cloudflare-executable-current', 'terminal', 'Instalação atual', static function () use (
    $binaryAvailable, $activeBinary, $activeBinaryRevision, $activeVersion, $binarySource, $binarySourceLabel,
    $cloudflareDetails, $binaryUrl, $escape, $cloudflareForm, $cloudflareRevision, $canChangeBinary,
    $cloudflareOperations, $renderBinaryConfirmation
): void {
    $binaryRows = ['Executável' => $binaryAvailable && $activeBinary !== ''
        ? basename(str_replace('\\', '/', $activeBinary))
        : 'Não localizado'];
    if ($binaryAvailable && $activeBinary !== '') {
        $binaryRows['Versão'] = $activeVersion !== '' ? $activeVersion : 'Indisponível';
    }
    if ($binarySource !== '') {
        $binaryRows['Origem'] = $binarySourceLabel($binarySource);
    }
    if ($activeBinary !== '' && ($binaryAvailable || $activeBinary !== 'cloudflared')) {
        $binaryRows['Caminho'] = $activeBinary;
    }
    $cloudflareDetails($binaryRows);
    ?>
    <footer class="form-footer">
        <form method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Executando diagnóstico…">
            <?php $cloudflareForm('diagnose_executable', $cloudflareRevision); ?>
            <button class="primary-button secondary-button" id="cloudflare-run-executable-diagnostic" type="submit"
                    data-portal-open-dialog="cloudflare-executable-dialog">Executar diagnóstico</button>
        </form>
        <form id="cloudflare-update-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-cloudflare-binary-confirmation="cloudflare-update-binary-confirmation" data-portal-pending="Atualizando cloudflared…">
            <?php $cloudflareForm('update_binary', $cloudflareRevision); ?>
            <input type="hidden" name="binary_revision" value="<?= $escape($activeBinaryRevision) ?>">
            <input type="hidden" name="confirm" value="1">
            <button class="primary-button" id="cloudflare-update-binary-trigger" type="button"
                    data-cloudflare-binary-confirmation-open="cloudflare-update-binary-confirmation"
                    aria-haspopup="dialog" aria-controls="cloudflare-update-binary-confirmation"<?= $canChangeBinary && $binaryAvailable && $activeBinaryRevision !== '' ? '' : ' disabled' ?>>Atualizar</button>
        </form>
    </footer>
    <?php $cloudflareOperations('executavel', ['update_binary' => 'Atualizando cloudflared…']); ?>
    <?php $renderBinaryConfirmation(
        'cloudflare-update-binary-confirmation', 'cloudflare-update-binary',
        'Atualizar cloudflared', 'Confirmar atualização',
        $binarySource === 'managed'
            ? 'Buscar e ativar a versão estável oficial mais recente da instalação gerenciada.'
            : 'Buscar a versão estável oficial mais recente e atualizar o executável em uso no mesmo caminho.',
        targetPath: $activeBinary,
    ); ?>
<?php }, classes: 'cloudflare-panel cloudflare-binary-current', headingId: 'cloudflare-binary-title', fragment: true); ?>
<?php endif; ?>

<?php if ($wantBinaryFragment('selection')) : ?>
<?php $renderContentPanel('cloudflare-executable-selection', 'sliders', 'Selecionar executável', static function () use (
    $binaryUrl, $escape, $cloudflareForm, $cloudflareRevision, $versionOptions, $selectable,
    $binarySourceLabel, $activeBinary, $canChangeBinary, $cloudflareOperations,
    $binaryInspection, $binaryErrors, $binaryAvailable, $renderBinaryConfirmation
): void {
    $selectionHint = match (true) {
        $selectable !== [] => 'Selecione uma versão',
        $versionOptions !== [] => 'Executável em uso',
        $binaryAvailable || $binaryErrors !== [] || $binaryInspection !== null => 'Nenhuma versão disponível',
        default => 'Localize os executáveis primeiro',
    };
    ?>
    <form id="cloudflare-discover-binary" method="post" action="<?= $escape($binaryUrl) ?>" hidden data-portal-form
          data-portal-pending="Localizando executáveis…">
        <?php $cloudflareForm('inspect_binary', $cloudflareRevision); ?>
    </form>
    <form class="cloudflare-action-form" id="cloudflare-select-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
          data-cloudflare-binary-confirmation="cloudflare-use-binary-confirmation"
          data-portal-pending="Selecionando cloudflared…">
        <?php $cloudflareForm('use_binary', $cloudflareRevision); ?>
        <input type="hidden" name="confirm" value="1">
        <div class="form-fields">
            <label class="cloudflare-field">
                <span>Versões disponíveis</span>
                <select name="path" required<?= $versionOptions === [] ? ' disabled' : '' ?>>
                    <option value="" selected disabled><?= $escape($selectionHint) ?></option>
                    <?php foreach ($versionOptions as $candidate) : ?>
                        <?php
                        $description = array_filter([
                            $candidate['version'],
                            $binarySourceLabel($candidate['source'] ?? ''),
                            !empty($candidate['active']) ? 'Em uso' : '',
                            !empty($candidate['previous']) ? 'Versão anterior' : '',
                            ($candidate['source'] ?? '') === 'managed' && ($candidate['verified'] ?? null) === false
                                ? 'SHA-256 conferido ao selecionar' : '',
                            $candidate['executable'],
                        ]);
                        ?>
                        <option value="<?= $escape($candidate['executable']) ?>"<?= !empty($candidate['active']) || $candidate['executable'] === $activeBinary ? ' data-cloudflare-binary-active' : '' ?><?= isset($selectable[$candidate['executable']]) ? '' : ' disabled' ?>><?= $escape(implode(' · ', $description)) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button secondary-button" id="cloudflare-discover-binary-trigger" type="submit"
                    form="cloudflare-discover-binary">Localizar e verificar</button>
            <button class="primary-button" id="cloudflare-select-binary-trigger" type="button" data-cloudflare-binary-confirmation-open="cloudflare-use-binary-confirmation"
                    aria-haspopup="dialog" aria-controls="cloudflare-use-binary-confirmation"<?= $canChangeBinary && $selectable !== [] ? '' : ' disabled' ?>>Usar executável</button>
        </footer>
    </form>
    <?php $cloudflareOperations('executavel', ['use_binary' => 'Selecionando cloudflared…']); ?>
    <details class="cloudflare-record" id="cloudflare-manual-binary"<?= empty($binaryInspection['path']) ? '' : ' open' ?>>
        <summary>Informar caminho manualmente</summary>
        <form class="cloudflare-action-form" id="cloudflare-inspect-manual-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Verificando executável…">
            <?php $cloudflareForm('inspect_binary', $cloudflareRevision); ?>
            <div class="form-fields">
                <label class="cloudflare-field">
                    <span>Pasta ou executável</span>
                    <input name="path" placeholder="Informe um caminho absoluto" required maxlength="4096" autocomplete="off" spellcheck="false">
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button secondary-button" type="submit">Verificar caminho</button>
            </footer>
        </form>
    </details>
    <?php if ($binaryErrors !== []) : ?>
        <ul class="cloudflare-help">
            <?php foreach ($binaryErrors as $error) : ?>
                <li><?= $escape($error['executable']) ?> · <?= $escape($error['message']) ?></li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
    <?php
    $inspectionAction = 'cloudflare:inspect_binary';
    if ($binaryInspection !== null && $selectable === []) {
        renderPortalMessage('warning', 'Nenhum executável disponível para seleção.', 'cloudflare-binary-none', $inspectionAction);
    }
    if (!empty($binaryInspection['latest_error'])) {
        renderPortalMessage('warning', $binaryInspection['latest_error'], 'cloudflare-binary-release', $inspectionAction);
    }
    $renderBinaryConfirmation(
        'cloudflare-use-binary-confirmation', 'cloudflare-select-binary',
        'Selecionar executável', 'Confirmar seleção', 'Ativar o executável selecionado.', true,
    );
}, classes: 'cloudflare-panel', headingId: 'cloudflare-binary-selection-title', fragment: true); ?>
<?php endif; ?>

<?php if ($wantBinaryFragment('install')) : ?>
<?php $renderContentPanel('cloudflare-executable-install', 'file', 'Instalação gerenciada', static function () use (
    $binaryUrl, $escape, $cloudflareForm, $cloudflareRevision, $installDirectory,
    $binaryInspection, $canChangeBinary, $managedInstalled, $managedUninstallBlocked, $cloudflareOperations,
    $renderBinaryConfirmation
): void { ?>
    <div class="cloudflare-action-form">
        <div class="form-fields">
            <?php if ($installDirectory !== '') : ?>
                <div>
                    <p class="cloudflare-help">Diretório da instalação gerenciada</p>
                    <p class="cloudflare-binary-path"><?= $escape($installDirectory) ?></p>
                </div>
            <?php endif; ?>
            <?php if (!empty($binaryInspection['latest_version'])) : ?>
                <p class="cloudflare-help">Versão oficial <?= $escape($binaryInspection['latest_version']) ?></p>
            <?php endif; ?>
            <?php if ($managedInstalled && $managedUninstallBlocked) : ?>
                <p class="cloudflare-help">Pare os conectores que usam a instalação gerenciada para desinstalar.</p>
            <?php endif; ?>
        </div>
        <footer class="form-footer">
            <?php if ($managedInstalled) : ?>
                <button class="primary-button danger-button" id="cloudflare-uninstall-binary-trigger" type="button" form="cloudflare-uninstall-binary"
                        data-cloudflare-binary-confirmation-open="cloudflare-uninstall-binary-confirmation" aria-haspopup="dialog"
                        aria-controls="cloudflare-uninstall-binary-confirmation"<?= $canChangeBinary && !$managedUninstallBlocked ? '' : ' disabled' ?>>Desinstalar</button>
            <?php else : ?>
                <button class="primary-button" id="cloudflare-install-binary-trigger" type="button" form="cloudflare-install-binary"
                        data-cloudflare-binary-confirmation-open="cloudflare-install-binary-confirmation"
                        aria-haspopup="dialog" aria-controls="cloudflare-install-binary-confirmation"<?= $canChangeBinary ? '' : ' disabled' ?>>Instalar versão oficial</button>
            <?php endif; ?>
        </footer>
    </div>
    <?php if ($managedInstalled) : ?>
        <form id="cloudflare-uninstall-binary" method="post" action="<?= $escape($binaryUrl) ?>" hidden data-portal-form
              data-cloudflare-binary-confirmation="cloudflare-uninstall-binary-confirmation" data-portal-pending="Desinstalando cloudflared…">
            <?php $cloudflareForm('uninstall_binary', $cloudflareRevision); ?>
            <input type="hidden" name="confirm" value="1">
        </form>
        <?php $renderBinaryConfirmation(
            'cloudflare-uninstall-binary-confirmation', 'cloudflare-uninstall-binary',
            'Desinstalar cloudflared', 'Desinstalar', 'Remover os executáveis instalados pelo Onmyōji nesta instância.',
            destructive: true,
        ); ?>
    <?php else : ?>
        <form id="cloudflare-install-binary" method="post" action="<?= $escape($binaryUrl) ?>" hidden data-portal-form
              data-cloudflare-binary-confirmation="cloudflare-install-binary-confirmation" data-portal-pending="Instalando cloudflared…">
            <?php $cloudflareForm('install_binary', $cloudflareRevision); ?>
            <input type="hidden" name="confirm" value="1">
        </form>
        <?php $renderBinaryConfirmation(
            'cloudflare-install-binary-confirmation', 'cloudflare-install-binary',
            'Instalar cloudflared', 'Confirmar instalação', 'Baixar e ativar a versão estável oficial.',
        ); ?>
    <?php endif; ?>
    <?php $cloudflareOperations('executavel', ['install_binary' => 'Instalando cloudflared…', 'uninstall_binary' => 'Desinstalando cloudflared…']); ?>
<?php }, classes: 'cloudflare-panel', headingId: 'cloudflare-binary-install-title', fragment: true); ?>
<?php endif; ?>

<?php if ($wantBinaryFragment('diagnostic')) : ?>
<?php $standaloneDialog = ($cloudflareFragments ?? null) === null; ?>
<?php if ($standaloneDialog) : ?>
<dialog class="cloudflare-dialog" id="cloudflare-executable-dialog" data-portal-dialog aria-labelledby="cloudflare-executable-diagnostic-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="cloudflare-executable-diagnostic-title">Diagnóstico do executável</h2>
    </header>
    <div class="portal-dialog-body">
<?php endif; ?>
        <div id="cloudflare-executable-diagnostic" data-portal-fragment="cloudflare-executable-diagnostic" aria-live="polite">
            <?php if ($binaryDiagnostic !== []) : ?>
                <dl class="cloudflare-diagnostic-checks">
                    <?php foreach ($binaryDiagnostic as $check) : ?>
                        <div class="cloudflare-diagnostic-check">
                            <dt>
                                <span><?= $escape($check['label']) ?></span>
                                <span class="cloudflare-diagnostic-state" data-check-state="<?= $escape($check['state']) ?>"><?= $escape($cloudflareStateLabel($check['state'])) ?></span>
                            </dt>
                            <dd>
                                <span><?= $escape($check['detail']) ?></span>
                                <?php if (!empty($check['action'])) : ?>
                                    <span class="cloudflare-help"><?= $escape($check['action']) ?></span>
                                <?php endif; ?>
                            </dd>
                        </div>
                    <?php endforeach; ?>
                </dl>
            <?php endif; ?>
        </div>
<?php if ($standaloneDialog) : ?>
    </div>
    <footer class="form-footer">
        <form method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Executando diagnóstico…">
            <?php $cloudflareForm('diagnose_executable', $cloudflareRevision); ?>
            <button class="primary-button secondary-button" type="submit">Reexecutar</button>
        </form>
        <form method="dialog">
            <button class="primary-button" type="submit" data-portal-close-dialog autofocus>Fechar</button>
        </form>
    </footer>
</dialog>
<?php endif; ?>
<?php endif; ?>
