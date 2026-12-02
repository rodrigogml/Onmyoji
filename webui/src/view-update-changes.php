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
?>
<table data-update-local-changes class="update-local-changes">
    <caption>Alterações encontradas pelo Git</caption>
    <thead>
        <tr><th scope="col">Caminho</th><th scope="col">Preparado</th><th scope="col">Diretório de trabalho</th></tr>
    </thead>
    <tbody>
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
    </tbody>
</table>
