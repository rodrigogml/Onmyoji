<?php
declare(strict_types=1);
?>
<div class="notice-settings" data-notice-settings>
    <?php if (!$conversationsEnabled) : ?>
        <p class="form-field-hint">Habilite as conversas Web para receber avisos neste dispositivo.</p>
    <?php else : ?>
        <?php $renderContentPanel('notice-local', 'bell', 'Neste dispositivo', static function (): void { ?>
            <div class="form-fields">
                <div class="notice-state">
                    <strong data-notice-state>Consultando…</strong>
                    <span class="form-field-hint" data-notice-permission></span>
                </div>
                <p data-notice-hint>Com o portal em uso, o aviso aparece aqui. Em segundo plano, o navegador pode mostrar uma notificação do sistema.</p>
                <a class="primary-button secondary-button" href="?section=python&amp;tab=ambiente&amp;component=push" data-notice-prepare hidden>Preparar o Web Push</a>
                <label class="form-field" data-notice-label-field hidden>
                    <span>Nome do dispositivo</span>
                    <input type="text" data-notice-label maxlength="64" autocomplete="off" required>
                </label>
                <div class="notice-actions">
                    <button type="button" class="primary-button" data-notice-push hidden>Ativar neste dispositivo</button>
                    <button type="button" class="primary-button secondary-button" data-notice-portal hidden>Usar só no portal</button>
                    <button type="button" class="primary-button secondary-button" data-notice-test hidden>Enviar notificação de teste</button>
                    <button type="button" class="primary-button secondary-button" data-notice-retry hidden>Consultar novamente</button>
                </div>
                <p data-notice-status role="status"></p>
                <div class="notice-actions" data-native-channels hidden>
                    <button type="button" class="primary-button secondary-button" data-channel="conversations">Som de conversas</button>
                    <button type="button" class="primary-button secondary-button" data-channel="events">Som de eventos</button>
                    <button type="button" class="primary-button secondary-button" data-channel="calls">Som de ligações</button>
                </div>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('notice-events', 'mail', 'Eventos', static function (): void { ?>
            <div class="form-fields">
                <label class="switch-field">
                    <span>Novas conversas por e-mail</span>
                    <input type="checkbox" role="switch" data-notice-email aria-describedby="notice-email-hint" disabled>
                </label>
                <p id="notice-email-hint">Receba um aviso quando o agente abrir uma conversa a partir de um e-mail. O remetente, o assunto e o conteúdo ficam fora da notificação.</p>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('notice-devices', 'devices', 'Dispositivos cadastrados', static function (): void { ?>
            <div class="form-fields">
                <ul class="notice-devices" data-notice-devices></ul>
                <p data-notice-empty hidden>Nenhum dispositivo cadastrado.</p>
                <p class="form-field-hint">Ao sair da conta, este navegador deixa de receber avisos. Os demais dispositivos continuam cadastrados.</p>
            </div>
        <?php }); ?>
        <dialog data-notice-confirm data-portal-dialog aria-labelledby="notice-remove-title">
            <header class="panel-header"><h2 id="notice-remove-title">Remover dispositivo?</h2></header>
            <div class="form-fields"><p data-notice-remove-text></p></div>
            <form method="dialog" class="form-footer">
                <button class="primary-button secondary-button" value="cancel" autofocus>Cancelar</button>
                <button class="primary-button danger-button" value="remove">Remover</button>
            </form>
        </dialog>
    <?php endif; ?>
</div>
