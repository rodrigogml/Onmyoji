<?php
declare(strict_types=1);

$chatIcon = static function (string $name) use ($icon): string {
    $path = match ($name) {
        'compose' => '<path d="M11 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/><path d="m17.5 3.5-8 8L9 15l3.5-.5 8-8a2.12 2.12 0 0 0-3-3Z"/><path d="m16 5 3 3"/>',
        'search' => '<circle cx="10.5" cy="10.5" r="5.75"/><path d="m15 15 4.5 4.5"/>',
        'filter' => '<path d="M4 6h16l-6 7v5l-4 2v-7z"/>',
        'pin' => '<path d="m15 3 6 6-3 1-3 3v3l-2 2-7-7 2-2h3l3-3 1-3ZM9.5 14.5 4 20"/>',
        'edit' => '<path d="m15 5 4 4M4 20l1.1-5 10-10a2.8 2.8 0 0 1 4 4l-10 10L4 20Z"/>',
        'more' => '<g fill="currentColor" stroke="none"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></g>',
        'archive' => '<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11h14V8m-10 4h6"/>',
        'unread' => '<path d="M20 13v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h8m-9 2 8 5 4-2.5"/><circle cx="19" cy="6" r="2.5"/>',
        'restore' => '<path d="M4 11a8 8 0 1 1 2 6m-2-6V5m0 6h6"/>',
        'reload' => '<path d="M20 11a8 8 0 1 0-2 6m2-6V5m0 6h-6"/>',
        'history' => '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>',
        'delete' => '<path d="M4 7h16m-13 0 1 13h8l1-13m-7-3h4m-4 6v7m4-7v7"/>',
        'paperclip' => '<path d="m9 13 6.5-6.5a2.8 2.8 0 0 1 4 4L11 19a4.5 4.5 0 0 1-6.4-6.4l8-8M8.5 14.5a1.5 1.5 0 1 0 2.1 2.1l6-6"/>',
        'microphone' => '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5.5 11.5v.5a6.5 6.5 0 0 0 13 0v-.5M12 18.5V22m-3 0h6"/>',
        'planning' => '<path d="M9 4H6a2 2 0 0 0-2 2v14h16V6a2 2 0 0 0-2-2h-3"/><rect x="9" y="2" width="6" height="4" rx="1"/><path d="m8 11 1 1 2-2m2 1h3m-8 5h8"/>',
        'goal' => '<path d="M20 12a8 8 0 1 1-8-8m4 8a4 4 0 1 1-4-4m0 4 7-7m-2 0V2m2 3h3"/>',
        'brain' => '<path d="M12 18V5a3 3 0 0 0-5.9-.8A4 4 0 0 0 3 10.5a4 4 0 0 0 .5 7.5A4 4 0 0 0 12 18Zm0 0V5a3 3 0 0 1 5.9-.8 4 4 0 0 1 3.1 6.3 4 4 0 0 1-.5 7.5A4 4 0 0 1 12 18ZM8 8c-2 0-3-1-3-2m14 0c0 1-1 2-3 2M3 11c2-1 4 0 4 2m14-2c-2-1-4 0-4 2M8 17c0 2-1 3-2 3m10-3c0 2 1 3 2 3"/>',
        'pause' => '<path d="M9 5v14m6-14v14"/>',
        'stop' => '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none"/>',
        'transcribe' => '<path d="M5 5v4m4-6v8m4-6v4m4-5v6m4-5v4M5 15h14M5 20h10"/>',
        'play' => '<path d="m8 5 12 7-12 7V5Z"/>',
        'send' => '<path d="m21 3-6.5 18-3.6-7.9L3 9.5 21 3Zm0 0L10.9 13.1"/>',
        'back' => '<path d="M20 12H4m7-7-7 7 7 7"/>',
        'menu' => '<path d="M4 6h16M4 12h16M4 18h16"/>',
        'files' => '<path d="M7 16H5a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 5 4h9a1.5 1.5 0 0 1 1.5 1.5V7"/><rect x="8.5" y="8" width="12" height="12" rx="1.5"/><path d="M12 12h5m-5 4h5"/>',
        'copy' => '<path d="M7 16H5a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 5 4h9a1.5 1.5 0 0 1 1.5 1.5V7"/><rect x="8.5" y="8" width="12" height="12" rx="1.5"/>',
        'wrap' => '<path d="M3 6h18M3 12h14a4 4 0 0 1 0 8h-5m3-3-3 3 3 3M3 18h5"/>',
        'speaker' => '<path d="M11 5 6 9H3v6h3l5 4V5Z"/><path d="M15.5 8.5a5 5 0 0 1 0 7m3-10a9 9 0 0 1 0 13"/>',
        'radio' => '<circle cx="12" cy="12" r="2"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4m8.4 0a6 6 0 0 0 0-8.4M5 5a10 10 0 0 0 0 14m14 0a10 10 0 0 0 0-14"/>',
        'chevron' => '<path d="m9 6 6 6-6 6"/>',
        'upload' => '<path d="M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4"/>',
        'download' => '<path d="M12 4v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
        'image' => '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m4 17 5-5 3 3 3.5-4 4.5 6"/>',
        default => null,
    };
    return $path === null ? $icon($name) : '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' . $path . '</svg>';
};

$renderCodeHeader = static function (string $label = '') use ($chatIcon, $escape): void { ?>
    <div class="chat-code-header">
        <span><?= $chatIcon('code') ?>
            <?php if ($label === '') : ?><span data-chat-code-label>Código</span>
            <?php else : ?><?= $escape($label) ?><?php endif; ?>
        </span>
        <div class="chat-code-actions">
            <button type="button" data-chat-wrap aria-pressed="false" aria-label="Quebra automática de linha" title="Quebra automática de linha"><?= $chatIcon('wrap') ?></button>
            <button type="button" data-chat-copy aria-label="Copiar código" title="Copiar código"><?= $chatIcon('copy') ?></button>
        </div>
    </div>
<?php };

$renderConversationMenu = static function (bool $live) use ($chatIcon): void { ?>
    <div class="chat-conversation-menu">
        <button class="chat-icon-button" type="button" data-chat-conversation-menu aria-haspopup="menu" aria-expanded="false" aria-controls="chat-conversation-actions" aria-label="Opções da conversa" title="Opções da conversa" disabled><?= $chatIcon('more') ?></button>
        <div class="chat-conversation-actions" id="chat-conversation-actions" data-chat-menu role="menu" aria-label="Opções da conversa" hidden>
            <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="rename" data-chat-rename aria-haspopup="dialog"><?= $chatIcon('edit') ?><span>Renomear</span></button>
            <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="files" aria-controls="chat-details"><?= $chatIcon('files') ?><span>Arquivos da conversa</span></button>
            <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="export" data-chat-export><?= $chatIcon('download') ?><span>Exportar conversa em Markdown</span></button>
            <?php if ($live) : ?>
                <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="learning" aria-haspopup="dialog" hidden><?= $chatIcon('memory') ?><span>Aprendizado</span></button>
                <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="model" data-chat-model-settings aria-haspopup="dialog"><?= $chatIcon('brain') ?><span>Modelo</span></button>
                <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="customize" data-chat-customize-settings aria-haspopup="dialog"><?= $chatIcon('sliders') ?><span>Personalizar conversa</span></button>
                <div class="chat-reply-modes" role="group" aria-label="Modalidade de resposta" data-chat-reply-modes hidden>
                    <span aria-hidden="true">Modalidade de resposta</span>
                    <button type="button" role="menuitemradio" tabindex="-1" aria-checked="true" data-chat-menu-action="text" data-chat-reply-mode="text" hidden><?= $chatIcon('chat') ?><span>Texto</span><span class="chat-menu-check"><?= $chatIcon('check') ?></span></button>
                    <button type="button" role="menuitemradio" tabindex="-1" aria-checked="false" data-chat-menu-action="voice" data-chat-reply-mode="audio" data-chat-voice-replies hidden><?= $chatIcon('speaker') ?><span>Texto e áudio</span><span class="chat-menu-check"><?= $chatIcon('check') ?></span></button>
                    <button type="button" role="menuitemradio" tabindex="-1" aria-checked="false" data-chat-menu-action="radio" data-chat-reply-mode="radio" hidden><?= $chatIcon('radio') ?><span>Modo rádio</span><span class="chat-menu-check"><?= $chatIcon('check') ?></span></button>
                </div>
                <button type="button" role="menuitem" tabindex="-1" data-chat-menu-action="unread"><?= $chatIcon('unread') ?><span>Marcar como não lida</span></button>
            <?php endif; ?>
            <div class="chat-menu-divider" role="separator"></div>
            <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-menu-action="archive" data-chat-archive aria-haspopup="dialog"><?= $chatIcon('archive') ?><span>Arquivar</span></button>
            <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-menu-action="restore" data-chat-restore aria-haspopup="dialog" hidden><?= $chatIcon('restore') ?><span>Restaurar</span></button>
            <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-menu-action="delete" data-chat-delete aria-haspopup="dialog"><?= $chatIcon('delete') ?><span>Excluir</span></button>
        </div>
    </div>
<?php };

