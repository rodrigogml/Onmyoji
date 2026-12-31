<div class="browser-viewport">
    <p data-browser-view-status role="status">Aguardando navegador…</p>
    <div class="browser-view-toolbar" data-browser-view-toolbar role="group" aria-label="Controles da visualização" hidden>
        <button class="primary-button secondary-button" type="button" data-browser-view-expand aria-pressed="false">Ampliar</button>
        <?php if (!empty($browserViewerCompact)): ?>
            <button class="primary-button secondary-button" type="button" data-browser-view-compact aria-pressed="false" title="Modo compacto">PiP</button>
        <?php endif; ?>
        <button class="primary-button secondary-button" type="button" data-browser-view-keyboard aria-pressed="false" hidden>Teclado</button>
        <textarea data-browser-view-typing aria-label="Digitação na página do navegador" rows="1"
            autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="enter" tabindex="-1" hidden></textarea>
    </div>
    <div class="browser-view-surface" data-browser-view-surface>
        <img data-browser-view-image <?php if (!empty($browserViewerCompact)): ?>id="chat-browser-image" <?php endif; ?>alt="Aba atual do navegador"
             width="1280" height="800" tabindex="0" draggable="false" hidden>
    </div>
</div>
