<?php

declare(strict_types=1);

$renderSkillPublication = static function (array $skill) use ($escape): void {
    $status = $skill['enabled'] ? 'Publicação habilitada' : 'Publicação desabilitada';
    ?>
    <div class="skills-publication" data-skill-publication="<?= $escape($skill['id']) ?>">
        <label class="switch-field skills-switch">
            <span>Publicar no workspace</span>
            <input type="checkbox" role="switch" name="enabled" data-skill-switch
                   data-can-enable="<?= $skill['definitionAvailable'] ? '1' : '0' ?>"
                   aria-label="<?= $escape('Publicar ' . $skill['id'] . ' no workspace') ?>"
                   <?= $skill['enabled'] ? ' checked' : '' ?> disabled>
        </label>
        <span class="skills-publication-status" data-skill-status role="status"><?= $escape($status) ?></span>
        <button type="button" class="primary-button secondary-button skills-retry" data-skill-retry hidden>Tentar novamente</button>
    </div>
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
<?php if ($selectedSkillId === null) : ?>
    <?php $renderPageHeader('skills', 'Skills'); ?>
    <div class="workspace-panels skills-catalog" data-skills-list data-skills-publications
         data-revision="<?= $escape($skillState['revision']) ?>" data-csrf="<?= $escape($csrf) ?>">
        <?php foreach ($skillState['skills'] as $skill) :
            $heading = 'skill-' . hash('sha256', $skill['id']);
            ?>
            <section class="panel content-panel" aria-labelledby="<?= $escape($heading) ?>">
                <header class="panel-header skills-panel-heading">
                    <?= $icon('skills') ?>
                    <h2 id="<?= $escape($heading) ?>"><?= $escape($skill['id']) ?></h2>
                    <?php $renderSkillPublication($skill); ?>
                </header>
                <div class="skills-card-detail">
                    <span>Fonte</span>
                    <code><?= $escape('shikigami-skills/' . $skill['source']) ?></code>
                    <?php $renderSkillSourceStatus($skill); ?>
                </div>
                <footer class="form-footer">
                    <a class="primary-button secondary-button"
                       href="?section=skills&amp;skill=<?= $escape(rawurlencode($skill['id'])) ?>"
                       aria-label="<?= $escape('Configurar ' . $skill['id']) ?>">Configurar</a>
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
        <div class="skills-detail" data-skills-publications data-revision="<?= $escape($skillState['revision']) ?>"
             data-csrf="<?= $escape($csrf) ?>"
             <?php if ($selectedSkill['sourceAvailable']) : ?>
                 data-skills-editor data-skill="<?= $escape($selectedSkill['id']) ?>"
                 data-source="<?= $escape($selectedSkill['source']) ?>"
                 data-definition-available="<?= $selectedSkill['definitionAvailable'] ? '1' : '0' ?>"
             <?php endif; ?>>
            <section class="panel content-panel" data-skills-config aria-labelledby="skill-config-title">
                <header class="panel-header skills-panel-heading">
                    <?= $icon('sliders') ?>
                    <h2 id="skill-config-title">Configurações</h2>
                    <?php $renderSkillPublication($selectedSkill); ?>
                </header>
                <div class="skills-config-body">
                    <dl class="detail-list detail-list-plain skills-config-details">
                        <div class="detail-row"><dt>ID de registro</dt><dd><?= $escape($selectedSkill['id']) ?></dd></div>
                        <div class="detail-row"><dt>Fonte</dt><dd><code><?= $escape('shikigami-skills/' . $selectedSkill['source']) ?></code></dd></div>
                        <div class="detail-row"><dt>Definição</dt><dd><?= $selectedSkill['definitionAvailable'] ? 'SKILL.md disponível' : 'SKILL.md indisponível' ?></dd></div>
                        <div class="detail-row"><dt>Publicação</dt><dd>Cópia gerenciada no próximo lançamento ou sincronização do Gateway.</dd></div>
                    </dl>
                    <?php if ($selectedSkill['setupAvailable']) : ?>
                        <p class="skills-source-status">Para configurar os parâmetros próprios, abra a skill no menu de <code>python setupOnmyoji.py</code>.</p>
                    <?php endif; ?>
                    <?php $renderSkillSourceStatus($selectedSkill); ?>
                    <?php if ($selectedSkill['sourceAvailable']) : ?>
                        <details class="skills-metadata" open>
                            <summary>Metadados da definição</summary>
                            <div data-skills-metadata></div>
                        </details>
                    <?php endif; ?>
                </div>
            </section>
            <?php if ($selectedSkill['sourceAvailable']) : ?>
                <section class="panel content-panel skills-file-panel" data-skills-file-panel aria-labelledby="skill-files-title">
                    <header class="panel-header">
                        <?= $icon('file') ?><h2 id="skill-files-title">Arquivos</h2>
                    </header>
                    <div class="skills-file-layout" data-skills-file-layout>
                        <div data-skills-tree></div>
                        <div class="skills-workspace">
                            <div data-skills-tabs></div>
                            <div data-skills-workspace><p class="skills-empty" role="status">Carregando arquivos…</p></div>
                        </div>
                    </div>
                </section>
            <?php endif; ?>
        </div>
    <?php endif; ?>
<?php endif; ?>
