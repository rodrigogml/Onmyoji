<?php

declare(strict_types=1);

$settings = $cloudflareState['settings'] ?? [];
$binaryUrl = $cloudflareUrl('executavel');
$binaryInspection = $cloudflareResults['inspect_binary'] ?? null;
$binaryDiagnostic = $cloudflareResults['diagnose_executable']['checks'] ?? [];
$candidateMap = array_replace(
    array_column($binaryInspection['candidates'] ?? [], null, 'executable'),
    array_column($cloudflareState['binary_candidates'] ?? [], null, 'executable'),
);
$candidates = array_values($candidateMap);
$selectable = array_filter($candidates, static fn (array $candidate): bool => ($candidate['selectable'] ?? $candidate['verified'] ?? false) === true);
$installDirectory = $cloudflareState['install_directory'] ?? '';
$binaryAvailable = ($cloudflareState['active_binary_available'] ?? $cloudflareState['tunnel']['cloudflared_available'] ?? false) === true;
$activeBinary = $cloudflareState['active_binary'] ?? ($binaryAvailable ? ($cloudflareState['inspection_path'] ?? '') : '');
$activeBinary = $activeBinary ?: ($settings['cloudflared_executable'] ?? '');
$selectedCandidate = array_column($candidates, null, 'executable')[$activeBinary] ?? [];
$activeVersion = ($cloudflareState['active_binary_version'] ?? '') ?: (($settings['managed_version'] ?? '') ?: ($selectedCandidate['version'] ?? ''));
$binarySource = ($cloudflareState['active_binary_source'] ?? '') ?: match (true) {
    !empty($settings['managed_version']) => 'managed',
    $binaryAvailable => 'system',
    default => '',
};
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
$selectionOperation = $cloudflareResults['use_binary'] ?? [];
$installationOperation = $cloudflareResults['install_binary'] ?? [];
$binaryBusy = in_array($selectionOperation['state'] ?? '', ['queued', 'running'], true)
    || in_array($installationOperation['state'] ?? '', ['queued', 'running'], true);
$canChangeBinary = $cloudflareRevision !== '' && !$binaryBusy;
$wantBinaryFragment = static fn (string $name): bool => ($cloudflareFragments ?? null) === null
    || in_array('cloudflare-executable-' . $name, $cloudflareFragments, true);

$renderBinaryOperation = static function (string $action, array $operation, string $title) use (
    $binaryUrl, $cloudflareRevision, $cloudflareForm, $cloudflareNotify, $cloudflareFragments, $escape
): void {
    $active = in_array($operation['state'] ?? '', ['queued', 'running'], true);
    $key = 'cloudflare:' . $action;
    if ($cloudflareFragments === null) {
        if (!empty($operation['error'])) {
            $cloudflareNotify('error', $operation['error'], $key);
        } elseif ($active) {
            $cloudflareNotify('pending', $operation['progress'] ?? $title . ' em andamento.', $key);
        }
    }
    ?>
    <?php if ($active) : ?>
        <form method="post" action="<?= $escape($binaryUrl) ?>" hidden data-portal-form data-portal-poll
              data-portal-notification-key="<?= $escape($key) ?>" data-portal-pending="Consultando andamento…">
            <?php $cloudflareForm('operation_status', $cloudflareRevision); ?>
            <input type="hidden" name="operation_id" value="<?= $escape($operation['operation_id']) ?>">
        </form>
    <?php endif;
};
?>
<?php if ($wantBinaryFragment('current')) : ?>
<section class="panel cloudflare-panel cloudflare-binary-current" id="cloudflare-executable-current"
         data-portal-fragment="cloudflare-executable-current" aria-labelledby="cloudflare-binary-title">
    <header class="panel-header cloudflare-binary-heading">
        <?= $icon('terminal') ?>
        <h2 id="cloudflare-binary-title">Instalação atual</h2>
        <form method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Executando diagnóstico…">
            <?php $cloudflareForm('diagnose_executable', $cloudflareRevision); ?>
            <button class="primary-button cloudflare-secondary-button" id="cloudflare-run-executable-diagnostic" type="submit"
                    data-portal-open-dialog="cloudflare-executable-dialog">Executar diagnóstico</button>
        </form>
    </header>
    <?php
    $binaryRows = ['Executável' => $binaryAvailable && $activeBinary !== ''
        ? basename(str_replace('\\', '/', $activeBinary))
        : 'Não localizado'];
    if ($activeVersion !== '') {
        $binaryRows['Versão'] = $activeVersion;
    }
    if ($binarySource !== '') {
        $binaryRows['Origem'] = $binarySourceLabel($binarySource);
    }
    if ($activeBinary !== '' && ($binaryAvailable || $activeBinary !== 'cloudflared')) {
        $binaryRows['Caminho'] = $activeBinary;
    }
    $cloudflareDetails($binaryRows);
    ?>
</section>
<?php endif; ?>

