<?php

declare(strict_types=1);

$phases = [
    'preserve' => 'Salvar alterações locais',
    'pull' => 'Incorporar atualização do upstream',
    'daemon' => 'Reiniciar daemon',
    'reload' => 'Recarregar a interface',
];

?>
<ol class="update-progress" data-update-progress role="list" aria-label="Etapas da atualização" tabindex="-1" hidden
    data-daemon-wait-seconds="<?= WEBUI_UPDATE_DAEMON_WAIT_SECONDS ?>"
    data-job-id="<?= $escape($guideJob['id'] ?? '') ?>"
    data-job-status="<?= $escape($guideJob['status'] ?? '') ?>"
    data-job-step="<?= $escape($guideJob['step'] ?? '') ?>"
    data-job-phase="<?= $guideJob === null ? '' : $escape(updateJobPhase($guideJob)) ?>"
    data-job-message="<?= $escape($guideJob['message'] ?? '') ?>"
    data-job-deadline="<?= $escape($guideJob['deadline'] ?? '') ?>"
    data-job-reload="<?= ($guideJob['reload'] ?? false) === true ? 'true' : 'false' ?>"
    data-job-restarted="<?= ($guideJob['restarted'] ?? false) === true ? 'true' : 'false' ?>">
    <?php foreach ($phases as $phase => $label) : ?>
        <li data-update-phase="<?= $escape($phase) ?>" data-state="waiting">
            <span class="update-progress-marker" aria-hidden="true">
                <span class="update-progress-check"><?= $icon('check') ?></span>
                <span class="update-progress-error"><?= $icon('error') ?></span>
            </span>
            <div>
                <span data-update-label><?= $escape($label) ?></span>
                <span data-update-state-label>Aguardando</span>
                <?php if ($phase === 'daemon') : ?>
                    <span data-update-countdown aria-hidden="true" hidden></span>
                <?php endif; ?>
                <p data-update-detail hidden></p>
            </div>
        </li>
    <?php endforeach; ?>
</ol>
