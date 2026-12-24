<?php
declare(strict_types=1);

$shortcutSections = [
    'Geral' => [
        'open-help' => [
            'label' => 'Abrir a ajuda de atalhos',
            'combinations' => ['Control+/', 'Control+?'],
        ],
    ],
    'Conversas' => [
        'archive' => [
            'label' => 'Arquivar a conversa atual',
            'combinations' => ['Control+Shift+A'],
        ],
        'model' => [
            'label' => 'Abrir a escolha do modelo',
            'combinations' => ['Alt+Shift+M'],
        ],
        'type-in-prompt' => [
            'label' => 'Começar a digitar no prompt',
            'description' => 'Digite uma letra, um número ou um símbolo.',
        ],
        'oldest-unread' => [
            'label' => 'Abrir a conversa marcada como não lida há mais tempo',
            'combinations' => ['Alt+Shift+L'],
        ],
    ],
];
?>
<dialog id="keyboard-shortcuts" data-portal-dialog aria-labelledby="keyboard-shortcuts-title">
    <header class="panel-header"><h2 id="keyboard-shortcuts-title">Atalhos de teclado</h2></header>
    <div class="portal-dialog-body shortcuts-sections">
        <?php foreach ($shortcutSections as $sectionLabel => $shortcuts) : ?>
            <h3><?= $escape($sectionLabel) ?></h3>
            <dl class="shortcuts-list">
                <?php foreach ($shortcuts as $action => $shortcut) : ?>
                    <div>
                        <dt><?= $escape($shortcut['label']) ?></dt>
                        <?php if (isset($shortcut['description'])) : ?>
                            <dd><?= $escape($shortcut['description']) ?></dd>
                        <?php else : ?>
                            <dd data-shortcut-action="<?= $escape($action) ?>"
                                data-shortcut-combinations="<?= $escape(implode(' ', $shortcut['combinations'])) ?>">
                                <?php foreach ($shortcut['combinations'] as $index => $combination) : ?>
                                    <?php if ($index > 0) : ?><span>ou</span><?php endif; ?>
                                    <span>
                                        <?php foreach (explode('+', $combination) as $keyIndex => $key) : ?>
                                            <?php if ($keyIndex > 0) : ?> + <?php endif; ?>
                                            <kbd><?= $escape($key === 'Control' ? 'Ctrl' : $key) ?></kbd>
                                        <?php endforeach; ?>
                                    </span>
                                <?php endforeach; ?>
                            </dd>
                        <?php endif; ?>
                    </div>
                <?php endforeach; ?>
            </dl>
        <?php endforeach; ?>
    </div>
    <form class="form-footer" method="dialog">
        <button class="primary-button secondary-button" type="submit" autofocus>Fechar</button>
    </form>
</dialog>
