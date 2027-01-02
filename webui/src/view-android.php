<?php

declare(strict_types=1);

require_once __DIR__ . '/skin-pwa.php';
require_once __DIR__ . '/applications.php';
?>
<div class="android-admin" data-android-admin data-csrf="<?= $escape($csrf) ?>">
    <section class="panel android-summary">
        <div class="android-actions">
            <img src="<?= $escape(skinPwaAssetUrl($skin, 'pwa-icon-192.png')) ?>" width="60" height="60" alt="">
            <div>
                <h2><?= $escape($interfaceName) ?></h2>
                <p data-android="published">Consultando a publicação…</p>
            </div>
            <a href="?section=aplicativos">Ver aplicativos</a>
            <button type="button" class="primary-button secondary-button" data-action="status">Atualizar</button>
        </div>
        <a href="<?= $escape(ANDROID_BUNDLE_URL) ?>" data-android="bundle" download hidden>Baixar AAB para testes no Google Play</a>
        <p data-android="outdated" hidden>Há mudanças para incorporar à próxima versão do aplicativo.</p>
        <div class="android-job" role="status">
            <progress aria-label="Operação Android em andamento" data-android="progress" hidden></progress>
            <span data-android="stage"></span>
        </div>
        <details data-android="details" hidden>
            <summary>Registro da operação</summary>
            <pre data-android="log"></pre>
        </details>
        <p data-android="message" role="status" hidden></p>
    </section>
    <fieldset class="workspace-panels" data-android="controls" disabled aria-label="Aplicativo da instância">
        <section class="panel">
            <header class="panel-header"><?= $icon('globe') ?><h2>Conexão e atualização</h2></header>
            <div class="form-fields">
                <label class="form-field">
                    <span>Endereço HTTPS do painel</span>
                    <select data-android="origin" required></select>
                    <span class="form-field-hint">Use um endereço público do painel com acesso verificado.</span>
                </label>
                <p data-android="migration" hidden>Ao trocar de endereço, baixe o APK uma vez pelo novo painel e instale-o manualmente nos aparelhos existentes. Mantenha a identidade de assinatura atual para atualizar o aplicativo.</p>
                <div class="android-actions"><a href="?section=hosts">Gerenciar hosts</a><a href="?section=skin">Editar nome, cores e imagens</a></div>
                <label class="form-field"><span>Quando houver mudanças</span>
                    <select data-android="policy">
                        <option value="prepare">Preparar e aguardar publicação</option>
                        <option value="publish">Preparar e publicar automaticamente</option>
                        <option value="manual">Somente compilação manual</option>
                    </select>
                    <span class="form-field-hint">A automação começa após a primeira compilação. A publicação automática também se aplica às compilações manuais.</span>
                </label>
                <button type="button" class="primary-button" data-action="save">Salvar configurações</button>
                <details>
                    <summary>Validação externa do endereço</summary>
                    <div class="android-validation">
                        <p>Se o servidor não acessa o endereço público, gere um link para o host salvo. Abra-o em um navegador fora da rede do servidor e confirme aqui em até 2 minutos.</p>
                        <button type="button" class="primary-button secondary-button" data-action="probe">Gerar link</button>
                        <div data-android="proof" hidden>
                            <a data-android="link" target="_blank" rel="noopener noreferrer"></a>
                            <div class="android-actions">
                                <button type="button" class="primary-button secondary-button" data-android="copy">Copiar link</button>
                                <button type="button" class="primary-button" data-action="confirm">Confirmar acesso</button>
                            </div>
                        </div>
                        <p data-android="validation" role="status"></p>
                    </div>
                </details>
            </div>
        </section>
        <section class="panel">
            <header class="panel-header"><?= $icon('terminal') ?><h2>Ambiente de compilação</h2></header>
            <div class="form-fields">
                <ul data-android="components" class="android-list"></ul>
                <div data-android="setup">
                    <p>O preparo baixa e instala os componentes necessários nesta instância. Consulte as licenças de
                        <a href="https://developer.android.com/studio/terms" rel="noopener noreferrer" target="_blank">Android SDK</a>,
                        <a href="https://github.com/openjdk/jdk/blob/master/LICENSE" rel="noopener noreferrer" target="_blank">OpenJDK</a>,
                        <a href="https://github.com/gradle/gradle/blob/master/LICENSE" rel="noopener noreferrer" target="_blank">Gradle</a> e
                        <a href="https://github.com/alphacep/vosk-api/blob/master/COPYING" rel="noopener noreferrer" target="_blank">Vosk</a>.</p>
                    <label><input type="checkbox" data-android="licenses"> Li e aceito as licenças aplicáveis.</label>
                    <button type="button" class="primary-button" data-action="prepare">Preparar ambiente</button>
                </div>
                <strong data-android="ready" hidden>Ambiente pronto para compilar</strong>
            </div>
        </section>
        <section class="panel">
            <header class="panel-header"><?= $icon('phone') ?><h2>Compilação manual</h2></header>
            <div class="form-fields">
                <label class="form-field"><span>Incremento de versão</span>
                    <select data-android="bump">
                        <option value="patch">Revisão · correções</option>
                        <option value="minor">Menor · novos recursos</option>
                        <option value="major">Maior · mudanças incompatíveis</option>
                    </select>
                </label>
                <label class="form-field"><span>Novidades da versão</span>
                    <textarea data-android="notes" rows="3" maxlength="1000" placeholder="O que mudou nesta versão?"></textarea>
                </label>
                <label><input type="checkbox" data-android="store"> Gerar também um AAB para testes no Google Play</label>
                <p class="form-field-hint" data-android="build-hint"></p>
                <button type="button" class="primary-button" data-action="build">Gerar APK</button>
            </div>
        </section>
        <section class="panel">
            <header class="panel-header"><?= $icon('update') ?><h2>Publicação</h2></header>
            <div class="form-fields">
                <p data-android="candidate"></p>
                <div data-android="review" hidden>
                    <p data-android="changes"></p>
                    <small data-android="digest"></small>
                    <p>Confira a versão e o endereço antes de disponibilizar o aplicativo em Ferramentas → Aplicativos.</p>
                    <button type="button" class="primary-button" data-action="publish">Publicar versão</button>
                </div>
                <h3>Histórico</h3>
                <p class="form-field-hint">Retomar uma versão gera outra revisão assinada, com código de versão maior. Confira a revisão antes de publicá-la.</p>
                <ul data-android="history" class="android-list"></ul>
            </div>
        </section>
        <section class="panel android-signing">
            <header class="panel-header"><?= $icon('safe') ?><h2>Identidade de assinatura</h2></header>
            <div class="form-fields">
                <p data-android="identity"></p>
                <p>Guarde uma cópia protegida e a senha em locais separados. A mesma identidade é necessária para atualizar os aplicativos já instalados.</p>
                <div class="android-vault">
                    <details data-android="backup">
                        <summary>Criar cópia de segurança</summary>
                        <label class="form-field"><span>Nova senha de 12 a 256 caracteres</span>
                            <input data-android="new-password" type="password" autocomplete="new-password" minlength="12" maxlength="256" required>
                        </label>
                        <label class="form-field"><span>Repetir senha</span>
                            <input data-android="confirm" type="password" autocomplete="new-password" maxlength="256" required>
                        </label>
                        <button type="button" class="primary-button secondary-button" data-action="backup">Baixar cópia criptografada</button>
                    </details>
                    <details>
                        <summary>Restaurar identidade</summary>
                        <label class="form-field"><span>Arquivo da cópia criptografada</span>
                            <input type="file" data-android="file" required>
                        </label>
                        <label class="form-field"><span>Senha da cópia</span>
                            <input data-android="password" type="password" autocomplete="off" minlength="12" maxlength="256" required>
                        </label>
                        <button type="button" class="primary-button secondary-button" data-action="restore">Restaurar identidade</button>
                    </details>
                </div>
            </div>
        </section>
    </fieldset>
    <dialog data-android="confirm-dialog" aria-labelledby="android-confirm-title" class="panel">
        <h2 id="android-confirm-title">Confirmar operação</h2>
        <p data-android="question"></p>
        <div class="android-actions">
            <button class="primary-button secondary-button" data-android="cancel" type="button" autofocus>Cancelar</button>
            <button class="primary-button" data-android="proceed" type="button">Confirmar</button>
        </div>
    </dialog>
</div>