$renderCatalogueMenuToggle = static function (string $title = '') use ($chatIcon, $escape): void { ?>
    <button class="chat-icon-button chat-thread-menu-toggle" type="button" data-chat-thread-menu-toggle aria-haspopup="menu" aria-expanded="false" aria-controls="chat-thread-context-menu"
        aria-label="<?= $escape($title === '' ? 'Opções da conversa' : 'Opções da conversa: ' . $title) ?>" title="Opções da conversa"><?= $chatIcon('more') ?></button>
<?php };

$renderCatalogueCard = static function (?array $thread = null, string $id = '', bool $active = false) use ($chatIcon, $escape, $renderCatalogueMenuToggle): void {
    $live = $thread === null;
    $title = $thread['title'] ?? '';
    $pinned = $thread['pinned'] ?? false;
    $pinLabel = $title === '' ? 'Fixar conversa' : 'Fixar conversa: ' . $title;
    $pinTitle = $pinned ? 'Desafixar conversa' : 'Fixar conversa';
    ?>
    <div class="chat-thread-card<?= $live ? ' chat-thread-swipe-content' : '' ?>">
        <button class="chat-thread-button" type="button" data-chat-thread="<?= $escape($id) ?>"<?= $active ? ' aria-current="true"' : '' ?>>
            <span class="chat-thread-avatar<?= isset($thread['tone']) ? ' chat-tone-' . $escape($thread['tone']) : '' ?>">
                <?php if ($live) : ?><span data-chat-thread-default-icon><?= $chatIcon('chat') ?></span><span data-chat-thread-project-icon hidden></span>
                    <span data-chat-thread-email-icon hidden><?= $chatIcon('mail') ?></span>
                <?php else : ?><?= $chatIcon($thread['icon'] ?? 'chat') ?><?php endif; ?>
            </span>
            <span class="chat-thread-title" data-chat-thread-title><?= $escape($title) ?></span>
            <span class="chat-thread-summary" data-chat-thread-preview><span class="chat-thread-preview" data-chat-thread-snippet><?= $escape($thread['preview'] ?? '') ?></span></span>
        </button>
        <div class="chat-thread-actions">
            <button class="chat-pin-button" type="button" <?= $live ? 'data-chat-live-pin' : 'data-chat-pin' ?>
                    aria-label="<?= $escape($pinLabel) ?>" aria-pressed="<?= $pinned ? 'true' : 'false' ?>" title="<?= $escape($pinTitle) ?>"><?= $chatIcon('pin') ?></button>
            <?php $renderCatalogueMenuToggle($title); ?>
        </div>
    </div>
<?php };

$renderCatalogueMenu = static function (bool $live) use ($chatIcon): void { ?>
    <div class="chat-conversation-actions chat-thread-context-menu" id="chat-thread-context-menu" data-chat-thread-menu role="menu" aria-label="Opções da conversa" popover="manual" hidden>
        <button type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="rename" aria-haspopup="dialog"><?= $chatIcon('edit') ?><span>Renomear</span></button>
        <button type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="files" aria-controls="chat-details"><?= $chatIcon('files') ?><span>Arquivos da conversa</span></button>
        <?php if ($live) : ?>
            <button type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="unread"><?= $chatIcon('unread') ?><span>Marcar como não lida</span></button>
        <?php endif; ?>
        <div class="chat-menu-divider" role="separator"></div>
        <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="archive" aria-haspopup="dialog"><?= $chatIcon('archive') ?><span>Arquivar</span></button>
        <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="restore" aria-haspopup="dialog" hidden><?= $chatIcon('restore') ?><span>Restaurar</span></button>
        <button class="chat-menu-danger" type="button" role="menuitem" tabindex="-1" data-chat-thread-menu-action="delete" aria-haspopup="dialog"><?= $chatIcon('delete') ?><span>Excluir</span></button>
    </div>
<?php };

$renderRenameDialog = static function (): void { ?>
    <dialog class="chat-rename-dialog" data-chat-rename-dialog aria-labelledby="chat-rename-title">
        <form data-chat-rename-form>
            <h2 id="chat-rename-title">Renomear conversa</h2>
            <label for="chat-rename-input">Título</label>
            <input id="chat-rename-input" type="text" maxlength="200" autocomplete="off" data-chat-rename-input required autofocus>
            <div class="chat-rename-actions">
                <button type="button" class="chat-icon-button" data-chat-rename-cancel>Cancelar</button>
                <button type="submit" class="chat-new-button" data-chat-rename-save>Salvar</button>
            </div>
        </form>
    </dialog>
<?php };

$renderCatalogueTools = static function (bool $live = false) use ($chatIcon): void { ?>
    <div class="chat-catalogue-tools">
        <div class="chat-catalogue-toolbar" role="group" aria-label="Ferramentas da lista de conversas">
            <button class="chat-icon-button" type="button" data-chat-show-archived aria-label="Conversas arquivadas" title="Conversas arquivadas"><?= $chatIcon('archive') ?></button>
            <button class="chat-icon-button" type="button" data-chat-show-active aria-label="Voltar às conversas" title="Voltar às conversas" hidden><?= $chatIcon('back') ?></button>
            <?php if ($live) : ?>
                <button class="chat-icon-button" type="button" data-chat-filter-open popovertarget="chat-catalogue-filter"
                        aria-label="Filtrar conversas" title="Filtrar conversas"><?= $chatIcon('filter') ?></button>
                <div class="chat-composer-popup chat-catalogue-filter" id="chat-catalogue-filter" data-chat-project-filter
                     popover="auto" role="group" aria-label="Filtrar conversas">
                    <label class="form-field specialist-filter" data-specialist-filter-label hidden>
                        <span>Participantes</span>
                        <select data-specialist-filter>
                            <option value="">Todos os participantes</option>
                            <option value="with">Com especialistas</option>
                            <option value="without">Sem especialistas</option>
                        </select>
                    </label>
                    <div class="chat-project-options" data-chat-filter-options></div>
                </div>
            <?php endif; ?>
            <button class="chat-icon-button" type="button" data-chat-search-open aria-controls="chat-catalogue-search"
                    aria-expanded="false" aria-label="Buscar conversas" title="Buscar conversas"><?= $chatIcon('search') ?></button>
        </div>
        <div class="chat-search" id="chat-catalogue-search" hidden>
            <input type="text" data-chat-search aria-label="Buscar conversas" placeholder="Buscar conversas" autocomplete="off">
            <button class="chat-icon-button" type="button" data-chat-search-clear
                    aria-label="Limpar busca" title="Limpar busca"><?= $chatIcon('close') ?></button>
        </div>
    </div>
<?php };

$renderLifecycleDialog = static function (): void { ?>
    <dialog class="chat-rename-dialog chat-lifecycle-dialog" data-chat-lifecycle-dialog aria-labelledby="chat-lifecycle-title" aria-describedby="chat-lifecycle-effect">
        <form data-chat-lifecycle-form>
            <h2 id="chat-lifecycle-title" data-chat-lifecycle-title></h2>
            <p id="chat-lifecycle-effect" data-chat-lifecycle-effect></p>
            <div class="chat-rename-actions">
                <button type="button" class="chat-icon-button" data-chat-lifecycle-cancel autofocus>Cancelar</button>
                <button type="submit" class="chat-danger-button" data-chat-lifecycle-confirm></button>
            </div>
        </form>
    </dialog>
<?php };

$renderDraftFileTemplate = static function () use ($chatIcon): void { ?>
    <template data-chat-draft-template>
        <div class="chat-draft-file">
            <span data-chat-draft-icon><?= $chatIcon('paperclip') ?></span><span data-chat-draft-name></span>
            <div class="chat-draft-file-actions">
                <button class="chat-icon-button" type="button" data-chat-paste-file hidden>Colar texto</button>
                <button class="chat-icon-button" type="button" data-chat-transcribe-file aria-label="Transcrever áudio" title="Transcrever áudio" hidden><?= $chatIcon('transcribe') ?></button>
                <button class="chat-icon-button" type="button" data-chat-remove-file aria-label="Remover anexo"><?= $chatIcon('close') ?></button>
            </div>
        </div>
    </template>
<?php };

