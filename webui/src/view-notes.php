<?php

declare(strict_types=1);

$renderPageHeader('file', 'Notas');
?>
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills.css')) ?>">
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor.css')) ?>">
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor-tools.css')) ?>">
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('notes.css')) ?>">
<section class="notes-workspace" data-notes-workspace data-csrf="<?= $escape($csrf) ?>"
         data-note="<?= $escape($selectedNote) ?>" data-trash="<?= $notesTrash ? '1' : '0' ?>"
         data-notes-location="<?= $escape($notesTrash ? 'lixeira' : $selectedNote) ?>">
    <aside class="notes-sidebar" aria-label="Biblioteca de Notas">
        <div class="notes-actions">
            <button type="button" class="primary-button" data-notes-create>Nova nota</button>
            <button type="button" class="primary-button secondary-button" data-notes-mcp>MCP de Notas</button>
            <a class="primary-button secondary-button" href="?section=notas&amp;notas_view=lixeira"<?= $notesTrash ? ' aria-current="page"' : '' ?>>Lixeira</a>
        </div>
        <form class="notes-search" role="search" data-notes-search>
            <label for="notes-query">Buscar nas notas</label>
            <div class="notes-actions">
                <input id="notes-query" type="search" maxlength="200" placeholder="Título ou conteúdo">
                <button type="submit" class="primary-button secondary-button">Buscar</button>
            </div>
        </form>
        <p class="notes-path" data-notes-pending-total hidden></p>
        <nav aria-label="Páginas de Notas" data-notes-tree></nav>
    </aside>
    <div class="notes-main">
        <a class="primary-button secondary-button notes-mobile-back" href="?section=notas">Voltar à biblioteca</a>
        <p class="notes-status" data-notes-status role="status">Carregando Notas…</p>
        <div class="notes-document" data-notes-document></div>
    </div>
</section>
