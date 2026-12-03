<?php

declare(strict_types=1);

$overview = $section === 'visao-geral';
$usageTitle = $overview ? 'Codex' : 'Consumo e franquia do Codex';
$usageShortcut = $overview ? ['section' => 'codex', 'label' => 'Abrir configurações do Codex CLI'] : null;
$renderContentPanel('codex-usage', $sections['codex']['icon'], $usageTitle, static function () use ($overview, $csrf, $escape, $icon): void {
    ?>
    <div class="codex-usage-body" data-codex-usage-body>
        <p class="codex-usage-status" data-codex-usage-status role="status">Consultando limites do Codex…</p>
        <div class="codex-usage-limits" data-codex-usage-limits hidden></div>
        <?php if ($overview) : ?>
            <dl class="codex-usage-credits" data-codex-usage-summary hidden>
                <div class="detail-row">
                    <dt>Reinícios de franquia disponíveis</dt>
                    <dd data-codex-usage-credits></dd>
                </div>
            </dl>
        <?php else : ?>
            <p class="codex-usage-status codex-reset-count" data-codex-reset-count hidden></p>
            <div data-codex-reset-credits hidden>
                <p class="codex-reset-reason" id="codex-reset-reason" data-codex-reset-reason role="status" hidden></p>
                <ul class="codex-reset-list" data-codex-reset-list aria-label="Cupons de renovação"></ul>
            </div>
        <?php endif; ?>
        <button class="primary-button" type="button" data-codex-usage-retry hidden>Tentar novamente</button>
    </div>
    <?php if (!$overview) : ?>
        <template data-codex-reset-credit>
            <li class="codex-reset-credit">
                <div class="codex-reset-credit-details">
                    <strong data-codex-reset-title></strong>
                    <small data-codex-reset-expiry></small>
                </div>
                <button class="primary-button secondary-button" type="button" data-codex-reset-use
                        aria-haspopup="dialog" aria-controls="codex-reset-confirmation" hidden>Usar</button>
            </li>
        </template>
        <dialog id="codex-reset-confirmation" data-portal-dialog aria-labelledby="codex-reset-confirmation-title">
            <header class="panel-header">
                <?= $icon('alert') ?>
                <h2 id="codex-reset-confirmation-title">Usar cupom de renovação?</h2>
            </header>
            <div class="portal-dialog-body">
                <dl class="detail-list detail-list-plain">
                    <div class="detail-row">
                        <dt>Cupom</dt>
                        <dd data-codex-reset-selection></dd>
                    </div>
                </dl>
                <p class="codex-reset-dialog-copy">Ao confirmar, você consome 1 cupom para renovar a franquia do Codex. O resgate é irreversível.</p>
            </div>
            <form class="form-footer" method="dialog">
                <input type="hidden" data-codex-reset-csrf value="<?= $escape($csrf) ?>">
                <button class="primary-button secondary-button" type="submit" value="cancel" autofocus>Cancelar</button>
                <button class="primary-button" type="submit" value="redeem" data-portal-busy-button="keep-label">
                    <span data-portal-busy-label aria-hidden="true"></span>Confirmar resgate
                </button>
            </form>
        </dialog>
    <?php endif; ?>
    <template data-codex-usage-bucket>
        <div class="codex-usage-bucket">
            <h3 data-codex-usage-name></h3>
            <div class="codex-usage-windows" data-codex-usage-windows></div>
            <p class="codex-usage-status codex-usage-note" data-codex-bucket-block hidden></p>
            <p class="codex-usage-status codex-usage-note" data-codex-bucket-credits hidden></p>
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
}, $usageShortcut);