$renderUserMessageActions = static function () use ($chatIcon): void { ?>
    <div class="chat-message-actions" data-chat-user-message-actions role="group" aria-label="Ações da mensagem" hidden>
        <button class="chat-message-action" type="button" data-chat-message-action="copy" aria-label="Copiar mensagem" title="Copiar mensagem"><?= $chatIcon('copy') ?></button>
        <button class="chat-message-action" type="button" data-message-memory aria-haspopup="dialog" aria-label="Ensinar a partir desta mensagem" title="Ensinar a partir desta mensagem"><?= $chatIcon('memory') ?></button>
    </div>
<?php };

if ($chatLive ?? false) :
    $draftAccount = $_SESSION['webAuth']['account'] ?? null;
    $draftScope = is_string($draftAccount) && $draftAccount !== '' ? hash_hmac('sha256', 'onmyoji/chat-drafts/v2', $draftAccount) : '';
    ?>
<div class="chat-app" data-chat data-chat-live data-chat-agent="<?= $escape($brandName) ?>" data-chat-csrf="<?= $escape($csrf) ?>"
     data-chat-draft-scope="<?= $draftScope ?>" data-chat-legacy-draft-scope="<?= hash('sha256', $csrf) ?>"
     data-chat-panel="<?= $chatStartsInList ? 'threads' : 'messages' ?>"<?= $chatStartsInList ? ' data-chat-landing' : '' ?>>
    <section class="chat-threads" aria-labelledby="chat-threads-title" data-chat-region="threads" tabindex="-1">
        <div class="chat-pane-header chat-section-heading">
            <div class="chat-thread-heading">
                <h2 id="chat-threads-title" data-chat-catalogue-title>Conversas</h2>
            </div>
            <button class="chat-new-button" type="button" data-chat-new disabled><?= $chatIcon('compose') ?><span data-chat-new-label>Nova conversa</span></button>
        </div>
        <?php $renderCatalogueTools(true); ?>
        <nav class="chat-thread-scroll" data-chat-live-catalogue aria-label="Lista de conversas">
            <section class="chat-share" data-chat-share aria-labelledby="chat-share-title" hidden>
                <h3 id="chat-share-title">Compartilhar na conversa</h3>
                <p data-chat-share-text hidden></p>
                <ul data-chat-share-files hidden></ul>
                <p data-chat-share-prompt hidden>Escolha uma conversa da lista ou use o compositor de nova conversa.</p>
                <p class="chat-feedback" data-chat-share-feedback role="status"></p>
                <label class="form-field" data-chat-share-project-control hidden>
                    <span>Projeto da nova conversa</span>
                    <select data-chat-share-project></select>
                </label>
                <div class="chat-share-actions">
                    <button type="button" class="chat-new-button" data-chat-share-new hidden>Nova conversa</button>
                    <button type="button" class="chat-icon-button" data-chat-share-dismiss>Fechar</button>
                </div>
            </section>
            <p class="chat-feedback" id="chat-catalogue-feedback" data-chat-list-feedback role="status"></p>
            <div class="chat-thread-group" data-chat-live-group="pinned" hidden><p class="chat-group-label">Fixadas</p><ul data-chat-live-list="pinned"></ul></div>
            <div class="chat-thread-group" data-chat-live-group="recent" hidden><p class="chat-group-label" data-chat-live-recent-title>Recentes</p><ul data-chat-live-list="recent"></ul></div>
            <div data-chat-project-groups hidden></div>
            <p class="chat-empty" data-chat-live-list-empty>Carregando conversas…</p>
            <button class="chat-icon-button chat-live-more" type="button" data-chat-live-more hidden>Carregar mais conversas</button>
            <button class="chat-icon-button chat-live-retry" type="button" data-chat-live-retry="list"
                    aria-describedby="chat-catalogue-feedback" hidden>Tentar novamente</button>
        </nav>
    </section>

    <section class="chat-conversation" aria-labelledby="chat-current-title" data-chat-region="messages" tabindex="-1">
        <header class="chat-pane-header chat-conversation-header">
            <button class="chat-icon-button chat-mobile-back" type="button" data-chat-show="threads" aria-label="Ver conversas" title="Ver conversas">
                <?= $chatIcon('back') ?>
                <span class="chat-new-conversation-menu-icon"><?= $chatIcon('menu') ?></span>
            </button>
            <div class="chat-conversation-title">
                <div class="chat-title-line">
                    <h1 id="chat-current-title" data-chat-title>Conversas</h1>
                    <span class="chat-radio-indicator" data-chat-radio-indicator role="img" aria-label="Modo rádio ativo" title="Modo rádio ativo" hidden><?= $chatIcon('radio') ?><span>Rádio</span></span>
                </div>
                <p class="chat-project-context" data-chat-project-context hidden>
                    <span class="chat-project-context-icon" data-chat-project-context-icon></span>
                    <span data-chat-project-context-name></span>
                    <span data-chat-project-context-path></span>
                </p>
            </div>
            <div class="chat-header-actions">
                <button class="chat-icon-button" type="button" data-chat-browser-open
                        aria-label="Ver navegador" title="Ver navegador" aria-haspopup="dialog" hidden><?= $chatIcon('globe') ?></button>
                <button class="chat-icon-button chat-context-open" type="button" data-chat-context-open
                        popovertarget="chat-context-details" aria-label="Contexto da conversa" title="Contexto da conversa" disabled>
                    <svg viewBox="0 0 24 24" fill="none" stroke-width="2.5" stroke-linecap="round" aria-hidden="true" focusable="false">
                        <circle class="chat-context-track" cx="12" cy="12" r="9"/>
                        <circle data-chat-context-fill cx="12" cy="12" r="9" pathLength="100" transform="rotate(-90 12 12)" hidden/>
                    </svg>
                    <span data-chat-context-percent hidden></span>
                </button>
                <section class="chat-composer-popup chat-context-popover" id="chat-context-details" data-chat-context-usage
                         popover="auto" aria-labelledby="chat-context-title">
                    <h2 id="chat-context-title">Contexto da conversa</h2>
                    <p data-chat-context-empty>O Codex ainda não informou o uso de contexto desta conversa.</p>
                    <dl class="chat-context-values" data-chat-context-values hidden>
                        <div><dt>Contexto em uso</dt><dd data-chat-context-used></dd></div>
                        <div><dt>Janela do modelo</dt><dd data-chat-context-window></dd></div>
                    </dl>
                    <meter min="0" max="100" value="0" data-chat-context-meter aria-label="Percentual do contexto utilizado" hidden></meter>
                </section>
                <?php $renderConversationMenu(true); ?>
            </div>
        </header>
        <dialog class="browser-dialog" data-chat-browser-dialog aria-labelledby="chat-browser-title">
            <header class="panel-header" data-browser-view-drag><h2 id="chat-browser-title">Navegador do agente</h2></header>
            <div class="portal-dialog-body">
                <?php $browserViewerCompact = true; require __DIR__ . '/browser-viewport.php'; unset($browserViewerCompact); ?>
                <footer class="form-footer">
                    <button class="primary-button secondary-button" type="button" data-browser-view-approve hidden>Autorizar login</button>
                    <button class="primary-button secondary-button" type="button" data-browser-view-take>Assumir controle</button>
                    <button class="primary-button" type="button" data-browser-view-close>Fechar</button>
                </footer>
            </div>
            <div class="browser-view-resize" data-browser-view-resize role="separator" aria-orientation="horizontal"
                 aria-label="Altura do painel do navegador" aria-controls="chat-browser-image"
                 aria-valuemin="15" aria-valuemax="50" aria-valuenow="30" tabindex="0"></div>
        </dialog>
        <div class="chat-timeline" data-chat-timeline tabindex="0" aria-label="Histórico de mensagens">
            <div class="chat-live-history-actions" data-chat-live-history-actions hidden>
                <button class="chat-icon-button chat-live-more" type="button" data-chat-live-older aria-controls="chat-live-history">Ver mensagens anteriores</button>
            </div>
            <div class="chat-history" id="chat-live-history" data-chat-live-history><p class="chat-empty">Carregando conversas…</p></div>
            <div class="chat-live-history-actions chat-live-history-next" data-chat-live-next-actions hidden>
                <button class="chat-icon-button chat-live-more" type="button" data-chat-live-newer aria-controls="chat-live-history">Ver mensagens seguintes</button>
            </div>
        </div>
        <div class="chat-composer-area">
            <div class="browser-approval" data-chat-browser-approval hidden>
                <p data-chat-browser-prompt role="status"></p>
                <button class="primary-button secondary-button" type="button" data-chat-browser-deny>Recusar</button>
                <button class="primary-button" type="button" data-chat-browser-allow>Autorizar login</button>
            </div>
            <div class="chat-composer-notices">
            <p class="chat-feedback chat-history-feedback" id="chat-history-feedback" data-chat-history-feedback role="status"></p>
            <button class="chat-icon-button chat-live-more chat-live-latest" type="button" data-chat-live-latest hidden>Ir para mensagens recentes</button>
            <button class="chat-icon-button chat-live-retry" type="button" data-chat-live-retry="history"
                    aria-describedby="chat-history-feedback" hidden>Tentar novamente</button>
            <button class="chat-icon-button chat-live-retry" type="button" data-chat-cancel-upload hidden>Cancelar envio dos arquivos</button>
            <button type="button" class="chat-icon-button chat-live-more" data-chat-restore-archived hidden>Restaurar conversa</button>
            <p class="chat-feedback chat-composer-feedback" data-chat-composer-feedback role="status"></p>
            </div>
            <section class="chat-planning-questions" data-chat-planning-questions aria-label="Perguntas de planejamento" hidden></section>
            <div class="ma-offer" data-memory-offer role="status" hidden>
                Deseja guardar essa orientação?
                <button type="button" class="secondary-button primary-button" data-ignore>Ignorar</button>
                <button type="button" class="primary-button" data-teach>Abrir agente de memória</button>
            </div>
            <div class="chat-composer-state">
                <span class="chat-live-message-state" data-chat-composer-status role="status" hidden><span data-chat-composer-status-label></span></span>
                <div class="chat-paused" data-chat-paused hidden>
                    <span role="status" data-chat-pause-status>Fila pausada</span>
                    <button type="button" class="chat-icon-button" data-chat-resume-queue>Retomar fila</button>
                </div>
                <div class="chat-queued" data-chat-queued role="group" aria-label="Mensagem na fila" hidden>
                    <span class="chat-queued-preview" data-chat-queued-preview></span>
                    <span data-chat-queued-count hidden></span>
                    <select data-chat-queued-items aria-label="Mensagens na fila, em ordem de envio" hidden></select>
                    <button class="chat-icon-button chat-queued-menu" type="button" data-chat-queued-menu popovertarget="chat-queued-actions"
                            aria-label="Opções da mensagem na fila" title="Opções da mensagem na fila"><?= $chatIcon('more') ?></button>
                    <div class="chat-composer-popup chat-queue-actions" id="chat-queued-actions" data-chat-queue-popover popover="auto"
                         role="group" aria-label="Ações da mensagem na fila">
                        <button type="button" data-chat-queue-action="edit"><?= $chatIcon('edit') ?><span>Editar</span></button>
                        <button class="chat-menu-danger" type="button" data-chat-queue-action="discard"><?= $chatIcon('delete') ?><span>Descartar</span></button>
                        <button type="button" data-chat-queue-action="steer"><?= $chatIcon('arrow-right') ?><span>Direcionar</span></button>
                    </div>
                </div>
            </div>
            <form class="chat-composer" data-chat-composer aria-label="Compor mensagem">
                <div class="chat-skill-suggestions chat-composer-popup" data-chat-skill-panel hidden>
                    <p class="chat-feedback" data-chat-skill-feedback role="status"></p>
                    <div id="chat-skill-suggestions" data-chat-skill-options role="listbox" aria-label="Sugestões de skills"></div>
                </div>
                <div class="chat-draft-files" data-chat-draft-files aria-label="Anexos do rascunho" role="group" hidden></div>
                <div class="chat-recording" data-chat-recording hidden>
                    <span class="chat-recording-label" data-chat-recording-label role="status"></span>
                    <span class="chat-recording-time" data-chat-recording-time aria-label="Duração" hidden></span>
                    <div class="chat-recording-waveform" data-chat-recording-waveform aria-hidden="true" hidden></div>
                    <div class="chat-recording-actions">
                        <button type="button" class="chat-icon-button" data-chat-recording-pause aria-label="Pausar gravação" title="Pausar gravação" hidden>
                            <span data-chat-recording-pause-icon><?= $chatIcon('pause') ?></span>
                            <span data-chat-recording-resume-icon><?= $chatIcon('play') ?></span>
                        </button>
                        <button type="button" class="chat-icon-button" data-chat-recording-finish aria-label="Parar gravação" title="Parar gravação" hidden><?= $chatIcon('stop') ?></button>
                        <button type="button" class="chat-icon-button" data-chat-recording-transcribe aria-label="Transcrever áudio" title="Transcrever áudio" hidden><?= $chatIcon('transcribe') ?></button>
                        <button type="button" class="chat-icon-button" data-chat-recording-discard aria-label="Descartar gravação" title="Descartar gravação"><?= $chatIcon('delete') ?></button>
                    </div>
                </div>
                <textarea rows="1" data-chat-input aria-label="Mensagem" aria-controls="chat-skill-suggestions"
                          aria-autocomplete="list" placeholder="Mensagem…" disabled></textarea>
                <div class="chat-compose-row">
                    <div class="chat-compose-tools">
                        <button class="chat-icon-button" type="button" data-chat-project-open data-chat-project-selected=""
                                popovertarget="chat-project-panel" aria-label="Projeto da conversa" title="Projeto da conversa"
                                aria-controls="chat-project-panel" aria-haspopup="dialog" aria-expanded="false" hidden>
                            <span data-chat-project-button-default><?= $icon('projects') ?></span>
                            <span data-chat-project-button-icon hidden></span>
                        </button>
                        <button class="chat-icon-button" type="button" data-specialist-open aria-label="Especialistas"
                                title="Especialistas" aria-haspopup="dialog" aria-controls="specialist-dialog" hidden>
                            <span data-specialist-icon><?= $chatIcon('agent') ?></span>
                        </button>
                        <button class="chat-icon-button" type="button" data-chat-planning-toggle aria-label="Planejamento" aria-pressed="false"
                                title="Modo de planejamento indisponível no Codex" aria-disabled="true"><?= $chatIcon('planning') ?></button>
                        <button class="chat-icon-button" type="button" data-chat-goal-open aria-label="Meta da conversa" title="Meta da conversa"
                                aria-controls="chat-goal-panel" aria-haspopup="dialog" aria-expanded="false" disabled><?= $chatIcon('goal') ?></button>
                        <button class="chat-icon-button" type="button" data-chat-learning-open aria-label="Aprendizado" title="Aprendizado" aria-haspopup="dialog" hidden><?= $chatIcon('memory') ?></button>
                        <button class="chat-icon-button" type="button" data-chat-model-open aria-label="Modelo" title="Modelo"
                                aria-controls="chat-model-dialog" aria-haspopup="dialog" disabled><?= $chatIcon('brain') ?></button>
                    </div>
                    <div class="chat-compose-tools chat-compose-tools-end">
                        <input type="file" data-chat-picker multiple hidden>
                        <button class="chat-icon-button" type="button" data-chat-attach aria-label="Anexar arquivos" title="Anexar arquivos" disabled><?= $chatIcon('paperclip') ?></button>
                        <input type="file" data-chat-audio-picker accept="audio/*" hidden>
                        <button class="chat-icon-button" type="button" data-chat-record aria-label="Gravar áudio" title="Gravar áudio" disabled><?= $chatIcon('microphone') ?></button>
                        <button class="chat-icon-button" type="button" data-chat-call aria-label="Ligar" title="Ligar" hidden>
                            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                <path d="M4 3h4l2 5-3 2a16 16 0 0 0 7 7l2-3 5 2v4q0 2-3 1A20 20 0 0 1 3 6q-1-3 1-3Z"/>
                            </svg>
                        </button>
                        <button class="chat-send" type="button" data-chat-stop aria-label="Interromper execução e pausar fila"
                                title="Interromper execução e pausar fila" hidden><?= $chatIcon('stop') ?></button>
                        <button class="chat-send" type="submit" data-chat-send aria-label="Enviar mensagem" title="Enviar mensagem"><?= $chatIcon('send') ?></button>
                    </div>
                </div>
            </form>
            <?php require __DIR__ . '/chat-specialists-dialog.php'; ?>
            <section id="chat-project-panel" class="chat-project-panel chat-composer-popup" data-chat-project-panel
                     popover="auto" role="dialog" aria-labelledby="chat-project-title">
                <h2 id="chat-project-title">Projeto da conversa</h2>
                <div class="chat-project-options" data-chat-project-options></div>
            </section>
            <section id="chat-goal-panel" class="chat-goal-panel chat-composer-popup" data-chat-goal-panel
                     popover="manual" role="dialog" aria-labelledby="chat-goal-title" hidden>
                <header>
                    <h2 id="chat-goal-title">Meta da conversa</h2>
                    <button class="chat-icon-button" type="button" data-chat-goal-close aria-label="Fechar meta" title="Fechar"><?= $chatIcon('close') ?></button>
                </header>
                <p class="chat-feedback" data-chat-goal-feedback role="status"></p>
                <p class="chat-feedback" data-chat-goal-specialist hidden></p>
                <button class="chat-icon-button chat-live-retry" type="button" data-chat-goal-recreate hidden>Recriar com o mesmo objetivo</button>
                <button class="chat-icon-button chat-live-retry" type="button" data-chat-goal-retry hidden>Tentar novamente</button>
                <div data-chat-goal-summary hidden>
                    <div class="chat-goal-status"><strong data-chat-goal-status></strong><span data-chat-goal-usage></span></div>
                    <div class="chat-goal-actions">
                        <button type="button" class="chat-icon-button" data-chat-goal-action="pause"><?= $chatIcon('pause') ?><span>Pausar</span></button>
                        <button type="button" class="chat-icon-button" data-chat-goal-action="resume"><?= $chatIcon('play') ?><span>Retomar</span></button>
                        <button type="button" class="chat-icon-button" data-chat-goal-action="clear">Remover</button>
                    </div>
                </div>
                <form data-chat-goal-form hidden>
                    <label for="chat-goal-objective-input">Objetivo</label>
                    <textarea id="chat-goal-objective-input" data-chat-goal-input rows="3" maxlength="4000" required></textarea>
                    <div class="chat-goal-actions">
                        <button type="submit" class="chat-new-button" data-chat-goal-save>Definir meta</button>
                    </div>
                </form>
                <div data-chat-goal-confirm hidden>
                    <p data-chat-goal-confirm-label></p>
                    <p class="chat-goal-objective" data-chat-goal-confirm-objective hidden></p>
                    <div class="chat-goal-actions">
                        <button type="button" class="chat-icon-button" data-chat-goal-confirm-back>Voltar</button>
                        <button type="button" class="chat-new-button" data-chat-goal-confirm-submit>Confirmar</button>
                    </div>
                </div>
            </section>
        </div>
        <div class="chat-drop-overlay chat-conversation-drop-overlay" data-chat-drop-overlay aria-hidden="true" hidden><?= $chatIcon('upload') ?><span>Solte para anexar à conversa</span></div>
    </section>

    <section class="chat-details" id="chat-details" aria-labelledby="chat-files-title" data-chat-region="files" tabindex="-1">
        <div class="chat-pane-header">
            <h2 id="chat-files-title"><span data-chat-files-title>Arquivos</span> <span class="chat-file-count" data-chat-file-count hidden></span></h2>
            <button class="chat-icon-button" type="button" data-chat-close-files aria-label="Fechar arquivos" title="Fechar arquivos"><?= $chatIcon('close') ?></button>
        </div>
        <div class="chat-details-body">
            <div class="chat-details-switch" data-chat-details-switch role="group" aria-label="Exibição de arquivos" hidden>
                <button class="chat-icon-button" type="button" data-chat-details-tab="files" aria-pressed="true"
                        aria-controls="chat-shared-files">Enviados</button>
                <button class="chat-icon-button" type="button" data-chat-details-tab="changes" aria-pressed="false"
                        aria-controls="chat-changed-files">Alterações</button>
            </div>
            <div class="chat-details-scroll" id="chat-shared-files" data-chat-details-view="files">
                <p class="chat-empty chat-feedback" data-chat-files-status role="status" hidden></p>
                <button type="button" class="chat-icon-button chat-live-retry" data-chat-files-retry hidden>Tentar novamente</button>
                <ul class="chat-files-list" data-chat-files-list aria-label="Arquivos compartilhados"></ul>
                <button type="button" class="chat-icon-button chat-live-more" data-chat-files-more hidden>Carregar mais arquivos</button>
            </div>
            <div class="chat-details-scroll" id="chat-changed-files" data-chat-details-view="changes" hidden>
                <p class="chat-empty" data-chat-changes-empty>Nenhuma alteração de arquivo registrada neste turno.</p>
                <ul class="chat-files-list" data-chat-changes-list aria-label="Arquivos alterados"></ul>
            </div>
        </div>
    </section>

    <p class="chat-visually-hidden" data-chat-status role="status"></p>
    <?php $renderCatalogueMenu(true); ?>
    <?php $renderRenameDialog(); ?>
    <?php $renderLifecycleDialog(); ?>
    <dialog class="chat-image-dialog" id="chat-image-viewer" data-chat-image-dialog aria-labelledby="chat-image-title">
        <div class="chat-image-bar">
            <h2 id="chat-image-title" data-chat-image-title></h2>
            <a class="chat-icon-button" data-chat-image-download title="Baixar original" download><?= $chatIcon('download') ?></a>
            <button type="button" class="chat-icon-button" data-chat-image-close title="Fechar" aria-label="Fechar imagem" autofocus><?= $chatIcon('close') ?></button>
        </div>
        <div class="chat-image-stage">
            <div data-chat-original></div>
            <p data-chat-image-status role="status" hidden></p>
        </div>
    </dialog>
    <dialog class="chat-image-dialog chat-diff-dialog" data-chat-diff-dialog aria-labelledby="chat-diff-title">
        <div class="chat-image-bar">
            <h2 id="chat-diff-title" data-chat-diff-title>Diferenças do arquivo</h2>
            <button type="button" class="chat-icon-button" data-chat-diff-close title="Fechar"
                    aria-label="Fechar diferenças" autofocus><?= $chatIcon('close') ?></button>
        </div>
        <div class="chat-diff-body">
            <p class="chat-feedback" data-chat-diff-status role="status"></p>
            <button class="chat-icon-button" type="button" data-chat-diff-retry hidden>Tentar novamente</button>
            <pre tabindex="0" aria-label="Diferenças do arquivo" data-chat-diff-output hidden><code data-chat-diff-text></code></pre>
        </div>
    </dialog>
    <dialog class="chat-image-dialog chat-diff-dialog chat-mcp-dialog" data-chat-mcp-dialog aria-labelledby="chat-mcp-title">
        <div class="chat-image-bar">
            <h2 id="chat-mcp-title" data-chat-mcp-title>Chamada MCP</h2>
            <form method="dialog">
                <button type="submit" class="chat-icon-button" title="Fechar"
                        aria-label="Fechar detalhes da chamada" autofocus><?= $chatIcon('close') ?></button>
            </form>
        </div>
        <div class="chat-diff-body" data-chat-mcp-body></div>
    </dialog>
    <dialog id="chat-model-dialog" data-portal-dialog data-chat-model-dialog aria-labelledby="chat-model-title">
        <header class="panel-header">
            <?= $chatIcon('brain') ?>
            <h2 id="chat-model-title">Modelo</h2>
        </header>
        <form class="portal-dialog-form" data-chat-model-form>
            <div class="portal-dialog-body">
                <div class="form-fields">
                    <label class="form-field">
                        <span>Modelo</span>
                        <select id="chat-model-select" data-chat-model-select disabled><option value="">Herdar padrão</option></select>
                    </label>
                    <label class="form-field">
                        <span>Esforço de raciocínio</span>
                        <select id="chat-effort-select" data-chat-effort-select disabled><option value="">Herdar padrão</option></select>
                    </label>
                    <label class="form-field">
                        <span>Velocidade</span>
                        <select id="chat-speed-select" data-chat-speed-select disabled><option value="">Herdar padrão</option></select>
                    </label>
                    <p class="chat-model-status" data-chat-model-loading role="status" hidden>Consultando modelos…</p>
                </div>
            </div>
            <footer class="form-footer">
                <button type="button" class="primary-button secondary-button" data-chat-model-retry hidden>Tentar novamente</button>
                <button type="button" class="primary-button secondary-button" data-chat-model-cancel autofocus>Cancelar</button>
                <button type="submit" class="primary-button" data-chat-model-save disabled>Salvar</button>
            </footer>
        </form>
    </dialog>

    <dialog data-portal-dialog data-chat-customize-dialog aria-labelledby="chat-customize-title">
        <header class="panel-header">
            <?= $icon('sliders') ?>
            <h2 id="chat-customize-title">Personalizar conversa</h2>
        </header>
        <form class="portal-dialog-form" data-chat-customize-form>
            <div class="portal-dialog-body">
                <div class="form-fields">
                    <label class="form-field">
                        <span>Comentários</span>
                        <select id="chat-comments-select" data-chat-comments-select>
                            <option value="false">Desativados</option>
                            <option value="true">Ativados</option>
                        </select>
                    </label>
                    <label class="form-field">
                        <span>Raciocínio</span>
                        <select id="chat-summary-select" data-chat-summary-select>
                            <option value="none">Desativado</option>
                            <option value="auto">Automático</option>
                            <option value="concise">Conciso</option>
                            <option value="detailed">Detalhado</option>
                        </select>
                    </label>
                    <label class="form-field">
                        <span>Execução</span>
                        <select id="chat-execution-select" data-chat-execution-select>
                            <option value="false">Desativada</option>
                            <option value="true">Ativada</option>
                        </select>
                    </label>
                    <label class="form-field">
                        <span>Instruções adicionais</span>
                        <textarea id="chat-conversation-instructions" data-chat-conversation-instructions rows="4" maxlength="12000"></textarea>
                    </label>
                </div>
            </div>
            <footer class="form-footer">
                <button type="button" class="primary-button secondary-button" data-chat-customize-cancel autofocus>Cancelar</button>
                <button type="submit" class="primary-button" data-chat-customize-save>Salvar</button>
            </footer>
        </form>
    </dialog>

    <template data-chat-project-group-template>
        <details class="chat-thread-group chat-project-group" open>
            <summary class="chat-project-group-heading">
                <span class="chat-project-group-icon" data-chat-project-group-icon></span>
                <span class="chat-project-group-name" data-chat-project-group-name></span>
                <span class="chat-project-group-controls">
                    <button type="button" class="chat-icon-button chat-project-start" data-chat-project-start aria-label="Nova conversa neste projeto" title="Nova conversa" hidden><?= $chatIcon('compose') ?></button>
                    <span class="chat-project-group-count" data-chat-project-group-count></span>
                    <span class="chat-project-group-toggle"><?= $chatIcon('chevron') ?></span>
                </span>
            </summary>
            <ul></ul>
            <div class="chat-project-actions">
                <button type="button" class="chat-catalogue-switch" data-chat-project-browse>
                    <span>Ver todas</span><?= $chatIcon('arrow-right') ?>
                </button>
            </div>
        </details>
    </template>
    <template data-chat-thread-template>
        <li class="chat-thread-row" data-chat-item>
            <span class="chat-thread-swipe-action" aria-hidden="true">
                <span data-chat-swipe-action="archive"><?= $chatIcon('archive') ?>Arquivar</span>
                <span data-chat-swipe-action="delete"><?= $chatIcon('delete') ?>Excluir</span>
            </span>
            <?php $renderCatalogueCard(); ?>
        </li>
    </template>
    <?php foreach (['user' => 'Você', 'assistant' => $brandName] as $role => $name) : ?>
        <template data-chat-message-template="<?= $role ?>">
            <article class="chat-message chat-message-<?= $role ?>">
                <span class="chat-message-avatar" aria-hidden="true"><?php if ($role === 'assistant') : ?><img src="?asset=logo" alt="" width="34" height="34"><?php else : ?>V<?php endif; ?></span>
                <div class="chat-message-content">
                    <div class="chat-message-meta"><strong><?= $escape($name) ?></strong><time data-chat-message-time></time><?php if ($role === 'user') : ?><button class="chat-message-retry" type="button" data-chat-message-retry hidden>Usar como rascunho</button><?php endif; ?></div>
                    <div class="chat-message-body" data-chat-message-text></div>
                    <div class="chat-message-files" data-chat-message-files aria-label="Anexos da mensagem" role="group" hidden></div>
                    <?php if ($role === 'assistant') : ?>
                        <div class="chat-message-actions" role="group" aria-label="Ações da resposta">
                            <button class="chat-message-action" type="button" data-chat-message-action="copy" aria-label="Copiar resposta" title="Copiar resposta"><?= $chatIcon('copy') ?></button>
                            <button class="chat-message-action" type="button" data-message-memory aria-haspopup="dialog" aria-label="Ensinar a partir desta resposta" title="Ensinar a partir desta resposta"><?= $chatIcon('memory') ?></button>
                            <button class="chat-message-action" type="button" data-chat-message-action="read" aria-label="Ler resposta em voz alta" title="Ler resposta em voz alta"><?= $chatIcon('speaker') ?></button>
                            <button class="chat-message-action" type="button" data-chat-message-action="fork" aria-label="Ramificar conversa a partir desta resposta" title="Ramificar conversa"><?= $icon('fork') ?></button>
                        </div>
                        <div class="chat-reply-audio" data-chat-reply-audio role="group" aria-label="Leitura da resposta" hidden>
                            <div class="chat-reply-audio-controls" data-chat-reply-audio-controls hidden>
                                <button class="chat-message-action chat-reply-audio-toggle" data-chat-reply-audio-toggle
                                        type="button" aria-label="Reproduzir" title="Reproduzir">
                                    <span data-chat-reply-audio-play aria-hidden="true"><?= $chatIcon('play') ?></span>
                                    <span data-chat-reply-audio-pause aria-hidden="true" hidden><?= $chatIcon('pause') ?></span>
                                </button>
                                <input type="range" min="0" max="0" step="0.1" value="0"
                                       data-chat-reply-audio-seek aria-label="Posição do áudio" disabled>
                                <span class="chat-reply-audio-time" data-chat-reply-audio-time>0:00 / —</span>
                                <select data-chat-reply-audio-rate aria-label="Velocidade de reprodução">
                                    <option value="1">1×</option>
                                    <option value="1.5">1,5×</option>
                                    <option value="2">2×</option>
                                </select>
                                <a class="chat-audio-download" data-chat-reply-audio-download download
                                   aria-label="Baixar áudio" title="Baixar áudio"><?= $chatIcon('download') ?></a>
                            </div>
                            <div class="chat-reply-audio-feedback" data-chat-reply-audio-feedback hidden>
                                <span class="chat-reply-audio-spinner" data-chat-reply-audio-spinner aria-hidden="true" hidden></span>
                                <span data-chat-reply-audio-status role="status"></span>
                                <a href="?section=audio" data-portal-nav data-chat-reply-audio-settings hidden>Configurar áudio</a>
                                <button type="button" class="chat-message-retry" data-chat-reply-audio-retry hidden>Tentar novamente</button>
                            </div>
                            <span class="chat-reply-audio-excerpt" data-chat-reply-audio-excerpt hidden>Trecho da resposta</span>
                        </div>
                        <p class="chat-feedback chat-fork-feedback" data-chat-fork-status role="status"></p>
                    <?php else : ?>
                        <?php $renderUserMessageActions(); ?>
                    <?php endif; ?>
                </div>
            </article>
        </template>
    <?php endforeach; ?>
    <template data-chat-interaction-template>
        <article class="chat-message chat-message-assistant specialist-interaction">
            <span class="chat-message-avatar" aria-hidden="true"><img src="?asset=logo" alt="" width="34" height="34"></span>
            <div class="chat-message-content">
                <div class="chat-message-meta">
                    <strong></strong>
                    <time data-chat-message-time></time>
                </div>
                <div class="chat-message-body">
                    <header class="specialist-message-header">
                        <div class="specialist-message-recipient">
                            <span class="chat-message-avatar" aria-hidden="true"><img src="?asset=logo" alt="" width="34" height="34"></span>
                            <strong data-interaction-recipient></strong>
                            <span class="specialist-work-status"></span>
                        </div>
                        <strong class="specialist-work-heading"></strong>
                    </header>
                </div>
            </div>
        </article>
    </template>
    <template data-chat-turn-error-template>
        <section class="chat-turn-error" data-chat-turn-error>
            <?= $icon('alert') ?>
            <div>
                <strong data-chat-turn-error-title></strong>
                <p data-chat-turn-error-detail></p>
                <p data-chat-turn-resume-status role="status" hidden></p>
            </div>
            <button class="chat-turn-resume" type="button" data-chat-turn-resume hidden>
                <span aria-hidden="true">↻</span> Tentar novamente
            </button>
        </section>
    </template>
    <template data-chat-turn-plan-template>
        <details class="chat-turn-plan chat-activity" data-chat-turn-plan>
            <summary>
                <span>Plano do turno <span data-chat-turn-plan-progress></span></span>
                <?= $chatIcon('chevron') ?>
            </summary>
            <p data-chat-turn-plan-explanation hidden></p>
            <ol class="chat-turn-plan-steps" data-chat-turn-plan-steps></ol>
        </details>
    </template>
    <template data-chat-turn-changes-template>
        <button class="chat-icon-button chat-turn-changes" type="button" data-chat-turn-changes aria-controls="chat-details">
            <?= $chatIcon('files') ?><span data-chat-turn-changes-label></span><span data-chat-turn-changes-counts hidden></span>
        </button>
    </template>
    <template data-chat-activity-template>
        <section class="chat-message chat-message-assistant chat-activity-turn" aria-label="Log do Trabalho">
            <span class="chat-message-avatar" aria-hidden="true"><img src="?asset=logo" alt="" width="34" height="34"></span>
            <details class="chat-activity" open>
                <summary><span>Log do Trabalho</span><?= $chatIcon('chevron') ?></summary>
                <ol class="chat-activity-list" data-chat-activity-list>
                    <li class="chat-activity-page" hidden><button type="button" class="chat-activity-more" data-chat-activity-more>Ver registros anteriores</button></li>
                </ol>
            </details>
            <template data-chat-activity-kind="commentary"><?= $chatIcon('chat') ?><span>Comentário</span></template>
            <template data-chat-activity-kind="reasoning_summary"><?= $chatIcon('activity') ?><span>Raciocínio</span></template>
            <template data-chat-activity-kind="execution"><?= $chatIcon('terminal') ?><span>Execução</span></template>
        </section>
    </template>
    <?php $renderDraftFileTemplate(); ?>
    <template data-chat-file-template>
        <li><a class="chat-file-card" data-chat-file-download download>
            <span class="chat-file-icon"><?= $chatIcon('paperclip') ?></span>
            <span class="chat-file-copy"><span class="chat-file-name" data-chat-file-name></span><span class="chat-file-meta" data-chat-file-meta></span></span>
            <span class="chat-file-download-icon"><?= $chatIcon('download') ?></span>
        </a></li>
    </template>
    <template data-chat-message-file-template>
        <a class="chat-message-file" download><?= $chatIcon('paperclip') ?><span></span></a>
    </template>
    <template data-chat-image-template>
        <button type="button" class="chat-image-attachment" data-chat-image-open aria-haspopup="dialog" aria-controls="chat-image-viewer">
            <span class="chat-image-thumb">
                <img loading="lazy" decoding="async" width="192" height="144" alt="">
                <span data-chat-thumb-fallback hidden><?= $chatIcon('image') ?></span>
            </span>
            <span class="chat-file-copy"><span class="chat-file-name" data-chat-file-name></span><span class="chat-file-meta" data-chat-file-meta></span></span>
        </button>
    </template>
    <template data-chat-audio-template>
        <div class="chat-audio-card">
            <span class="chat-audio-name" data-chat-audio-name></span>
            <a class="chat-audio-download" data-chat-audio-download download title="Baixar áudio"><?= $chatIcon('download') ?></a>
            <audio controls preload="none"></audio>
        </div>
    </template>
    <template data-chat-code-template>
        <div class="chat-code">
            <?php $renderCodeHeader(); ?>
            <pre tabindex="0" aria-label="Código"><code></code></pre>
        </div>
    </template>
