<?php

declare(strict_types=1);

require_once __DIR__ . '/notifications.php';

$escape = static fn (mixed $value): string => htmlspecialchars((string) ($value ?? ''), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
$labels = initialSetupLabels();
$label = static fn (string $value): string => $labels[$value] ?? $value;
$identity = $inspect['identity'] ?? '';
$workspace = $inspect['workspace'] ?? '';
$python = $inspect['python'] ?? [];
$codex = $inspect['codex'] ?? [];
$codexInstallSupported = $inspect['codex_install_supported'] ?? true;
$models = $catalog['models'] ?? [];
$jobStatus = $job['status'] ?? '';
$activeJob = initialSetupJobActive($jobStatus);
$awaitingAuthorization = $jobStatus === 'awaiting_authorization';
$selectedCodex = initialSetupRecord($codex, $choices['codex_id'] ?? '');
$selectedModel = initialSetupRecord($models, $choices['model'] ?? '');
$actionNames = [
    'environment' => 'Ambiente',
    'model' => 'Modelo',
    'settings' => 'Permissões',
    'review' => 'Revisão',
];
$activeStep = array_search($step, array_keys($actionNames), true);
$title = match (true) {
    $outcome === 'console' => 'Continue no console',
    $outcome === 'cancelled' => 'Configuração pausada',
    $accountRequired => 'Acesso administrativo',
    $status === 'installed' => 'Instância configurada',
    $status === 'terminal_required' => 'Etapa necessária no console',
    default => 'Configure seu Shikigami',
};
$hidden = static function () use ($escape, $csrf, $turn): void {
    ?>
    <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
    <input type="hidden" name="turn" value="<?= $escape($turn) ?>">
    <?php
};
$options = static function (array $values, string $selected) use ($escape, $label): void {
    foreach ($values as $value) :
        ?>
        <option value="<?= $escape($value) ?>"<?= $value === $selected ? ' selected' : '' ?>><?= $escape($label($value)) ?></option>
        <?php
    endforeach;
};
?>
<!doctype html>
<html lang="pt-BR">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="dark">
    <meta name="theme-color" content="#0b101c">
    <title><?= $escape($identity !== '' ? $identity : 'Onmyōji') ?></title>
    <link rel="icon" type="image/png" href="/setup.php?logo=1">
    <link rel="stylesheet" href="/assets/app.css">
    <link rel="stylesheet" href="/assets/setup.css">
    <link rel="stylesheet" href="/assets/portal-notifications.css">
    <script type="module" src="/assets/setup.js"></script>
</head>
<body>
<a class="skip-link" href="#main-content">Ir para o conteúdo</a>
<header class="topbar setup-header">
    <div class="brand">
        <img src="/setup.php?logo=1" width="40" height="40" alt="">
        <span>Onmyōji</span>
    </div>
    <span class="header-version">Configuração inicial</span>
</header>
<main id="main-content" class="setup-main" tabindex="-1">
    <h1><?= $escape($title) ?></h1>
    <?php if (!$accountRequired && in_array($status, ['pending', 'installed'], true) && $outcome === '') : ?>
        <dl class="setup-instance">
            <div><dt>Shikigami</dt><dd><?= $escape($identity) ?></dd></div>
            <div><dt>Workspace</dt><dd><?= $escape($workspace) ?></dd></div>
        </dl>
    <?php endif; ?>
    <?php if (!$accountRequired && $status === 'pending' && $outcome === '') : ?>
        <ol class="setup-steps" aria-label="Etapas da configuração">
            <?php foreach (array_values($actionNames) as $index => $name) : ?>
                <li<?= $index === $activeStep ? ' aria-current="step"' : '' ?><?= $index < $activeStep ? ' class="setup-step-done"' : '' ?>>
                    <?= $escape($name) ?>
                </li>
            <?php endforeach; ?>
        </ol>
    <?php endif; ?>
    <?php renderPortalMessage('error', $message, 'setup:form'); ?>
    <section class="setup-card" aria-labelledby="step-title">
        <?php if ($outcome !== '') : ?>
            <?php if ($outcome === 'installed') : ?>
                <h2 id="step-title">Assistente encerrado</h2>
                <p>Na pasta da instância, execute <code>python -B webui/start.py</code> para abrir o painel e entre com a conta administrativa.</p>
            <?php elseif ($outcome === 'console') : ?>
                <h2 id="step-title">Assistente web encerrado</h2>
                <p>O console está deprecado e serve apenas para concluir a instalação. Depois, administre a instância no painel Web.</p>
            <?php else : ?>
                <h2 id="step-title">Instância criada</h2>
                <p>Volte ao terminal para ver o comando de retomada da configuração desta instância.</p>
            <?php endif; ?>
        <?php elseif ($accountRequired) : ?>
            <?php if ($accountUnavailable) : ?>
                <h2 id="step-title">Configuração da conta</h2>
                <?php renderPortalMessage('error', 'Conta administrativa indisponível. Revise as permissões e a configuração local antes de continuar.', 'setup:account'); ?>
                <a class="setup-button" href="/setup.php">Verificar novamente</a>
            <?php else : ?>
                <h2 id="step-title">Crie a conta do painel</h2>
                <p>Use estas credenciais para entrar no painel da instância depois do setup.</p>
                <form method="post" action="/setup.php">
                    <?php $hidden(); ?>
                    <div class="setup-field">
                        <label for="account-username">Usuário</label>
                        <input id="account-username" name="username" type="text" autocomplete="username"
                            autocapitalize="none" spellcheck="false" maxlength="64" aria-describedby="username-hint" required>
                        <p class="setup-hint" id="username-hint">Comece com uma letra sem acento ou um número. Você pode usar ponto, sublinhado e hífen.</p>
                    </div>
                    <div class="setup-field">
                        <label for="account-password">Senha</label>
                        <input id="account-password" name="password" type="password" autocomplete="new-password"
                            minlength="12" maxlength="256" aria-describedby="password-hint" required>
                        <p class="setup-hint" id="password-hint">Use de 12 a 128 caracteres.</p>
                    </div>
                    <div class="setup-field">
                        <label for="account-confirmation">Confirme a senha</label>
                        <input id="account-confirmation" name="password_confirmation" type="password" autocomplete="new-password"
                            minlength="12" maxlength="256" required>
                    </div>
                    <div class="setup-actions">
                        <button class="setup-button setup-primary" type="submit" name="action" value="create_account">Criar conta</button>
                    </div>
                </form>
            <?php endif; ?>
        <?php elseif ($status === 'installed') : ?>
            <h2 id="step-title">Configuração concluída</h2>
            <p>Na pasta da instância, execute <code>python -B webui/start.py</code> para abrir o painel. Entre com a conta administrativa do Shikigami.</p>
            <form method="post" action="/setup.php" class="setup-actions">
                <?php $hidden(); ?>
                <button class="setup-button setup-primary" type="submit" name="action" value="finish">Encerrar o assistente</button>
            </form>
        <?php elseif ($status === 'terminal_required' || $status === '') : ?>
            <h2 id="step-title">Estado da instância</h2>
            <?php if ($message === '') : ?>
                <?php renderPortalMessage($status === 'terminal_required' ? 'warning' : 'error', $inspect['message'] ?? 'O assistente não conseguiu confirmar se a instância está pronta para configuração.', 'setup:inspect'); ?>
            <?php endif; ?>
            <form method="post" action="/setup.php" class="setup-actions">
                <?php $hidden(); ?>
                <button class="setup-button" type="submit" name="action" value="refresh">Verificar novamente</button>
            </form>
        <?php elseif ($step === 'environment') : ?>
            <h2 id="step-title">Ambiente de execução</h2>
            <p>Este assistente usa a conta que abriu o bootstrap. Para escolher uma conta Linux dedicada, continue no console.</p>
            <?php
            if ($job !== null && $announceJob) {
                $jobKind = match ($jobStatus) {
                    'succeeded' => 'success',
                    'cancelled' => 'info',
                    'failed', 'expired' => 'error',
                    default => 'error',
                };
                renderPortalMessage($jobKind, $job['message'], 'setup:job');
            }
            ?>
            <?php if ($activeJob) : ?>
                <section class="setup-job" aria-labelledby="job-title" data-setup-job>
                    <h3 id="job-title"><?= $job['kind'] === 'install' ? 'Instalação do Codex CLI' : 'Login no Codex' ?></h3>
                    <p class="setup-progress" role="status" aria-atomic="true" data-job-message<?= $jobStatus === 'running' ? ' data-setup-working' : '' ?>><?= $escape($job['message']) ?></p>
                    <div class="setup-device" data-device<?= $awaitingAuthorization ? '' : ' hidden' ?>>
                        <p>Abra a página da OpenAI e informe o código temporário abaixo.</p>
                        <p class="setup-device-actions">
                            <code data-device-code aria-label="Código de autorização"><?= $escape($job['code'] ?? '') ?></code>
                            <a class="setup-button setup-primary" data-device-link
                                <?= $awaitingAuthorization ? 'href="' . $escape($job['url']) . '"' : '' ?>
                                target="_blank" rel="noopener noreferrer">Abrir autorização da OpenAI</a>
                        </p>
                    </div>
                    <p class="setup-progress setup-poll-error" role="status" aria-atomic="true" data-job-poll-error></p>
                    <form method="post" action="/setup.php" class="setup-actions">
                        <?php $hidden(); ?>
                        <button class="setup-button" type="submit" name="action" value="job_check">Verificar status</button>
                        <button class="setup-button" type="submit" name="action" value="job_cancel">Cancelar operação</button>
                    </form>
                </section>
            <?php endif; ?>
            <?php if (!$activeJob) : ?>
                <form method="post" action="/setup.php" data-progress="Consultando o login e os modelos do Codex. Isso pode levar até dois minutos.">
                    <?php $hidden(); ?>
                    <div class="setup-field">
                        <label for="python-mode">Runtime Python</label>
                        <div class="setup-hint" id="python-hint"><?= $escape($python['version'] ?? '') ?> · <?= $escape($python['executable'] ?? '') ?></div>
                        <select id="python-mode" name="python_mode" aria-describedby="python-hint" required>
                            <?php
                            if ($python['isolated_available'] ?? false) {
                                $options(['isolated', 'global'], $choices['python_mode'] ?? $python['mode'] ?? 'isolated');
                            } else {
                                $options(['global'], 'global');
                            }
                            ?>
                        </select>
                        <div class="setup-hint">O modo global pode atualizar bibliotecas compartilhadas com o sistema.</div>
                        <?php if (!($python['isolated_available'] ?? false)) : ?>
                            <p class="setup-hint">O módulo venv não está disponível neste Python. Use o console para reparar ou selecionar outro interpretador.</p>
                        <?php endif; ?>
                    </div>
                    <div class="setup-field">
                        <?php if ($codex === []) : ?>
                            <strong>Executável Codex CLI</strong>
                            <p class="setup-hint">Nenhum executável foi encontrado.</p>
                        <?php else : ?>
                            <label for="codex-id">Executável Codex CLI</label>
                            <select id="codex-id" name="codex_id" required>
                                <?php foreach ($codex as $record) : ?>
                                    <option value="<?= $escape($record['id']) ?>"<?= $record['id'] === ($choices['codex_id'] ?? '') ? ' selected' : '' ?>><?= $escape($record['label']) ?></option>
                                <?php endforeach; ?>
                            </select>
                            <div class="setup-hint">Se esta instância ainda precisar de autenticação, use Entrar no Codex.</div>
                        <?php endif; ?>
                        <?php if (!$codexInstallSupported) : ?>
                            <p class="setup-hint">A instalação do Codex CLI pelo navegador está indisponível nesta plataforma. Se precisar instalar, continue no console.</p>
                        <?php elseif ($codex !== []) : ?>
                            <p class="setup-hint">Se o executável atual não oferecer login por dispositivo, instale uma cópia do Codex CLI para esta instância.</p>
                        <?php endif; ?>
                    </div>
                    <div class="setup-actions">
                        <button class="setup-button" type="submit" name="action" value="refresh" formnovalidate>Verificar novamente</button>
                        <?php if ($codexInstallSupported) : ?>
                            <button class="setup-button<?= $codex === [] ? ' setup-primary' : '' ?>" type="submit" name="action" value="install_start">Instalar Codex CLI</button>
                        <?php endif; ?>
                        <?php if ($codex !== []) : ?>
                            <button class="setup-button" type="submit" name="action" value="login_start">Entrar no Codex</button>
                            <button class="setup-button setup-primary" type="submit" name="action" value="catalog">Consultar modelos</button>
                        <?php endif; ?>
                    </div>
                </form>
            <?php endif; ?>
        <?php elseif ($step === 'model') : ?>
            <h2 id="step-title">Modelo do Codex</h2>
            <p>Selecione um modelo disponível para a conta autenticada nesta instância.</p>
            <form method="post" action="/setup.php">
                <?php $hidden(); ?>
                <div class="setup-field">
                    <label for="model">Modelo</label>
                    <select id="model" name="model" required>
                        <?php foreach ($models as $model) : ?>
                            <option value="<?= $escape($model['id']) ?>"<?= $model['id'] === ($choices['model'] ?? $catalog['model'] ?? '') ? ' selected' : '' ?>><?= $escape($model['label']) ?></option>
                        <?php endforeach; ?>
                    </select>
                </div>
                <div class="setup-actions">
                    <button class="setup-button" type="submit" name="action" value="back" formnovalidate>Voltar</button>
                    <button class="setup-button setup-primary" type="submit" name="action" value="model">Continuar</button>
                </div>
            </form>
        <?php elseif ($step === 'settings') : ?>
            <h2 id="step-title">Raciocínio e permissões</h2>
            <p>Modelo escolhido <strong><?= $escape($selectedModel['label'] ?? '') ?></strong></p>
            <form method="post" action="/setup.php">
                <?php $hidden(); ?>
                <div class="setup-field">
                    <label for="effort">Esforço de raciocínio</label>
                    <select id="effort" name="effort" required>
                        <?php $options($selectedModel['efforts'] ?? [], $choices['effort'] ?? $selectedModel['default_effort'] ?? ''); ?>
                    </select>
                </div>
                <div class="setup-field">
                    <label for="sandbox">Sandbox</label>
                    <select id="sandbox" name="sandbox" aria-describedby="sandbox-hint" required>
                        <?php $options($inspect['sandbox']['options'], $choices['sandbox'] ?? $inspect['sandbox']['selected']); ?>
                    </select>
                    <div class="setup-hint" id="sandbox-hint">A escrita no workspace mantém as alterações automáticas restritas à área de trabalho. O acesso integral remove esse limite.</div>
                </div>
                <div class="setup-field">
                    <label for="approval">Política de aprovação</label>
                    <select id="approval" name="approval" aria-describedby="approval-hint" required>
                        <?php $options($inspect['approval']['options'], $choices['approval'] ?? $inspect['approval']['selected']); ?>
                    </select>
                    <div class="setup-hint" id="approval-hint">Sob solicitação permite aprovar ações que exigem autorização. Nunca solicitar mantém a execução dentro das permissões vigentes.</div>
                </div>
                <div class="setup-actions">
                    <button class="setup-button" type="submit" name="action" value="back" formnovalidate>Voltar</button>
                    <button class="setup-button setup-primary" type="submit" name="action" value="review">Revisar configuração</button>
                </div>
            </form>
        <?php elseif ($step === 'review') : ?>
            <h2 id="step-title">Revisão</h2>
            <dl class="setup-review">
                <div><dt>Runtime Python</dt><dd><?= $escape($label($choices['python_mode'] ?? '')) ?></dd></div>
                <div><dt>Codex CLI</dt><dd><?= $escape($selectedCodex['label'] ?? '') ?></dd></div>
                <div><dt>Modelo</dt><dd><?= $escape($selectedModel['label'] ?? '') ?></dd></div>
                <div><dt>Raciocínio</dt><dd><?= $escape($choices['effort'] ?? '') ?></dd></div>
                <div><dt>Sandbox</dt><dd><?= $escape($label($choices['sandbox'] ?? '')) ?></dd></div>
                <div><dt>Aprovação</dt><dd><?= $escape($label($choices['approval'] ?? '')) ?></dd></div>
            </dl>
            <p>Ao concluir, o assistente valida o modelo com uma execução efêmera e somente leitura, que pode consumir sua franquia do Codex, e grava a configuração da instância.</p>
            <form method="post" action="/setup.php" data-progress="Validando o modelo e salvando a instância. A confirmação pode levar alguns minutos.">
                <?php $hidden(); ?>
                <div class="setup-actions">
                    <button class="setup-button" type="submit" name="action" value="back">Voltar</button>
                    <button class="setup-button setup-primary" type="submit" name="action" value="complete">Validar e concluir</button>
                </div>
            </form>
        <?php endif; ?>
        <p class="setup-progress" role="status" aria-atomic="true" data-setup-progress></p>
    </section>
    <?php if ($outcome === '' && ($accountRequired || $status !== 'installed') && !$activeJob) : ?>
        <form method="post" action="/setup.php" class="setup-exit">
            <?php $hidden(); ?>
            <button class="setup-button setup-subtle" type="submit" name="action" value="cancel">Cancelar configuração</button>
            <button class="setup-button setup-subtle" type="submit" name="action" value="console">Continuar no console (deprecado, somente instalação)</button>
        </form>
    <?php endif; ?>
</main>
<?php renderPortalNotificationStack(true); ?>
</body>
</html>
