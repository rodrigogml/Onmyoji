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
            $dedicatedUrls = array_filter($app['dedicated_urls'] ?? [], static fn ($url): bool =>
                is_string($url) && preg_match('~\Ahttps://(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::[0-9]{1,5})?\z~Di', $url) === 1);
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
                        <?php foreach ($dedicatedUrls as $url) : ?>
                            <a class="primary-button secondary-button" href="<?= $escape($url) ?>" target="_blank" rel="noopener noreferrer"><?= $escape(substr($url, 8)) ?></a>
                        <?php endforeach; ?>
                    </div>
                <?php else : ?>
                    <p class="miniapps-catalog-note">Aguardando publicação</p>
                <?php endif; ?>
            </li>
        <?php endforeach; ?>
    </ul>
<?php endif; ?>