</div>
<?php return; endif;

$portalCommand = "# Na raiz do Onmyōji\nphp -S 127.0.0.1:8080 -t webui/public";
$threads = [
    'portal' => [
        'title' => 'Prévia do portal', 'preview' => 'Separei o roteiro de validação em três etapas.', 'time' => '14:32',
        'icon' => 'globe', 'pinned' => true,
        'prompt' => 'Pode preparar o roteiro para eu validar a prévia do portal? Quero abrir localmente e conferir a navegação e os anexos no celular.',
        'reply' => 'Separei o roteiro em três etapas. O comando abaixo abre a prévia local do portal.',
        'files' => [
            ['name' => 'roteiro-validacao.txt', 'meta' => 'TXT · 2 KB', 'icon' => 'file', 'preview' => "1. Abrir a prévia e alternar entre duas conversas.\n2. Anexar dois arquivos e remover um antes de enviar.\n3. Conferir os arquivos da conversa no celular."],
            ['name' => 'validar-portal.sh', 'meta' => 'Shell · 1 KB', 'icon' => 'code', 'preview' => $portalCommand],
            ['name' => 'fluxo-de-navegacao.pdf', 'meta' => 'PDF · 164 KB', 'icon' => 'file'],
        ],
    ],
    'automacoes' => [
        'title' => 'Automações da semana', 'preview' => 'Podemos começar pelo resumo de segunda.', 'time' => '11:08',
        'tone' => 'mint', 'icon' => 'schedule', 'pinned' => true,
        'prompt' => 'Quais tarefas repetitivas vale a pena revisar nas nossas automações?',
        'reply' => 'Podemos começar pelo resumo de segunda. Depois, vale revisar os agendamentos e separar as notificações que exigem uma resposta das que servem apenas para acompanhamento.',
        'files' => [['name' => 'agenda-semanal.txt', 'meta' => 'TXT · 3 KB', 'icon' => 'file', 'preview' => 'Segunda: consolidar a lista de tarefas. Quinta: revisar as notificações agendadas.']],
    ],
    'gateway' => [
        'title' => 'Gateway e integrações', 'preview' => 'Organizei as verificações por serviço.', 'time' => '10:21',
        'tone' => 'blue', 'icon' => 'plug', 'pinned' => false,
        'prompt' => 'Me ajude a organizar uma revisão das integrações da instância.',
        'reply' => 'Organizei as verificações por serviço. Comece pelo daemon, confira a disponibilidade do gateway e registre o resultado de cada integração no roteiro.',
        'files' => [['name' => 'verificacao-integracoes.txt', 'meta' => 'TXT · 2 KB', 'icon' => 'file', 'preview' => 'Daemon, gateway e perfis de integração. Registrar o resultado de cada verificação.']],
    ],
    'diagnostico' => [
        'title' => 'Diagnóstico da instância', 'preview' => 'Confira o estado do daemon e do runtime.', 'time' => '16:18', 'yesterday' => true,
        'tone' => 'red', 'icon' => 'activity', 'pinned' => false,
        'prompt' => 'Que informações devemos registrar no diagnóstico da instância?',
        'reply' => 'Confira o estado do daemon e do runtime, a versão instalada e o resultado da consulta ao upstream. Registre a hora de cada verificação.',
        'files' => [],
    ],
    'ideias' => [
        'title' => 'Notas do projeto', 'preview' => 'Agrupei as ideias para a próxima revisão.', 'time' => '09:44', 'yesterday' => true,
        'icon' => 'file', 'pinned' => false,
        'prompt' => 'Guarde as ideias para testar a navegação no próximo ciclo.',
        'reply' => 'Agrupei as ideias para a próxima revisão. Vamos começar pela busca de conversas, pelos atalhos de teclado e pelo fluxo de anexos em telas estreitas.',
        'files' => [],
    ],
];
$initialThread = 'portal';

