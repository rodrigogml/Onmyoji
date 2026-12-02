<?php

declare(strict_types=1);

$renderContentPanel('codex-usage', $sections['codex']['icon'], 'Codex', static function (): void {
    ?>
    <div class="codex-usage-body" data-codex-usage-body>
        <p class="codex-usage-status" data-codex-usage-status role="status">Consultando limites do Codex…</p>
        <div class="codex-usage-limits" data-codex-usage-limits hidden></div>
        <dl class="codex-usage-credits" data-codex-usage-summary hidden>
            <div class="detail-row">
                <dt>Reinícios de franquia disponíveis</dt>
                <dd data-codex-usage-credits></dd>
            </div>
        </dl>
        <button class="primary-button" type="button" data-codex-usage-retry hidden>Tentar novamente</button>
    </div>
    <template data-codex-usage-bucket>
        <div class="codex-usage-bucket">
            <h3 data-codex-usage-name></h3>
            <div class="codex-usage-windows" data-codex-usage-windows></div>
        </div>
    </template>
    <template data-codex-usage-window>
        <div class="codex-usage-window">
            <div class="codex-usage-caption">
                <span data-codex-usage-duration></span>
                <strong data-codex-usage-stat></strong>
            </div>
            <meter min="0" max="100" value="0" hidden></meter>
            <small data-codex-usage-renewal hidden>Renova em <time data-codex-usage-reset></time></small>
        </div>
    </template>
    <?php
}, ['section' => 'codex', 'label' => 'Abrir configurações do Codex CLI']);
