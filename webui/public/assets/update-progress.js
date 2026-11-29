(() => {
    if (typeof fetch !== 'function') return;

    const formSelector = 'form[data-update-form]';
    const buttonSelector = 'button[type="submit"]';
    const indicatorSelector = '[data-update-indicator]';
    const panelSelector = '[data-update-panel]';
    const flashRetrySelector = '[data-update-flash-retry]';
    const progressMessages = new WeakMap();
    let pending = null;
    let automaticIndicator = null;
    let submitted = false;

    function showIndicatorLoading(indicator, loading) {
        if (!indicator) return;

        indicator.toggleAttribute('data-update-loading', loading);
        if (loading) indicator.setAttribute('aria-busy', 'true');
        else indicator.removeAttribute('aria-busy');
    }

    function release(operation) {
        operation.button?.removeAttribute('aria-busy');
        for (const button of operation.buttons) button.removeAttribute('aria-disabled');
        if (operation.indicator !== automaticIndicator) showIndicatorLoading(operation.indicator, false);
        pending = null;
    }

    async function checkForUpdates() {
        const indicator = document.querySelector(indicatorSelector);
        if (submitted || !indicator || indicator.hasAttribute('data-update-checked') || document.querySelector(flashRetrySelector)) return;

        automaticIndicator = indicator;
        showIndicatorLoading(indicator, true);
        try {
            const response = await fetch('?section=git&check-update=1', { mode: 'same-origin', redirect: 'error' });
            if (!response.ok || submitted) return;
            const html = await response.text();
            if (submitted) return;

            const page = new DOMParser().parseFromString(html, 'text/html');
            const nextIndicator = page.querySelector(indicatorSelector);
            if (nextIndicator) {
                // A resposta abre a seção Git mesmo quando o usuário está em outra seção.
                const current = indicator.getAttribute('aria-current');
                if (current === null) nextIndicator.removeAttribute('aria-current');
                else nextIndicator.setAttribute('aria-current', current);

                const focused = document.activeElement === indicator;
                indicator.replaceWith(nextIndicator);
                if (focused) nextIndicator.focus({ preventScroll: true });
            }

            const panel = document.querySelector(panelSelector);
            const nextPanel = page.querySelector(panelSelector);
            if (panel && nextPanel) {
                if (document.querySelector(flashRetrySelector)) nextPanel.querySelector('[data-update-status-notice]')?.remove();
                const active = document.activeElement;
                const formTitle = panel.contains(active) ? active.form?.getAttribute('aria-labelledby') : null;
                panel.replaceWith(nextPanel);
                if (formTitle) {
                    const form = [...nextPanel.querySelectorAll(formSelector)]
                        .find((form) => form.getAttribute('aria-labelledby') === formTitle);
                    form?.querySelector(buttonSelector)?.focus({ preventScroll: true });
                }
            }
        } catch {
            // A consulta manual continua disponível se o carregamento em segundo plano falhar.
        } finally {
            automaticIndicator = null;
            if (pending?.indicator !== indicator) showIndicatorLoading(indicator, false);
        }
    }

    document.addEventListener('submit', async (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || !form.matches(formSelector) || event.defaultPrevented) return;
        if (pending) {
            event.preventDefault();
            return;
        }

        const action = form.getAttribute('action');
        const progress = form.querySelector('[data-update-progress]');
        const label = progress?.querySelector('[data-update-progress-label]');
        const spinner = progress?.querySelector('.update-progress-spinner');
        if (!action || !label || !spinner) return;

        event.preventDefault();
        submitted = true;
        const button = event.submitter ?? form.querySelector(buttonSelector);
        const buttons = document.querySelectorAll(`${formSelector} ${buttonSelector}`);
        const indicator = form.elements.namedItem('action')?.value === 'update:refresh' ? document.querySelector(indicatorSelector) : null;
        const operation = { button, buttons, progress, indicator };
        pending = operation;
        showIndicatorLoading(indicator, true);
        for (const button of buttons) button.setAttribute('aria-disabled', 'true');
        button?.setAttribute('aria-busy', 'true');
        if (!progressMessages.has(label)) progressMessages.set(label, label.textContent);
        label.textContent = progressMessages.get(label);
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

    const afterPaint = () => requestAnimationFrame(() => requestAnimationFrame(checkForUpdates));
    if (document.readyState === 'complete') afterPaint();
    else window.addEventListener('load', afterPaint, { once: true });

    window.addEventListener('pageshow', (event) => {
        if (event.persisted && pending) {
            pending.progress.hidden = true;
            release(pending);
        }
    });
})();
