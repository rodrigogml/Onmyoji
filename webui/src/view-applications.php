<?php

declare(strict_types=1);

require_once __DIR__ . '/skin-pwa.php';
?>
<article class="panel mobile-app-card" aria-labelledby="android-title">
    <header>
        <img src="<?= $escape(skinPwaAssetUrl($skin, 'pwa-icon-192.png')) ?>" width="64" height="64" alt="">
        <div>
            <h2 id="android-title">Onmyōji para Android</h2>
            <p>Android 10 ou superior</p>
        </div>
    </header>
    <p>Acesse o painel no celular e converse por voz com seu Shikigami.</p>
    <p class="mobile-app-car"><strong>Android Auto</strong> <span>Experimental</span></p>
    <?php if ($androidPackage !== null) : ?>
        <footer>
            <span>Versão <?= $escape($androidPackage['version']) ?> · <?= $escape($androidPackage['size']) ?></span>
            <a class="primary-button" href="/api/applications/android" download="Onmyoji.apk">
                <?= $icon('download') ?> Baixar APK
            </a>
        </footer>
    <?php else : ?>
        <footer><span>APK indisponível para esta versão do Onmyōji.</span></footer>
    <?php endif; ?>
</article>
