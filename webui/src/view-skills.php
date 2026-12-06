<?php

declare(strict_types=1);

$renderSkillSwitch = static function (array $skill) use ($escape): void {
    ?>
    <input type="checkbox" role="switch" name="enabled" class="skills-card-switch" data-skill-switch
           data-can-enable="<?= $skill['definitionAvailable'] ? '1' : '0' ?>"
           aria-label="<?= $escape('Publicar ' . $skill['id'] . ' no workspace') ?>"
           <?= $skill['enabled'] ? ' checked' : '' ?> disabled>
    <?php
};

$renderSkillPublicationFeedback = static function (array $skill) use ($escape): void {
    $status = $skill['enabled'] ? 'Publicação habilitada' : 'Publicação desabilitada';
    ?>
    <span class="skills-publication-status" data-skill-status role="status"><?= $escape($status) ?></span>
    <button type="button" class="primary-button secondary-button skills-retry" data-skill-retry hidden>Tentar novamente</button>
    <?php
};

$renderSkillSourceStatus = static function (array $skill): void {
    if (!$skill['sourceAvailable']) : ?>
        <p class="skills-source-status">A pasta da fonte está indisponível nesta instância.</p>
    <?php elseif (!$skill['definitionAvailable']) : ?>
        <p class="skills-source-status">Adicione um SKILL.md na raiz da fonte para habilitar a publicação.</p>
    <?php endif;
};
?>
<link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills.css')) ?>">
<?php if ($portalResponse !== null) : ?>
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-diff.css')) ?>" data-skills-diff-style>
<?php endif; ?>
<?php if ($selectedSkill !== null && $selectedSkill['sourceAvailable']) : ?>
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-editor-tools.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-tree-menu.css')) ?>">
    <link rel="stylesheet" href="<?= $escape('/' . $versionedAsset('skills-review.css')) ?>">
<?php endif; ?>
<?php if ($selectedSkillId === null) : ?>
    <header class="workspace-header page-header skills-list-heading">
        <?= $icon('skills') ?>
        <h1>Skills</h1>
        <button class="primary-button" type="button" data-skills-create disabled>Nova skill</button>
    </header>
    <div class="workspace-panels skills-catalog" data-skills-list data-skills-publications
         data-revision="<?= $escape($skillState['revision']) ?>" data-csrf="<?= $escape($csrf) ?>">
        <?php foreach ($skillState['skills'] as $skill) :
            $heading = 'skill-' . hash('sha256', $skill['id']);
            ?>
            <section class="panel content-panel" aria-labelledby="<?= $escape($heading) ?>"
                         data-skill-publication="<?= $escape($skill['id']) ?>">
                <header class="panel-header skills-card-heading">
                    <?= $icon('skills') ?>
                    <h2 id="<?= $escape($heading) ?>"><?= $escape($skill['id']) ?></h2>
                    <?php $renderSkillSwitch($skill); ?>
                </header>
                <div class="skills-card-detail">
                    <dl class="skills-card-source">
                        <dt>Fonte</dt><dd><code><?= $escape('shikigami-skills/' . $skill['source']) ?></code></dd>
                    </dl>
                    <div class="skills-card-metadata" data-skills-metadata>
                        <?php if ($skill['definitionAvailable']) : ?>
                            <p class="skills-metadata-status" role="status">Carregando metadados…</p>
                        <?php endif; ?>
                    </div>
                    <?php $renderSkillSourceStatus($skill); ?>
                    <?php $renderSkillPublicationFeedback($skill); ?>
                </div>
                <footer class="form-footer skills-card-actions">
                    <button class="primary-button secondary-button" type="button" data-skills-edit-metadata disabled>Editar metadados</button>
                    <a class="primary-button secondary-button"
                       href="?section=skills&amp;skill=<?= $escape(rawurlencode($skill['id'])) ?>"
                       aria-label="<?= $escape('Arquivos de ' . $skill['id']) ?>">Arquivos</a>
                </footer>
            </section>
        <?php endforeach; ?>
        <?php if ($skillState['skills'] === [] && !isset($skillState['error'])) : ?>
            <p class="skills-empty">Nenhuma skill registrada nesta instância.</p>
        <?php endif; ?>
    </div>
<?php else : ?>
    <nav class="skills-back" aria-label="Navegação de Skills">
        <a href="?section=skills"><?= $icon('arrow-left') ?><span>Voltar para Skills</span></a>
    </nav>
    <?php if ($selectedSkill === null) : ?>
        <?php $renderPageHeader('skills', 'Skill indisponível'); ?>
        <p class="skills-empty" role="status">A skill solicitada está fora do catálogo atual da instância.</p>
    <?php else : ?>
        <?php $renderPageHeader('skills', $selectedSkill['id']); ?>
        <?php if ($selectedSkill['sourceAvailable']) : ?>
            <section class="panel content-panel skills-file-panel" data-skills-editor data-skills-file-panel
                     data-skill="<?= $escape($selectedSkill['id']) ?>" data-csrf="<?= $escape($csrf) ?>"
                     data-source="<?= $escape($selectedSkill['source']) ?>" aria-labelledby="skill-files-title">
                <header class="panel-header">
                    <?= $icon('file') ?><h2 id="skill-files-title">Arquivos</h2>
                </header>
                <div class="skills-file-layout" data-skills-file-layout>
                    <div data-skills-tree></div>
                    <div class="skills-workspace" data-skills-workspace></div>
                </div>
            </section>
        <?php else : ?>
            <?php $renderSkillSourceStatus($selectedSkill); ?>
        <?php endif; ?>
    <?php endif; ?>
<?php endif; ?>
