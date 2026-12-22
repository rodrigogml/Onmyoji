<?php
declare(strict_types=1);
?>
<form class="execution-settings" data-execution-settings data-csrf="<?= $escape($csrf) ?>" method="post">
    <p class="execution-scope">Estes limites do Gateway valem para a Web, o Telegram, os agendamentos enviados ao agente e os demais eventos, incluindo o monitor de e-mail.</p>
    <fieldset class="execution-panels" disabled>
        <?php $renderContentPanel('execution-turn', 'clock', 'Duração e simultaneidade', static function (): void { ?>
            <div class="form-fields">
                <label class="form-field">
                    <span>Conversas simultâneas</span>
                    <input name="max_parallel_conversations" type="number" min="1" max="16" required>
                    <small class="form-field-hint">De 1 a 16. Cada conversa ocupa uma vaga por vez.</small>
                </label>
                <label class="form-field">
                    <span>Tempo máximo por turno</span>
                    <select name="turn_timeout_enabled">
                        <option value="true">Limitar duração</option>
                        <option value="false">Sem limite</option>
                    </select>
                </label>
                <fieldset class="execution-duration">
                    <legend>Duração por turno</legend>
                    <label class="form-field"><span>Horas</span><input name="hours" type="number" min="0" max="596523" required></label>
                    <label class="form-field"><span>Minutos</span><input name="minutes" type="number" min="0" max="59" required></label>
                    <label class="form-field"><span>Segundos</span><input name="seconds" type="number" min="0" max="59" required></label>
                </fieldset>
                <p class="execution-warning" role="status" data-execution-warning hidden>Com uma só vaga e sem limite de tempo, um turno pode impedir as outras conversas de começar até terminar ou ser interrompido.</p>
                <p>Ampliar ou remover o limite vale também para turnos em andamento, contando desde o início. Reduzir a duração ou voltar a limitá-la afeta só os próximos turnos.</p>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('execution-queue', 'layers', 'Capacidade da fila', static function (): void { ?>
            <div class="form-fields">
                <label class="form-field">
                    <span>Itens por destino</span>
                    <input name="max_pending_items" type="number" min="1" max="2147483647" required>
                </label>
                <label class="form-field">
                    <span>Itens em toda a instância</span>
                    <input name="max_global_pending_items" type="number" min="1" max="2147483647" required>
                </label>
                <p>Mensagens e eventos para o mesmo destino compartilham o limite. Contam os itens na fila, em execução, aceitos ou com resultado incerto. Cada envio durante uma pausa ocupa uma posição.</p>
                <p>Reduzir os limites preserva os itens já aceitos. Enquanto a fila estiver cheia, novos envios serão recusados.</p>
            </div>
        <?php }); ?>
        <?php $renderContentPanel('execution-advanced', 'sliders', 'Avançado', static function () use ($escape, $sectionUrl): void { ?>
            <div class="form-fields">
                <label class="form-field">
                    <span>Espera pela confirmação de parada (segundos)</span>
                    <input name="interrupt_grace_seconds" type="number" min="1" max="60" required>
                    <small class="form-field-hint">De 1 a 60. Se o Codex não confirmar a parada, o Gateway verifica o resultado antes de liberar a vaga.</small>
                </label>
                <div class="form-field">
                    <label class="switch-field">
                        <span>Entregar resultados após o turno</span>
                        <input type="checkbox" name="post_turn_results" role="switch" aria-describedby="execution-support">
                    </label>
                    <small class="form-field-hint" id="execution-support">Aplica-se aos fluxos fora da Web e depende do suporte do Codex. <span data-post-turn-unavailable hidden>O Codex atual não oferece esse recurso. A preferência ficará salva.</span></small>
                </div>
                <p>Para ajustar as opções específicas do canal, abra <a href="<?= $escape($sectionUrl('telegram')) ?>" data-portal-nav>Telegram</a>.</p>
            </div>
        <?php }); ?>
    </fieldset>
    <footer class="form-footer">
        <span role="status" data-execution-status>Consultando configurações…</span>
        <button class="primary-button secondary-button" type="button" data-execution-reload hidden>Recarregar</button>
        <button class="primary-button" type="submit" disabled>Salvar configurações</button>
    </footer>
</form>
