(() => {
    if (!window.isSecureContext) return;

    const installButton = document.querySelector('[data-pwa-install]');
    let installPrompt;

    window.addEventListener('beforeinstallprompt', (event) => {
        event.preventDefault();
        installPrompt = event;
        installButton.hidden = false;
    });

    window.addEventListener('appinstalled', () => {
        installPrompt = undefined;
        installButton.hidden = true;
    });

    installButton.addEventListener('click', async () => {
        const prompt = installPrompt;
        if (!prompt) return;
        installPrompt = undefined;
        installButton.hidden = true;

        try {
            await prompt.prompt();
        } catch (error) {
            console.warn('Falha ao abrir a instalação do Onmyōji.', error);
        }
    });

    if ('serviceWorker' in navigator) {
        navigator.serviceWorker.register('/service-worker.js').catch((error) => {
            console.warn('Falha ao registrar o modo offline do Onmyōji.', error);
        });
    }
})();
