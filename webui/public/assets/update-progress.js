(() => {
    if (typeof fetch !== 'function') return;

    const forms = document.querySelectorAll('form[data-update-form]');
    const buttons = document.querySelectorAll('form[data-update-form] button[type="submit"]');
    let pending = null;

    function release(operation) {
        operation.button?.removeAttribute('aria-busy');
        for (const button of buttons) button.removeAttribute('aria-disabled');
        pending = null;
    }

    for (const form of forms) {
        const action = form.getAttribute('action');
        const progress = form.querySelector('[data-update-progress]');
        const label = progress.querySelector('[data-update-progress-label]');
        const spinner = progress.querySelector('.update-progress-spinner');
        const message = label.textContent;

        form.addEventListener('submit', async (event) => {
            if (event.defaultPrevented) return;
            event.preventDefault();
            if (pending) return;

            const button = event.submitter ?? form.querySelector('button[type="submit"]');
            const operation = { button, progress };
            pending = operation;
            for (const button of buttons) button.setAttribute('aria-disabled', 'true');
            button?.setAttribute('aria-busy', 'true');
            label.textContent = message;
            spinner.hidden = false;
            progress.hidden = false;

            try {
                const response = await fetch(action, {
                    method: 'POST',
                    mode: 'same-origin',
                    body: new URLSearchParams(new FormData(form, event.submitter)),
                    redirect: 'manual',
                });
                if (pending !== operation) return;
                if (response.type === 'opaqueredirect') {
                    // O PHP já registrou o resultado para a próxima abertura da tela.
                    window.location.reload();
                    return;
                }
            } catch {
                if (pending !== operation) return;
            }

            release(operation);
            spinner.hidden = true;
            label.textContent = 'Não foi possível confirmar o resultado. Confira o estado antes de tentar novamente.';
        });
    }

    window.addEventListener('pageshow', () => {
        if (pending) {
            pending.progress.hidden = true;
            release(pending);
        }
    });
})();
