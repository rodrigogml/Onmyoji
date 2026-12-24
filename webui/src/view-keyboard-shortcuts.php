<?php
declare(strict_types=1);

$navigationShortcuts = [
    'C' => ['section' => 'conversas', 'label' => 'Conversas', 'description' => 'Abrir a lista de conversas'],
    'T' => ['section' => 'tarefas', 'label' => 'Tarefas', 'description' => 'Abrir o painel de tarefas'],
    'N' => ['section' => 'notas', 'label' => 'Notas', 'description' => 'Abrir a biblioteca de notas'],
];
$navigationCombination = 'Alt+G';
$shortcutSections = [
    'Geral' => [
        'open-help' => [
            'label' => 'Abrir a ajuda de atalhos',
            'combinations' => ['Control+/', 'Control+?'],
        ],
    ],
    'Conversas' => [
        'paste-text' => [
            'label' => 'Colar texto direto no prompt',
            'combinations' => ['Control+Shift+V'],
        ],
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
        'new-conversation' => [
            'label' => 'Iniciar uma nova conversa',
            'combinations' => ['Alt+Shift+O'],
        ],
        'new-conversation-learning-off' => [
            'label' => 'Iniciar uma nova conversa com o aprendizado desligado',
            'combinations' => ['Alt+Shift+N'],
        ],
    ],
    'Navegação' => [
        'open-navigation' => [
            'label' => 'Abrir o menu de navegação',
            'combinations' => [$navigationCombination],
        ],
    ],
];
foreach ($navigationShortcuts as $key => $destination) {
    $shortcutSections['Navegação'][$destination['section']] = [
        'label' => $destination['label'],
        'combinations' => [$navigationCombination],
        'then' => $key,
    ];
}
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
                            <dd<?php if (!isset($shortcut['then'])) : ?> data-shortcut-action="<?= $escape($action) ?>"
                                data-shortcut-combinations="<?= $escape(implode(' ', $shortcut['combinations'])) ?>"<?php endif; ?>>
                                <?php foreach ($shortcut['combinations'] as $index => $combination) : ?>
                                    <?php if ($index > 0) : ?><span>ou</span><?php endif; ?>
                                    <span>
                                        <?php foreach (explode('+', $combination) as $keyIndex => $key) : ?>
                                            <?php if ($keyIndex > 0) : ?> + <?php endif; ?>
                                            <kbd><?= $escape($key === 'Control' ? 'Ctrl' : $key) ?></kbd>
                                        <?php endforeach; ?>
                                    </span>
                                <?php endforeach; ?>
                                <?php if (isset($shortcut['then'])) : ?>
                                    <span>depois</span> <kbd><?= $escape($shortcut['then']) ?></kbd>
                                <?php endif; ?>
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

<dialog id="keyboard-navigation" data-portal-dialog aria-labelledby="keyboard-navigation-title"
        aria-describedby="keyboard-navigation-hint">
    <div class="keyboard-navigation-panel">
        <h2 id="keyboard-navigation-title">Ir para</h2>
        <p id="keyboard-navigation-hint">Use ↑ ↓ e Enter ou pressione a letra do destino.</p>
        <ul>
            <?php foreach ($navigationShortcuts as $key => $destination) : ?>
                <li>
                    <a href="<?= $escape($sectionUrl($destination['section'])) ?>" data-navigation-key="<?= $escape($key) ?>"
                       aria-keyshortcuts="<?= $escape($key) ?>"<?= $key === array_key_first($navigationShortcuts) ? ' autofocus' : '' ?>>
                        <kbd aria-hidden="true"><?= $escape($key) ?></kbd>
                        <span>
                            <strong><?= $escape($destination['label']) ?></strong>
                            <span><?= $escape($destination['description']) ?></span>
                        </span>
                    </a>
                </li>
            <?php endforeach; ?>
        </ul>
    </div>
</dialog>
