<?php

declare(strict_types=1);

$updateChangeLabel = static fn (string $flag): string => match ($flag) {
    'M' => 'Modificado',
    'A' => 'Adicionado',
    'D' => 'Excluído',
    'R' => 'Renomeado',
    'C' => 'Copiado',
    'T' => 'Tipo alterado',
    'U' => 'Em conflito',
    '?' => 'Não rastreado',
    '', ' ' => '—',
    default => $flag,
};
$renderDataTable(
    ['Caminho', 'Preparado', 'Diretório de trabalho'],
    static function () use ($update, $updateChangeLabel, $escape): void { ?>
        <?php foreach ($update['localChanges'] as $change) : ?>
            <tr data-update-local-path>
                <th scope="row">
                    <code><?= $escape($change['path']) ?></code>
                    <?php if (!empty($change['originalPath'])) : ?>
                        <small>Origem <code><?= $escape($change['originalPath']) ?></code></small>
                    <?php endif; ?>
                </th>
                <td><?= $escape($updateChangeLabel($change['staged'])) ?></td>
                <td><?= $escape($updateChangeLabel($change['untracked'] ? '?' : $change['unstaged'])) ?></td>
            </tr>
        <?php endforeach; ?>
    <?php },
    caption: 'Alterações encontradas pelo Git',
    classes: 'update-local-changes',
    data: ['update-local-changes' => null],
);
