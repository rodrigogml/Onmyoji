<?php

declare(strict_types=1);

$pythonTabs = ['ambiente' => ['Ambiente', 'terminal'], 'bibliotecas' => ['Bibliotecas', 'database'], 'diagnostico' => ['Diagnóstico', 'test']];
?>
<div class="cloudflare-tabs python-maintenance" data-portal-tabs data-python-maintenance data-csrf="<?= $escape($csrf) ?>">
    <div class="cloudflare-tablist" role="tablist" aria-label="Python e bibliotecas">
        <?php foreach ($pythonTabs as $tab => [$label, $symbol]) : ?>
            <a class="cloudflare-tab" id="python-tab-<?= $tab ?>" role="tab" href="?section=python&amp;tab=<?= $tab ?>"
               data-portal-tab="<?= $tab ?>" aria-controls="python-panel-<?= $tab ?>"
               aria-selected="<?= $tab === $pythonTab ? 'true' : 'false' ?>"
               tabindex="<?= $tab === $pythonTab ? '0' : '-1' ?>"><?= $icon($symbol) ?><span><?= $label ?></span></a>
        <?php endforeach; ?>
    </div>
    <div class="python-toolbar">
        <div>
            <strong data-py-summary>Consultando o ambiente…</strong>
            <span class="form-field-hint" data-py-count></span>
        </div>
        <button type="button" class="primary-button secondary-button" data-py-refresh disabled>Atualizar dados</button>
    </div>
    <p data-py-status role="status" hidden></p>
    <div class="python-job" data-py-job role="status" hidden>
        <progress aria-label="Preparação em andamento"></progress>
        <span data-py-message></span>
        <a href="?section=daemon" data-py-restart hidden>Gerenciar daemon</a>
    </div>
    <p class="python-warning" data-py-issue hidden></p>
    <?php foreach ($pythonTabs as $tab => $_) : ?>
        <div id="python-panel-<?= $tab ?>" role="tabpanel" data-portal-panel="<?= $tab ?>"
             aria-labelledby="python-tab-<?= $tab ?>" tabindex="0"<?= $tab === $pythonTab ? '' : ' hidden' ?>>
            <div class="workspace-panels">
            <?php if ($tab === 'ambiente') : ?>
                <?php $renderContentPanel('python-selected', 'terminal', 'Ambiente da instância', static function (): void { ?>
                    <div class="form-fields">
                        <dl class="python-paths">
                            <dt>Interpretador do daemon e dos MCPs</dt>
                            <dd data-py-executable>Consultando…</dd>
                            <dt data-py-base-label>Python-base para criação</dt>
                            <dd data-py-base></dd>
                            <dt data-py-original-label hidden>Base do ambiente existente</dt>
                            <dd data-py-original hidden></dd>
                        </dl>
                        <p class="form-field-hint" data-py-environment></p>
                        <div class="python-actions">
                            <button type="button" class="primary-button" data-py-target="venv" hidden>Criar ambiente isolado</button>
                            <button type="button" class="primary-button" data-py-target="pip" hidden>Preparar pip</button>
                            <button type="button" class="primary-button secondary-button" data-py-discover disabled>Alterar ambiente</button>
                        </div>
                        <div class="python-choice" data-py-choice hidden>
                            <label class="form-field">
                                <span>Modo de instalação</span>
                                <select data-py-mode>
                                    <option value="isolated">Isolado na instância (recomendado)</option>
                                    <option value="global">Python global</option>
                                </select>
                            </label>
                            <label class="form-field">
                                <span>Instalações encontradas no servidor</span>
                                <select data-py-candidate aria-describedby="python-candidate-help"></select>
                            </label>
                            <p class="form-field-hint" id="python-candidate-help" data-py-explanation></p>
                            <div class="python-actions">
                                <button type="button" class="primary-button" data-py-save disabled>Salvar seleção</button>
                                <button type="button" class="primary-button secondary-button" data-py-cancel>Cancelar</button>
                            </div>
                        </div>
                        <p class="form-field-hint">Após uma troca de ambiente, prepare os componentes necessários e reinicie o <a href="?section=daemon">daemon</a> para aplicar a seleção.</p>
                    </div>
                <?php }); ?>
                <?php $renderContentPanel('python-preparation', 'install', 'Instalar ou reparar', static function () use ($escape, $icon): void {
                    $targets = [
                        'all' => ['Todos os básicos', 'Daemon, Web Push, base MCP, PDF e OCR básico.', 'install'],
                        'push' => ['Notificações Web Push', 'Entrega em segundo plano e identificação do servidor.', 'bell'],
                        'daemon' => ['Daemon', 'Inclui Web Push, Telegram, Mini Apps, AWS e SSH.', 'daemon'],
                        'mcp' => ['Base MCP', 'Integrações, cofres, OAuth, e-mail e validação de dados.', 'settings'],
                        'documents' => ['PDF e OCR básico', 'Inclui a base MCP e as bibliotecas de documentos.', 'pdf'],
                    ];
                    if (PHP_OS_FAMILY === 'Windows') {
                        $targets['excel'] = ['Excel desktop', 'Prepara as bibliotecas Python para o Excel instalado no Windows.', 'excel'];
                    }
                    ?>
                    <div class="python-recipes">
                        <?php foreach ($targets as $target => [$name, $detail, $symbol]) : ?>
                            <div class="python-recipe">
                                <?= $icon($symbol) ?>
                                <div>
                                    <strong><?= $escape($name) ?></strong>
                                    <span class="python-coverage" data-py-coverage="<?= $target ?>" hidden></span>
                                    <p class="form-field-hint"><?= $escape($detail) ?></p>
                                    <?php if ($target === 'push') : ?>
                                        <a href="?section=notificacoes">Configurar notificações</a>
                                    <?php endif; ?>
                                </div>
                                <button type="button" class="primary-button<?= $target === 'all' ? '' : ' secondary-button' ?>"
                                        data-py-target="<?= $target ?>" aria-label="Preparar <?= $escape($name) ?>" disabled>Preparar</button>
                            </div>
                        <?php endforeach; ?>
                        <div class="python-recipe python-ocr">
                            <?= $icon('ocr') ?>
                            <div>
                                <strong>OCR avançado</strong>
                                <span class="python-coverage" data-py-coverage="cpu" hidden></span>
                                <span class="python-coverage" data-py-coverage="gpu" hidden></span>
                                <p class="form-field-hint">Instala o PaddleOCR, baixa os modelos e substitui a variante anterior. A opção NVIDIA exige CUDA 12.6.</p>
                            </div>
                            <div class="python-actions">
                                <button type="button" class="primary-button secondary-button" data-py-target="cpu" disabled>CPU</button>
                                <button type="button" class="primary-button secondary-button" data-py-target="gpu" disabled>GPU NVIDIA</button>
                            </div>
                        </div>
                    </div>
                <?php }); ?>
            <?php elseif ($tab === 'bibliotecas') : ?>
                <?php $renderContentPanel('python-inventory', 'database', 'Bibliotecas do ambiente', static function () use ($renderDataTable): void { ?>
                    <div class="form-fields">
                        <div class="python-filters">
                            <label class="form-field">
                                <span>Buscar por biblioteca, grupo ou uso</span>
                                <input type="search" autocomplete="off" placeholder="Ex. Web Push" data-py-search>
                            </label>
                            <label class="form-field">
                                <span>Exibir</span>
                                <select data-py-filter>
                                    <option value="catalog">Catálogo da instância</option>
                                    <option value="pending">Pendências dos básicos</option>
                                    <option value="incompatible">Versão incompatível</option>
                                    <option value="optional">OCR avançado</option>
                                    <option value="installed">Todas as instaladas</option>
                                </select>
                            </label>
                        </div>
                        <p class="form-field-hint" data-py-results role="status"></p>
                        <?php $renderDataTable(['Biblioteca', 'Instalada', 'Versão exigida', 'Uso', 'Situação'],
                            static function (): void {}, headingId: 'python-inventory-title', id: 'python-packages', mobileCards: true); ?>
                        <button type="button" data-py-more class="primary-button secondary-button" hidden>Mostrar mais</button>
                        <p class="form-field-hint">CPU e GPU são alternativas do OCR avançado. Uma versão instalada pode atender a um grupo e precisar de ajuste para outro.</p>
                    </div>
                <?php }); ?>
            <?php else : ?>
                <?php $renderContentPanel('python-checks', 'test', 'Diagnóstico do ambiente', static function (): void { ?>
                    <div class="form-fields">
                        <p>Verifique o interpretador, as permissões, as importações, os conflitos entre versões e as ferramentas de documentos.</p>
                        <button type="button" class="primary-button" data-py-diagnose disabled>Executar diagnóstico</button>
                        <ul class="python-checks" aria-live="polite" data-py-checks></ul>
                    </div>
                <?php }); ?>
                <?php $renderContentPanel('python-services', 'sliders', 'Serviços relacionados', static function (): void { ?>
                    <div class="form-fields">
                        <p>Confira os programas nativos e os modelos de cada perfil. A preparação das bibliotecas Python não instala o Tesseract, o Ghostscript nem o veraPDF.</p>
                        <div class="python-actions">
                            <a href="?section=mcp-pdf&amp;tab=diagnostico">PDF</a>
                            <a href="?section=mcp-ocr&amp;tab=diagnostico">OCR</a>
                            <?php if (PHP_OS_FAMILY === 'Windows') : ?>
                                <a href="?section=mcp-excel&amp;tab=diagnostico">Excel</a>
                            <?php endif; ?>
                        </div>
                        <p>Os componentes com instalação própria são gerenciados nas respectivas telas.</p>
                        <div class="python-actions">
                            <a href="?section=mcp-browser">Navegador</a>
                            <a href="?section=mcp-memory&amp;tab=diagnostico">Memória</a>
                            <a href="?section=daemon">Daemon</a>
                            <a href="?section=notificacoes">Notificações</a>
                        </div>
                    </div>
                <?php }); ?>
            <?php endif; ?>
            </div>
        </div>
    <?php endforeach; ?>
    <dialog data-py-confirm data-portal-dialog aria-labelledby="python-confirm-title">
        <header class="panel-header"><h2 id="python-confirm-title" data-py-title></h2></header>
        <form method="dialog" class="portal-dialog-form">
            <div class="portal-dialog-body form-fields">
                <p data-py-detail></p>
                <strong data-py-destination></strong>
                <label class="python-warning" data-py-warning hidden>
                    <input type="checkbox" data-py-ack>
                    Entendo que instalar ou atualizar pacotes no Python global pode alterar bibliotecas do sistema e afetar outros programas.
                </label>
            </div>
            <div class="form-footer">
                <button class="primary-button secondary-button" value="cancel" formnovalidate autofocus>Cancelar</button>
                <button class="primary-button" value="confirm" data-py-accept>Confirmar</button>
            </div>
        </form>
    </dialog>
</div>