<?php if ($wantBinaryFragment('selection')) : ?>
<section class="panel cloudflare-panel" id="cloudflare-executable-selection" data-portal-fragment="cloudflare-executable-selection"
         aria-labelledby="cloudflare-binary-selection-title">
    <header class="panel-header">
        <?= $icon('sliders') ?>
        <h2 id="cloudflare-binary-selection-title">Selecionar executável</h2>
    </header>
    <div class="cloudflare-block cloudflare-binary-block">
        <form id="cloudflare-select-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Selecionando cloudflared…">
            <?php $cloudflareForm('use_binary', $cloudflareRevision); ?>
            <input type="hidden" name="confirm" value="1">
            <label class="cloudflare-field">
                <span>Versões disponíveis</span>
                <select name="path" required<?= $selectable === [] ? ' disabled' : '' ?>>
                    <option value="" selected disabled><?= $selectable === [] ? 'Localize os executáveis primeiro' : 'Selecione uma versão' ?></option>
                    <?php foreach ($selectable as $candidate) : ?>
                        <?php
                        $description = array_filter([
                            $candidate['version'] ?? 'Versão a verificar',
                            $binarySourceLabel($candidate['source'] ?? ''),
                            !empty($candidate['active']) ? 'Em uso' : '',
                            !empty($candidate['previous']) ? 'Versão anterior' : '',
                            $candidate['executable'],
                        ]);
                        ?>
                        <option value="<?= $escape($candidate['executable']) ?>"><?= $escape(implode(' · ', $description)) ?></option>
                    <?php endforeach; ?>
                </select>
            </label>
            <div class="cloudflare-binary-actions">
                <button class="primary-button" type="submit"<?= $canChangeBinary && $selectable !== [] ? '' : ' disabled' ?>>Usar executável</button>
            </div>
        </form>
        <form id="cloudflare-discover-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
              data-portal-pending="Localizando executáveis…">
            <?php $cloudflareForm('inspect_binary', $cloudflareRevision); ?>
            <button class="primary-button cloudflare-secondary-button" type="submit">Localizar automaticamente</button>
        </form>
        <?php $renderBinaryOperation('use_binary', $selectionOperation, 'seleção do executável'); ?>
    </div>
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
                <button class="primary-button cloudflare-secondary-button" type="submit">Verificar caminho</button>
            </footer>
        </form>
    </details>
    <?php
    $inspectionAction = 'cloudflare:inspect_binary';
    if ($binaryInspection !== null && $selectable === []) {
        $cloudflareNotify('warning', 'Nenhum executável disponível para seleção.', 'cloudflare-binary-none', $inspectionAction);
    }
    foreach ($binaryInspection['errors'] ?? [] as $error) {
        $message = $error['executable'] . ' · ' . $error['message'];
        $cloudflareNotify('warning', $message, 'cloudflare-binary-' . hash('sha256', $message), $inspectionAction);
    }
    if (!empty($binaryInspection['latest_error'])) {
        $cloudflareNotify('warning', $binaryInspection['latest_error'], 'cloudflare-binary-release', $inspectionAction);
    }
    ?>
</section>
<?php endif; ?>

<?php if ($wantBinaryFragment('install')) : ?>
<section class="panel cloudflare-panel" id="cloudflare-executable-install" data-portal-fragment="cloudflare-executable-install"
         aria-labelledby="cloudflare-binary-install-title">
    <header class="panel-header">
        <?= $icon('file') ?>
        <h2 id="cloudflare-binary-install-title">Instalação gerenciada</h2>
    </header>
    <form class="cloudflare-action-form" id="cloudflare-install-binary" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form
          data-portal-pending="Instalando cloudflared…">
        <?php $cloudflareForm('install_binary', $cloudflareRevision); ?>
        <div class="form-fields">
            <?php if ($installDirectory !== '') : ?>
                <div>
                    <p class="cloudflare-help">Pasta da instância</p>
                    <p class="cloudflare-binary-path"><?= $escape($installDirectory) ?></p>
                </div>
            <?php endif; ?>
            <?php if (!empty($binaryInspection['latest_version'])) : ?>
                <p class="cloudflare-help">Versão oficial <?= $escape($binaryInspection['latest_version']) ?></p>
            <?php endif; ?>
            <?php
            if ($runningConnectors !== []) {
                $cloudflareNotify('warning', 'Os conectores ' . implode(', ', $runningConnectors) . ' adotam a nova versão ao reiniciar.', 'cloudflare-binary-running-connectors');
            }
            if (($cloudflareState['tunnel']['running'] ?? false) === true) {
                $cloudflareNotify('warning', 'A troca do executável reinicia o conector da publicação integrada.', 'cloudflare-binary-integrated-restart');
            }
            ?>
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo baixar e usar a versão estável oficial.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $canChangeBinary ? '' : ' disabled' ?>><?= ($binaryInspection['update_available'] ?? false) ? 'Instalar atualização' : 'Instalar versão oficial' ?></button>
        </footer>
    </form>
    <?php $renderBinaryOperation('install_binary', $installationOperation, 'instalação do executável'); ?>
</section>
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
            <button class="primary-button cloudflare-secondary-button" type="submit">Reexecutar</button>
        </form>
        <form method="dialog">
            <button class="primary-button" type="submit" data-portal-close-dialog autofocus>Fechar</button>
        </form>
    </footer>
</dialog>
<?php endif; ?>
<?php endif; ?>
