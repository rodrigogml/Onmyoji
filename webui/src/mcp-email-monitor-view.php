<?php

declare(strict_types=1);

$monitorEditor = static function () use ($dialog, $fields): void {
    $dialog('mcp-email-monitor', 'Checagem automática', 'Salvar checagem', static function () use ($fields): void {
        $fields('monitor_save', ''); ?>
        <input type="hidden" name="name" value="">
        <p data-email-monitor-status class="mcp-email-note" role="status"></p>
        <fieldset class="mcp-email-fields" data-email-monitor-fields hidden disabled>
            <label class="form-field">
                <span>Checagem automática</span>
                <select name="enabled"><option value="0">Desativada</option><option value="1">Ativada</option></select>
            </label>
            <div class="mcp-email-server">
                <label class="form-field">
                    <span>Verificar a cada</span>
                    <input type="number" min="1" step="1" data-email-monitor-amount required>
                </label>
                <label class="form-field">
                    <span>Unidade</span>
                    <select data-email-monitor-unit><option value="M">Minutos</option><option value="H">Horas</option></select>
                </label>
            </div>
            <label class="form-field">
                <span>Instruções para cada e-mail novo</span>
                <textarea name="instructions" rows="5" maxlength="10000"></textarea>
            </label>
            <div class="mcp-email-monitor-grid">
                <label class="form-field"><span>Modelo</span><select name="model"></select></label>
                <label class="form-field"><span>Esforço de raciocínio</span><select name="reasoning_effort"></select></label>
                <label class="form-field"><span>Velocidade</span><select name="service_tier"></select></label>
            </div>
            <p data-email-monitor-model-status class="mcp-email-note" hidden>Catálogo de modelos indisponível. As opções salvas podem ser mantidas ou substituídas pelos padrões da instância.</p>
            <label class="form-field">
                <span>Acesso do turno</span>
                <select name="turn_access" aria-describedby="mcp-email-turn-access-help">
                    <option value="restricted">Somente leitura</option>
                    <option value="full">Turno completo com ferramentas e MCPs da instância</option>
                </select>
            </label>
            <p id="mcp-email-turn-access-help" class="mcp-email-note">O turno completo segue as permissões do Codex da instância e pode executar ações já autorizadas por você.</p>
            <fieldset class="mcp-email-fields">
                <legend>Armazenamento e retenção</legend>
                <label class="form-field"><span>Política de retenção</span>
                    <select name="retention_mode" aria-describedby="mcp-email-retention-help">
                        <option value="keep">Manter no servidor</option>
                        <option value="after_turn">Remover após o primeiro turno confirmado</option>
                        <option value="after_days">Remover do servidor após um prazo</option>
                    </select>
                </label>
                <label class="form-field" data-email-retention-days hidden><span>Prazo em dias</span>
                    <input name="retention_days" type="number" min="1" max="36525" step="1" disabled>
                </label>
                <p id="mcp-email-retention-help" class="mcp-email-note" hidden>Aplica-se aos novos e-mails detectados. A exclusão exige uma cópia integral no workspace e a conclusão do primeiro turno, incluindo a entrega se houver notificação.</p>
            </fieldset>
            <label class="form-field">
                <span>Thread da checagem</span>
                <select name="thread_policy">
                    <option value="new">Nova thread por e-mail</option>
                    <option value="reuse">Reutilizar a thread da conta</option>
                </select>
            </label>
            <label class="form-field"><span>Destino da resposta</span><select name="channel_type"></select></label>
            <fieldset class="mcp-email-fields" data-email-monitor-channel="telegram" hidden disabled>
                <label class="form-field"><span>Canal ou tópico Telegram</span><input type="text" data-email-monitor-destination maxlength="254"></label>
            </fieldset>
            <fieldset class="mcp-email-fields" data-email-monitor-channel="email" hidden disabled>
                <div class="mcp-email-monitor-grid">
                    <label class="form-field"><span>Conta SMTP para envio</span><select name="smtp_account"></select></label>
                    <label class="form-field"><span>Destinatário da resposta</span><input type="email" data-email-monitor-destination maxlength="254"></label>
                </div>
                <label class="form-field"><span>Assunto da resposta</span><input type="text" name="subject" maxlength="254"></label>
            </fieldset>
            <fieldset class="mcp-email-fields" data-email-monitor-channel="web_existing" hidden disabled>
                <label class="form-field"><span>Conversa Web</span><select name="conversation"></select></label>
            </fieldset>
            <p data-email-monitor-recipient class="mcp-email-note" hidden></p>
            <div class="mcp-email-field-group">
                <label class="form-field">
                    <span>Filtro de entrada</span>
                    <select name="filter_default">
                        <option value="allow">Liberar por padrão</option>
                        <option value="block">Bloquear por padrão</option>
                    </select>
                </label>
                <p data-email-monitor-filter-note class="mcp-email-note"></p>
                <div data-email-monitor-rules class="mcp-email-fields"></div>
                <button type="button" class="primary-button secondary-button" data-email-monitor-add>Adicionar exceção</button>
                <template data-email-monitor-rule-template>
                    <fieldset class="mcp-email-fields mcp-email-monitor-rule" data-email-monitor-rule>
                        <legend>Exceção do filtro</legend>
                        <div class="mcp-email-monitor-grid">
                            <label class="form-field"><span>Nome da regra</span><input type="text" data-email-monitor-rule-field="name" maxlength="80" required></label>
                            <label class="form-field"><span>Estado</span><select data-email-monitor-rule-field="enabled">
                                <option value="1">Ativa</option><option value="0">Inativa</option>
                            </select></label>
                            <label class="form-field"><span>Endereço do remetente</span><input type="text" data-email-monitor-rule-field="sender" maxlength="254"></label>
                            <label class="form-field"><span>Domínio do remetente</span><input type="text" data-email-monitor-rule-field="sender_domain" maxlength="254"></label>
                            <label class="form-field"><span>Destinatário em Para ou Cc</span><input type="text" data-email-monitor-rule-field="recipient" maxlength="254"></label>
                            <label class="form-field"><span>Trecho do assunto</span><input type="text" data-email-monitor-rule-field="subject_contains" maxlength="254"></label>
                        </div>
                        <button type="button" class="primary-button secondary-button" data-email-monitor-remove>Remover exceção</button>
                    </fieldset>
                </template>
            </div>
        </fieldset>
    <?php }, pending: 'Salvando checagem…', guardChanges: true);
};
