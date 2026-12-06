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
        const controlled = Boolean(navigator.serviceWorker.controller);
        navigator.serviceWorker.register('/service-worker.js', { type: 'module' })
            .then((registration) => controlled ? registration.update() : undefined)
            .catch((error) => {
                console.warn('Falha ao atualizar o modo offline do Onmyōji.', error);
            });
    }
})();
