<section class="browser-navigation" id="chat-browser-navigation" aria-label="Navegação da aba remota" hidden>
    <div class="browser-nav-line">
        <div class="browser-nav-buttons" role="group" aria-label="Comandos da aba">
            <button class="chat-icon-button" type="button" data-browser-nav="back" aria-label="Voltar" title="Voltar"><?= $chatIcon('back') ?></button>
            <button class="chat-icon-button browser-nav-forward" type="button" data-browser-nav="forward" aria-label="Avançar" title="Avançar"><?= $chatIcon('back') ?></button>
            <button class="chat-icon-button" type="button" data-browser-nav="reload" aria-label="Recarregar" title="Recarregar">
                <span data-browser-nav-reload><?= $chatIcon('reload') ?></span>
                <span data-browser-nav-stop hidden><?= $chatIcon('stop') ?></span>
            </button>
        </div>
        <form class="browser-nav-address" data-browser-nav-address>
            <input name="address" type="text" inputmode="url" maxlength="4096" autocomplete="off" autocapitalize="off"
                   autocorrect="off" spellcheck="false" enterkeyhint="go" aria-label="Endereço da aba remota" placeholder="Endereço">
            <button class="chat-icon-button" type="submit" data-browser-nav="go">Ir</button>
        </form>
        <div class="browser-nav-buttons" role="group" aria-label="Mais ações da aba">
            <button class="chat-icon-button" type="button" data-browser-nav="copy" aria-label="Copiar endereço" title="Copiar endereço"><?= $chatIcon('copy') ?></button>
            <button class="chat-icon-button" type="button" data-browser-nav="search" aria-label="Buscar na página" title="Buscar na página"
                    aria-expanded="false" aria-controls="chat-browser-find"><?= $chatIcon('search') ?></button>
            <button class="chat-icon-button" type="button" data-browser-nav="history" aria-label="Histórico recente" title="Histórico recente"
                    aria-expanded="false" aria-controls="chat-browser-history"><?= $chatIcon('history') ?></button>
        </div>
    </div>
    <div class="browser-nav-history" id="chat-browser-history" aria-label="Histórico da aba" hidden></div>
    <form class="browser-nav-line browser-nav-find" id="chat-browser-find" aria-label="Buscar na página" hidden>
        <input name="query" type="search" maxlength="256" autocomplete="off" aria-label="Texto na página" placeholder="Buscar na página">
        <output role="status" data-browser-nav-count></output>
        <button class="chat-icon-button" type="button" data-browser-nav="previous" aria-label="Ocorrência anterior" title="Ocorrência anterior">↑</button>
        <button class="chat-icon-button" type="submit" data-browser-nav="next" aria-label="Próxima ocorrência" title="Próxima ocorrência">↓</button>
        <button class="chat-icon-button" type="button" data-browser-nav="end-search" aria-label="Fechar busca" title="Fechar busca">×</button>
    </form>
    <p class="browser-nav-note" data-browser-nav-feedback role="status" hidden></p>
</section>
