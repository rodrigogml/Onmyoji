<?php

declare(strict_types=1);

$renderContentPanel($section . '-diagnostics', 'test', 'Diagnóstico de ' . $catalogLabel, static function () use (
    $section, $profiles, $documentState, $documentError, $documentReport, $fields, $dialog, $escape, $documentUrl, $icon
): void {
    if ($documentError !== null) : ?>
        <div class="form-fields"><p role="alert"><?= $escape($documentError) ?></p></div>
        <?php return;
    endif;
    $url = $documentUrl('diagnostico');
    $job = $documentState['installation'];
    $busy = in_array($job['status'] ?? null, ['queued', 'running'], true);
    $selected = $documentReport['name'] ?? '';
    ?>
    <form id="<?= $escape($section . '-diagnostics-form') ?>" method="post" action="<?= $escape($url) ?>"
          data-document-diagnostics data-portal-form data-portal-pending="Verificando o ambiente…">
        <?php $fields('diagnose'); ?>
        <div class="form-fields">
            <label class="form-field"><span>Perfil</span>
                <select name="name">
                    <option value="">Padrões da instância</option>
                    <?php foreach ($profiles as $profile) : ?>
                        <option value="<?= $escape($profile['name']) ?>"<?= $profile['name'] === $selected ? ' selected' : '' ?>>
                            <?= $escape($profile['name'] . ($profile['enabled'] ? '' : ' (inativo)')) ?>
                        </option>
                    <?php endforeach; ?>
                </select>
                <small class="form-field-hint"><?= match ($section) {
                    'mcp-pdf' => 'Verifica as bibliotecas de PDF e o perfil OCR vinculado, quando houver.',
                    'mcp-ocr' => 'Verifica os motores de reconhecimento e os idiomas disponíveis.',
                    'mcp-excel' => 'Verifica a leitura OOXML e os requisitos de automação sem iniciar o Excel.',
                } ?> O diagnóstico não instala componentes.</small>
            </label>
            <?php if ($job !== null) : ?>
                <p role="status" data-document-installation="<?= $escape($job['status']) ?>"><?= $escape($job['message']) ?></p>
            <?php endif; ?>
        </div>
        <footer class="form-footer">
            <?php if ($documentState['install_available']) : ?>
                <button id="<?= $escape($section . '-install-button') ?>" type="button" class="primary-button secondary-button"
                        data-portal-show-dialog="<?= $escape($section . '-install') ?>" aria-haspopup="dialog"<?= $busy ? ' disabled' : '' ?>>
                    Preparar bibliotecas
                </button>
            <?php endif; ?>
            <button id="<?= $escape($section . '-diagnose-button') ?>" type="submit" class="primary-button" data-portal-busy-button>
                Executar diagnóstico
            </button>
        </footer>
    </form>
    <?php if ($documentReport !== null) : ?>
        <div data-document-report>
            <dl class="detail-list detail-list-plain">
                <?php foreach ($documentReport['diagnostics'] as $row) : ?>
                    <div class="detail-row">
                        <dt><?= $escape($row['label']) ?></dt>
                        <dd><?php if ($row['ok'] !== null) : ?><span class="<?= $row['ok'] ? 'document-ok' : 'document-alert' ?>"
                            role="img" aria-label="<?= $row['ok'] ? 'Disponível' : 'Atenção' ?>"><?= $icon($row['ok'] ? 'check' : 'alert') ?></span><?php endif;
                            ?><?= $escape($row['value']) ?></dd>
                    </div>
                <?php endforeach; ?>
            </dl>
            <div class="form-fields">
                <strong>Orientações</strong>
                <?php foreach ($documentReport['guidance'] as $step) : ?><p><?= $escape($step) ?></p><?php endforeach; ?>
                <?php if (!empty($documentReport['links'])) : ?>
                    <div class="mcp-document-links">
                        <?php foreach ($documentReport['links'] as $key => $link) :
                            $label = ['tesseract' => 'Tesseract', 'language_models' => 'Idiomas', 'ghostscript' => 'Ghostscript', 'verapdf' => 'veraPDF'][$key] ?? null;
                            if ($label && str_starts_with($link, 'https://')) : ?>
                                <a href="<?= $escape($link) ?>" target="_blank" rel="noopener noreferrer"><?= $escape($label) ?></a>
                            <?php endif;
                        endforeach; ?>
                    </div>
                <?php endif; ?>
            </div>
        </div>
    <?php endif;
    if ($documentState['install_available']) {
        $dialog($section . '-install', 'Preparar bibliotecas', 'Iniciar preparo', 'Iniciando preparo…',
            static function () use ($section, $fields, $documentState, $escape): void {
                $fields('install'); ?>
                <input type="hidden" name="runtime_mode" value="<?= $escape($documentState['runtime_mode']) ?>">
                <?php if ($section === 'mcp-ocr') : ?>
                    <label class="form-field"><span>Componentes</span>
                        <select name="tier">
                            <option value="base">PDF e OCR básico</option>
                            <option value="cpu">PaddleOCR e modelos para CPU</option>
                            <option value="gpu">PaddleOCR e modelos para GPU</option>
                        </select>
                        <small class="form-field-hint">O preparo avançado baixa modelos e substitui a variante atual do PaddleOCR.
                            A opção GPU requer uma placa NVIDIA com CUDA 12.6.</small>
                    </label>
                <?php else : ?>
                    <input type="hidden" name="tier" value="base">
                <?php endif; ?>
                <p><?= $section === 'mcp-excel'
                    ? 'O preparo instala as bibliotecas Python para automação no Windows. O Excel desktop deve ser instalado separadamente.'
                    : 'O preparo instala bibliotecas Python. Instale Tesseract, Ghostscript e veraPDF separadamente, conforme os recursos necessários.' ?></p>
                <p class="mcp-document-warning"><?= $documentState['runtime_mode'] === 'global'
                    ? 'A instância usa o Python global. A instalação pode substituir pacotes usados por outras aplicações.'
                    : 'O ambiente Python isolado é compartilhado pelos serviços da instância. A instalação pode alterar pacotes que eles utilizam.' ?></p>
                <label class="switch-field"><span>Autorizo o download e a instalação dos componentes selecionados</span>
                    <input type="checkbox" name="confirm" value="1" required>
                </label>
            <?php }, mode: 'install', url: $url);
    }
}, classes: 'mcp-profile-catalog', fragment: true);
