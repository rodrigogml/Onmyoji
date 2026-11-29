<?php

declare(strict_types=1);

$settings = $cloudflareState['settings'] ?? [];
$binaryInspection = $cloudflareResults['inspect_binary'] ?? null;
$candidates = $binaryInspection['candidates'] ?? [];
$verified = array_filter($candidates, static fn (array $candidate): bool => ($candidate['verified'] ?? false) === true);
$binaryDiagnostic = $cloudflareResults['diagnose_executable']['checks'] ?? [];
$binaryUrl = $cloudflareUrl('executavel');
$installDirectory = $cloudflareState['install_directory'] ?? '';
$executable = $cloudflareState['active_binary'] ?? $settings['cloudflared_executable'] ?? '';
$binaryAvailable = ($cloudflareState['tunnel']['cloudflared_available'] ?? false) === true;
if ($binaryAvailable && ($cloudflareState['inspection_path'] ?? '') !== '') {
    $executable = $cloudflareState['inspection_path'];
}
$selectedCandidate = array_column($verified, 'version', 'executable')[$executable] ?? '';
$runningConnectors = array_column(array_filter(
    $cloudflareState['management']['tunnels'] ?? [],
    static fn (array $tunnel): bool => ($tunnel['running'] ?? false) === true,
), 'name');
$hasBinaryConfig = $cloudflareRevision !== '';
$renderBinaryDiagnostic = static function () use ($binaryDiagnostic, $cloudflareStateLabel, $escape): void {
    if ($binaryDiagnostic === []) : ?>
        <p class="cloudflare-help">O diagnóstico verifica a instalação, a versão, a plataforma e o acesso à pasta gerenciada.</p>
    <?php else : ?>
        <dl class="detail-list">
            <?php foreach ($binaryDiagnostic as $check) : ?>
                <div class="detail-row">
                    <dt><?= $escape($check['label']) ?></dt>
                    <dd>
                        <?= $escape($cloudflareStateLabel($check['state'])) ?> · <?= $escape($check['detail']) ?>
                        <?php if (!empty($check['action'])) : ?>
                            <br><span class="cloudflare-help"><?= $escape($check['action']) ?></span>
                        <?php endif; ?>
                    </dd>
                </div>
            <?php endforeach; ?>
        </dl>
    <?php endif;
};
?>
<section class="panel cloudflare-panel" aria-labelledby="cloudflare-binary-title">
    <header class="panel-header">
        <?= $icon('terminal') ?>
        <h2 id="cloudflare-binary-title">Instalação atual</h2>
    </header>
    <?php
    $binaryRows = ['Executável' => $executable !== '' ? basename(str_replace('\\', '/', $executable)) : 'A selecionar'];
    if ($executable !== '') {
        $binaryRows['Caminho'] = $executable;
    }
    $version = ($settings['managed_version'] ?? '') ?: ($cloudflareState['active_binary_version'] ?? $selectedCandidate);
    if ($version !== '') {
        $binaryRows['Versão confirmada'] = $version;
    }
    $binaryRows['Instalação'] = !empty($settings['managed_version'])
        ? 'Gerenciada pelo Onmyōji'
        : ($binaryAvailable ? 'Sistema' : 'A configurar');
    if (!empty($binaryInspection['latest_version'])) {
        $binaryRows['Versão oficial estável'] = $binaryInspection['latest_version'];
    }
    $cloudflareDetails($binaryRows);
    ?>
    <form class="form-footer" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
        <?php $cloudflareForm('diagnose_executable', $cloudflareRevision); ?>
        <button class="primary-button cloudflare-secondary-button" id="cloudflare-run-executable-diagnostic" type="submit" data-portal-open-dialog="cloudflare-executable-dialog">Executar diagnóstico</button>
    </form>
</section>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-binary-discovery-title">
    <header class="panel-header">
        <?= $icon('sliders') ?>
        <h2 id="cloudflare-binary-discovery-title">Selecionar executável</h2>
    </header>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
        <?php $cloudflareForm('inspect_binary', $cloudflareRevision); ?>
        <div class="form-fields">
            <label class="cloudflare-field">
                <span>Pasta ou executável existente</span>
                <input name="path" value="<?= $escape($binaryInspection['path'] ?? '') ?>" placeholder="<?= $escape($cloudflareState['inspection_path'] ?? '') ?>"
                       aria-describedby="cloudflare-binary-help" maxlength="4096" autocomplete="off" spellcheck="false">
            </label>
            <p class="cloudflare-help" id="cloudflare-binary-help">Informe um caminho absoluto ou deixe o campo vazio para pesquisar as instalações conhecidas.</p>
        </div>
        <footer class="form-footer">
            <button class="primary-button cloudflare-secondary-button" type="submit">Verificar executável</button>
        </footer>
    </form>

    <?php if ($binaryInspection !== null) : ?>
        <?php if ($candidates === [] || count($verified) !== count($candidates) || !empty($binaryInspection['latest_error']) || !empty($binaryInspection['errors'])) : ?>
            <div class="cloudflare-block" role="status">
                <?php if ($candidates === []) : ?>
                    <p class="cloudflare-help">Nenhum executável encontrado. Confira o caminho informado ou instale a versão oficial.</p>
                <?php endif; ?>
                <?php foreach (array_diff_key($candidates, $verified) as $candidate) : ?>
                    <p class="cloudflare-help"><?= $escape($candidate['executable']) ?> · Validação pendente.</p>
                <?php endforeach; ?>
                <?php foreach ($binaryInspection['errors'] ?? [] as $error) : ?>
                    <p class="cloudflare-help"><?= $escape($error['executable']) ?> · <?= $escape($error['message']) ?></p>
                <?php endforeach; ?>
                <?php if (!empty($binaryInspection['latest_error'])) : ?>
                    <p class="cloudflare-help"><?= $escape($binaryInspection['latest_error']) ?></p>
                <?php endif; ?>
            </div>
        <?php endif; ?>
        <?php if ($verified !== []) : ?>
            <form class="cloudflare-action-form" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
                <?php $cloudflareForm('use_binary', $cloudflareRevision); ?>
                <div class="form-fields">
                    <fieldset class="cloudflare-candidates">
                        <legend>Executáveis verificados</legend>
                        <?php foreach ($verified as $candidate) : ?>
                            <label class="cloudflare-candidate">
                                <input type="radio" name="path" value="<?= $escape($candidate['executable']) ?>" required<?= count($verified) === 1 ? ' checked' : '' ?>>
                                <span><?= $escape($candidate['executable']) ?><small>Versão <?= $escape($candidate['version']) ?></small></span>
                            </label>
                        <?php endforeach; ?>
                    </fieldset>
                    <label class="cloudflare-confirmation">
                        <input type="checkbox" name="confirm" value="1" required>
                        <span>Autorizo usar o executável selecionado.</span>
                    </label>
                </div>
                <footer class="form-footer">
                    <button class="primary-button" type="submit"<?= $hasBinaryConfig ? '' : ' disabled' ?>>Usar executável selecionado</button>
                </footer>
            </form>
        <?php endif; ?>
    <?php endif; ?>
