<?php

declare(strict_types=1);

?>
<?php if ($miniAppsCatalogError !== null) : ?>
    <p class="panel miniapps-catalog-empty" role="status"><?= $escape($miniAppsCatalogError) ?></p>
<?php elseif ($miniAppsCatalog === []) : ?>
    <p class="panel miniapps-catalog-empty">O catálogo está vazio. Peça ao Shikigami para criar e publicar um Mini App.</p>
<?php else : ?>
    <ul class="miniapps-catalog" aria-label="Aplicativos desta instância">
        <?php foreach ($miniAppsCatalog as $app) :
            $slug = $app['slug'];
            $published = ($app['state'] ?? null) === 'published';
            $externalEnabled = ($app['external_enabled'] ?? null) === true;
            $externalUrl = $externalEnabled && ($app['external_available'] ?? null) === true
                ? webMiniAppsExternalUrl($app['external_url'] ?? null, $slug) : null;
            ?>
            <li class="panel miniapps-catalog-card">
                <div>
                    <p class="miniapps-catalog-kind"><?= ($app['kind'] ?? null) === 'backend' ? 'Aplicação web' : 'Site estático' ?></p>
                    <h2><?= $escape($app['title']) ?></h2>
                    <?php if (is_string($app['description'] ?? null) && $app['description'] !== '') : ?>
                        <p class="miniapps-catalog-description"><?= $escape($app['description']) ?></p>
                    <?php endif; ?>
                </div>
                <?php if ($published) : ?>
                    <div class="miniapps-catalog-actions">
                        <a class="primary-button" href="/apps/<?= $escape($slug) ?>">Abrir</a>
                        <?php if ($externalUrl !== null) : ?>
                            <a class="primary-button secondary-button" href="<?= $escape($externalUrl) ?>" target="_blank" rel="noopener noreferrer">Abrir link externo</a>
                        <?php endif; ?>
                    </div>
                    <?php if ($externalEnabled && $externalUrl === null) : ?>
                        <p class="miniapps-catalog-note">A publicação externa aguarda a conexão do túnel.</p>
                    <?php endif; ?>
                    <form class="miniapps-catalog-publish" method="post" action="<?= $escape($sectionUrl('apps')) ?>" data-portal-form>
                        <input type="hidden" name="csrf" value="<?= $escape($csrf) ?>">
                        <input type="hidden" name="revision" value="<?= $escape($app['active_release'] ?? '') ?>">
                        <input type="hidden" name="action" value="apps:set-external">
                        <input type="hidden" name="slug" value="<?= $escape($slug) ?>">
                        <input type="hidden" name="exposure" value="<?= $externalEnabled ? 'disable' : 'enable' ?>">
                        <?php if (!$externalEnabled) : ?>
                            <label><input type="checkbox" name="confirm" value="1" required> Disponibilizar para qualquer pessoa com o link</label>
                        <?php endif; ?>
                        <button class="primary-button secondary-button" type="submit">
                            <?= $externalEnabled ? 'Desativar link externo' : 'Ativar link externo' ?>
                        </button>
                    </form>
                <?php else : ?>
                    <p class="miniapps-catalog-note">Aguardando publicação</p>
                <?php endif; ?>
            </li>
        <?php endforeach; ?>
    </ul>
<?php endif; ?>
