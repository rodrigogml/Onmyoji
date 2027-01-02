<?php

declare(strict_types=1);

require_once __DIR__ . '/skin-pwa.php';
?>
<div class="android-applications">
    <div class="android-cards">
        <?php foreach (['instance' => $instancePackage, 'universal' => $androidPackage] as $kind => $package) :
            $local = $kind === 'instance';
            if ($local && $package === null) {
                continue;
            }
            $url = $local ? '/api/applications/instance/apk' : '/api/applications/android';
            $image = !$local && skinPwaCustomIcon($skin, 'pwa-icon-192.png')
                ? skinAssetUrl($skin, 'skin-default-logo') : skinPwaAssetUrl($skin, 'pwa-icon-192.png');
            ?>
            <article class="panel mobile-app-card" aria-labelledby="android-<?= $kind ?>">
                <header>
                    <img src="<?= $escape($image) ?>" width="64" height="64" alt="">
                    <div>
                        <h2 id="android-<?= $kind ?>"><?= $local ? $escape($package['name']) : 'Onmyōji para Android' ?></h2>
                        <p><?= $local ? 'Desta instância' : 'Universal' ?> · Android 10 ou superior</p>
                    </div>
                </header>
                <p><?= $local ? 'Acesso direto a ' . $escape($package['origin']) . '.'
                    : 'Escolha o endereço do painel ao abrir o aplicativo.' ?></p>
                <p class="mobile-app-car"><strong>Android Auto</strong> <span>Experimental</span></p>
                <?php if ($package !== null) : ?>
                    <?php if ($local && $package['notes'] !== '') : ?>
                        <details><summary>Novidades desta versão</summary><p><?= $escape($package['notes']) ?></p></details>
                    <?php endif; ?>
                    <footer>
                        <span>Versão <?= $escape($package['version']) ?> · <?= $escape($package['size']) ?><br>
                            <small>Base <?= $escape($package['setupVersion']) ?></small></span>
                        <a class="primary-button<?= !$local && $instancePackage ? ' secondary-button' : '' ?>"
                           href="<?= $url ?>" download="<?= $escape($package['file']) ?>">
                            <?= $icon('download') ?> Baixar APK
                        </a>
                    </footer>
                <?php else : ?>
                    <footer><span>APK indisponível para esta versão do Onmyōji.</span></footer>
                <?php endif; ?>
            </article>
        <?php endforeach; ?>
    </div>
    <div class="android-actions">
        <button type="button" class="primary-button secondary-button" data-android-updates hidden>Atualizações neste aparelho</button>
        <a href="?section=android">Configurar aplicativo da instância</a>
    </div>
    <p role="status" data-android-error hidden></p>
</div>
