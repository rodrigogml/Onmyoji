import { showPortalNotification } from './portal-notifications.js';

(() => {
    document.addEventListener('change', (event) => {
        const hostname = event.target;
        if (!(hostname instanceof HTMLSelectElement) || hostname.name !== 'hostname') return;

        const form = hostname.closest('[data-cloudflare-route-form]');
        if (!form) return;

        const account = hostname.selectedOptions[0]?.dataset.cloudflareAccount;
        const tunnel = form.elements.namedItem('tunnel');
        let eligible = 0;
        for (const option of tunnel.options) {
            if (!option.value) continue;

            const matches = option.dataset.cloudflareAccount === account;
            option.disabled = !matches;
            option.hidden = !matches;
            if (matches) eligible += 1;
        }
        if (tunnel.selectedOptions[0]?.disabled) tunnel.selectedIndex = 0;
        const warning = eligible === 0 ? { kind: 'warning', text: 'A conta desse hostname ainda não tem um túnel cadastrado.' } : null;
        showPortalNotification(warning, { key: 'cloudflare-route-no-tunnel', toFocus: hostname });
    });
})();