</section>

<section class="panel cloudflare-panel" aria-labelledby="cloudflare-binary-install-title">
    <header class="panel-header">
        <?= $icon('file') ?>
        <h2 id="cloudflare-binary-install-title">Instalação gerenciada</h2>
    </header>
    <form class="cloudflare-action-form" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
        <?php $cloudflareForm('install_binary', $cloudflareRevision); ?>
        <div class="form-fields">
            <?php if ($installDirectory !== '') : ?>
                <p class="cloudflare-help">Pasta da instância · <?= $escape($installDirectory) ?></p>
            <?php endif; ?>
            <?php if ($runningConnectors !== []) : ?>
                <p class="cloudflare-help">Os conectores externos <?= $escape(implode(', ', $runningConnectors)) ?> adotam a nova versão ao reiniciar.</p>
            <?php endif; ?>
            <?php if (($cloudflareState['tunnel']['running'] ?? false) === true) : ?>
                <p class="cloudflare-help">A troca do executável reinicia o conector da publicação integrada.</p>
            <?php endif; ?>
            <label class="cloudflare-confirmation">
                <input type="checkbox" name="confirm" value="1" required>
                <span>Autorizo baixar e usar a versão estável oficial.</span>
            </label>
        </div>
        <footer class="form-footer">
            <button class="primary-button" type="submit"<?= $hasBinaryConfig ? '' : ' disabled' ?>><?= ($binaryInspection['update_available'] ?? false) ? 'Instalar atualização' : 'Instalar versão oficial' ?></button>
        </footer>
    </form>
    <?php if (!empty($settings['previous_executable'])) : ?>
        <form class="cloudflare-action-form" method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
            <?php $cloudflareForm('rollback_binary', $cloudflareRevision); ?>
            <div class="form-fields">
                <label class="cloudflare-confirmation">
                    <input type="checkbox" name="confirm" value="1" required>
                    <span>Voltar para <?= $escape($settings['previous_executable']) ?>.</span>
                </label>
            </div>
            <footer class="form-footer">
                <button class="primary-button cloudflare-secondary-button" type="submit"<?= $hasBinaryConfig ? '' : ' disabled' ?>>Restaurar executável anterior</button>
            </footer>
        </form>
    <?php endif; ?>
</section>

<?php $cloudflareOperations('executavel', [
    'install_binary' => 'Instalar executável',
    'rollback_binary' => 'Restaurar executável',
    'use_binary' => 'Usar executável existente',
]); ?>

<dialog class="cloudflare-dialog" id="cloudflare-executable-dialog" aria-labelledby="cloudflare-executable-diagnostic-title">
    <header class="panel-header">
        <?= $icon('activity') ?>
        <h2 id="cloudflare-executable-diagnostic-title">Diagnóstico do executável</h2>
    </header>
    <div class="cloudflare-block" id="cloudflare-executable-diagnostic" data-portal-fragment="cloudflare-executable-diagnostic" aria-live="polite">
        <?php $renderBinaryDiagnostic(); ?>
    </div>
    <footer class="form-footer">
        <form method="post" action="<?= $escape($binaryUrl) ?>" data-portal-form>
            <?php $cloudflareForm('diagnose_executable', $cloudflareRevision); ?>
            <button class="primary-button cloudflare-secondary-button" type="submit">Tentar novamente</button>
        </form>
        <form method="dialog">
            <button class="primary-button" type="submit" data-portal-close-dialog autofocus>Fechar</button>
        </form>
    </footer>
</dialog>
<?php if ($binaryDiagnostic !== []) : ?>
    <noscript>
        <section class="panel cloudflare-panel" aria-labelledby="cloudflare-diagnostic-fallback-title">
            <header class="panel-header">
                <?= $icon('activity') ?>
                <h2 id="cloudflare-diagnostic-fallback-title">Diagnóstico do executável</h2>
            </header>
            <?php $renderBinaryDiagnostic(); ?>
        </section>
    </noscript>
<?php endif; ?>