$renderThread = static function (string $id, array $thread, bool $active) use ($renderCatalogueCard): void { ?>
    <li class="chat-thread-row" data-chat-item<?= $thread['pinned'] ? ' data-chat-pinned' : '' ?>>
        <?php $renderCatalogueCard($thread, $id, $active); ?>
    </li>
<?php };

$renderFileCard = static function (array $file, bool $disclosure = false) use ($escape, $chatIcon): void { ?>
    <span class="chat-file-icon"><?= $chatIcon($file['icon']) ?></span>
    <span class="chat-file-copy">
        <span class="chat-file-name" data-chat-file-name><?= $escape($file['name']) ?></span>
        <span class="chat-file-meta" data-chat-file-meta><?= $escape($file['meta']) ?></span>
    </span>
    <?php if ($disclosure) : ?><span class="chat-file-disclosure"><?= $chatIcon('chevron') ?></span><?php endif; ?>
<?php };

$assistantAvatar = static function (): void { ?><img src="?asset=logo" alt="" width="34" height="34"><?php };
?>
<div class="chat-app" data-chat data-chat-agent="<?= $escape($brandName) ?>" data-chat-panel="<?= $chatStartsInList ? 'threads' : 'messages' ?>"<?= $chatStartsInList ? ' data-chat-landing' : ' data-chat-has-conversation' ?>>
    <section class="chat-threads" aria-labelledby="chat-threads-title" data-chat-region="threads" tabindex="-1">
        <div class="chat-pane-header chat-section-heading">
            <div class="chat-thread-heading">
                <h2 id="chat-threads-title" data-chat-catalogue-title>Conversas</h2>
            </div>
            <button class="chat-new-button" type="button" data-chat-new><?= $chatIcon('compose') ?><span>Nova conversa</span></button>
        </div>
        <?php $renderCatalogueTools(); ?>
        <nav class="chat-thread-scroll" aria-label="Lista de conversas">
            <?php if (isset($_GET['share'])) : ?>
                <p class="chat-feedback" role="status" data-kind="warning">Ative as conversas Web nesta instância para escolher o destino do compartilhamento.</p>
            <?php endif; ?>
            <?php foreach (['pinned' => 'Fixadas', 'recent' => 'Recentes', 'archived' => 'Arquivadas'] as $group => $label) : ?>
                <div class="chat-thread-group" data-chat-group="<?= $escape($group) ?>">
                    <p class="chat-group-label"<?= $group === 'archived' ? ' hidden' : '' ?>><?= $escape($label) ?></p>
                    <ul data-chat-group-list>
                        <?php if ($group !== 'archived') : ?>
                            <?php foreach ($threads as $id => $thread) : ?>
                                <?php if ($thread['pinned'] === ($group === 'pinned')) $renderThread($id, $thread, !$chatStartsInList && $id === $initialThread); ?>
                            <?php endforeach; ?>
                        <?php endif; ?>
                    </ul>
                </div>
            <?php endforeach; ?>
            <p class="chat-empty" data-chat-search-empty hidden>Nenhuma conversa encontrada.</p>
        </nav>
    </section>

    <section class="chat-conversation" aria-labelledby="chat-current-title" data-chat-region="messages" tabindex="-1">
        <header class="chat-pane-header chat-conversation-header">
            <button class="chat-icon-button chat-mobile-back" type="button" data-chat-show="threads" aria-label="Ver conversas" title="Ver conversas"><?= $chatIcon('back') ?></button>
            <div class="chat-conversation-title">
                <h1 id="chat-current-title" data-chat-title><?= $escape($chatStartsInList ? 'Conversas' : $threads[$initialThread]['title']) ?></h1>
            </div>
            <div class="chat-header-actions">
                <span class="chat-preview-badge">Protótipo</span>
                <?php $renderConversationMenu(false); ?>
            </div>
        </header>

        <div class="chat-timeline" data-chat-timeline tabindex="0" role="region" aria-label="Histórico de mensagens">
            <?php foreach ($threads as $id => $thread) : ?>
                <div class="chat-history" data-chat-history="<?= $escape($id) ?>"<?= !$chatStartsInList && $id === $initialThread ? '' : ' hidden' ?>>
                    <div class="chat-date"><span><?= ($thread['yesterday'] ?? false) ? 'Ontem' : 'Hoje' ?></span></div>
                    <article class="chat-message chat-message-user">
                        <span class="chat-message-avatar" aria-hidden="true">V</span>
                        <div class="chat-message-content">
                            <div class="chat-message-meta"><strong>Você</strong><time><?= $escape($thread['time']) ?></time></div>
                            <div class="chat-message-body"><p><?= $escape($thread['prompt']) ?></p></div>
                        </div>
                    </article>
                    <article class="chat-message chat-message-assistant">
                        <span class="chat-message-avatar" aria-hidden="true"><?php $assistantAvatar(); ?></span>
                        <div class="chat-message-content">
                            <div class="chat-message-meta"><strong><?= $escape($brandName) ?></strong><time><?= $escape($thread['time']) ?></time></div>
                            <div class="chat-message-body">
                                <p><?= $escape($thread['reply']) ?></p>
                                <?php if ($id === $initialThread) : ?>
                                    <ol>
                                        <li>Abra <strong>Conversas</strong> pelo menu do logotipo.</li>
                                        <li>Teste a busca e a troca de threads.</li>
                                        <li>Anexe dois arquivos e confira o painel <strong>Arquivos</strong>.</li>
                                    </ol>
                                    <div class="chat-code">
                                        <?php $renderCodeHeader('Shell'); ?>
                                        <pre tabindex="0" aria-label="Código Shell"><code><span class="chat-code-comment"># Na raiz do Onmyōji</span><?php echo "\n"; ?><span class="chat-code-command">php</span> -S 127.0.0.1:8080 -t webui/public</code></pre>
                                    </div>
                                    <div class="chat-file-card chat-message-file"><?php $renderFileCard($thread['files'][0]); ?></div>
                                <?php endif; ?>
                            </div>
                        </div>
                    </article>
                </div>
            <?php endforeach; ?>
        </div>

        <div class="chat-composer-area">
            <div class="chat-composer-notices">
            <button type="button" class="chat-icon-button chat-live-more" data-chat-restore-archived hidden>Restaurar conversa</button>
            </div>
            <form class="chat-composer" data-chat-composer aria-label="Compor mensagem">
                <div class="chat-draft-files" data-chat-draft-files hidden></div>
                <div class="chat-voice-preview" data-chat-voice-preview hidden>
                    <span class="chat-voice-status"><?= $chatIcon('microphone') ?> Áudio de demonstração</span>
                    <button class="chat-icon-button" type="button" data-chat-cancel-voice aria-label="Cancelar áudio"><?= $chatIcon('close') ?></button>
                    <button class="chat-voice-add" type="button" data-chat-add-voice>Adicionar</button>
                </div>
                <textarea rows="1" data-chat-input aria-label="Mensagem" placeholder="Mensagem…"></textarea>
                <div class="chat-compose-row">
                    <div class="chat-compose-tools chat-compose-tools-end">
                        <input type="file" data-chat-picker multiple hidden>
                        <button class="chat-icon-button" type="button" data-chat-attach aria-label="Anexar arquivos" title="Anexar arquivos"><?= $chatIcon('paperclip') ?></button>
                        <button class="chat-icon-button" type="button" data-chat-voice aria-label="Microfone" title="Prévia de mensagem de áudio"><?= $chatIcon('microphone') ?></button>
                        <button class="chat-send" type="submit" data-chat-send aria-label="Enviar mensagem" title="Enviar mensagem"><?= $chatIcon('send') ?></button>
                    </div>
                </div>
                <div class="chat-drop-overlay" data-chat-drop-overlay hidden><?= $chatIcon('upload') ?><span>Solte para anexar</span></div>
            </form>
        </div>
    </section>

    <section class="chat-details" id="chat-details" aria-labelledby="chat-files-title" data-chat-region="files" tabindex="-1">
        <div class="chat-pane-header chat-section-heading">
            <h2 id="chat-files-title"><span data-chat-files-title>Arquivos</span> <span class="chat-file-count" data-chat-file-count><?= $chatStartsInList ? 0 : count($threads[$initialThread]['files']) ?></span></h2>
            <button class="chat-icon-button" type="button" data-chat-close-files aria-label="Fechar arquivos" title="Fechar arquivos"><?= $chatIcon('close') ?></button>
        </div>
        <div class="chat-details-scroll">
            <?php foreach ($threads as $id => $thread) : ?>
                <div data-chat-files="<?= $escape($id) ?>"<?= !$chatStartsInList && $id === $initialThread ? '' : ' hidden' ?>>
                    <div class="chat-files-list">
                        <?php foreach ($thread['files'] as $file) : ?>
                            <?php if (isset($file['preview'])) : ?>
                                <details class="chat-file-details">
                                    <summary class="chat-file-card"><?php $renderFileCard($file, true); ?></summary>
                                    <pre class="chat-file-preview" tabindex="0" aria-label="Prévia do arquivo"><code><?= $escape($file['preview']) ?></code></pre>
                                </details>
                            <?php else : ?>
                                <div class="chat-file-card"><?php $renderFileCard($file); ?></div>
                            <?php endif; ?>
                        <?php endforeach; ?>
                    </div>
                    <p class="chat-empty" data-chat-files-empty<?= $thread['files'] === [] ? '' : ' hidden' ?>>Nenhum arquivo nesta conversa.</p>
                </div>
            <?php endforeach; ?>
        </div>
    </section>

    <p class="chat-visually-hidden" data-chat-status role="status" aria-live="polite"></p>
    <?php $renderCatalogueMenu(false); ?>
    <?php $renderRenameDialog(); ?>
    <?php $renderLifecycleDialog(); ?>

    <template data-chat-thread-template>
        <?php $renderThread('', ['pinned' => false], false); ?>
    </template>
    <template data-chat-history-template>
        <div class="chat-history" data-chat-history="" hidden><p class="chat-empty" data-chat-history-empty>Escreva uma mensagem para começar.</p></div>
    </template>
    <template data-chat-files-template>
        <div data-chat-files="" hidden><div class="chat-files-list"></div><p class="chat-empty" data-chat-files-empty>Nenhum arquivo nesta conversa.</p></div>
    </template>
    <template data-chat-file-template>
        <div class="chat-file-card"><?php $renderFileCard(['name' => '', 'meta' => '', 'icon' => 'file']); ?></div>
    </template>
    <template data-chat-message-template>
        <article class="chat-message chat-message-user">
            <span class="chat-message-avatar" aria-hidden="true">V</span>
            <div class="chat-message-content">
                <div class="chat-message-meta"><strong>Você</strong><time data-chat-message-time></time></div>
                <div class="chat-message-body"><div data-chat-message-text></div><div class="chat-message-files" data-chat-message-files hidden></div></div>
                <?php $renderUserMessageActions(); ?>
            </div>
        </article>
    </template>
    <?php $renderDraftFileTemplate(); ?>
    <template data-chat-code-template>
        <div class="chat-code">
            <?php $renderCodeHeader(); ?>
            <pre tabindex="0" aria-label="Código"><code></code></pre>
        </div>
    </template>
</div>
