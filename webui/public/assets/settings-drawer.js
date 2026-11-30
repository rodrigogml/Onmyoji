(() => {
    const shell = document.querySelector('[data-settings-shell]');
    if (!shell) return;

    const drawer = shell.querySelector('[data-settings-drawer]');
    const toggle = shell.querySelector('[data-settings-toggle]');
    const close = drawer?.querySelector('[data-settings-close]');
    const backdrop = shell.querySelector('[data-settings-backdrop]');
    if (!drawer || !toggle || !close || !backdrop) return;

    const mobile = window.matchMedia('(max-width: 820px)');
    let chat = shell.classList.contains('chat-shell');
    const preference = () => chat ? 'onmyoji.settings-drawer.desktop.chat' : 'onmyoji.settings-drawer.desktop';
    const background = [shell.querySelector('.topbar'), shell.querySelector('#main-content'), document.querySelector('.skip-link')]
        .filter(Boolean);
    const previousInert = new Map();
    let desktopOpen = readPreference(!chat);
    let mobileOpen = false;
    let modal = false;

    function readPreference(fallback) {
        try {
            const stored = window.localStorage.getItem(preference());
            return stored === null ? fallback : stored === 'open';
        } catch {
            return fallback;
        }
    }

    function isOpen() {
        return mobile.matches ? mobileOpen : desktopOpen;
    }

    function setOpen(open) {
        if (mobile.matches) {
            mobileOpen = open;
        } else {
            desktopOpen = open;
            try {
                window.localStorage.setItem(preference(), open ? 'open' : 'closed');
            } catch {
                // O controle continua disponível quando o navegador bloqueia o armazenamento.
            }
        }
        render();
    }

    function focusableControls() {
        return [...drawer.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')]
            .filter((element) => element.tabIndex >= 0 && !element.matches(':disabled') && element.getClientRects().length
                && window.getComputedStyle(element).visibility === 'visible');
    }

    function focusDrawer() {
        (focusableControls()[0] ?? drawer).focus({ preventScroll: true });
    }

    function render() {
        const open = isOpen();
        const wasModal = modal;
        const focusedInside = drawer.contains(document.activeElement);
        modal = mobile.matches && open;

        if (wasModal && !modal) {
            for (const [element, inert] of previousInert) element.inert = inert;
            previousInert.clear();
        }

        document.documentElement.toggleAttribute('data-settings-modal', modal);
        shell.toggleAttribute('data-settings-open', open);
        toggle.setAttribute('aria-expanded', String(open));
        backdrop.inert = !modal;

        if (!open && (wasModal || focusedInside)) toggle.focus({ preventScroll: true });
        drawer.inert = !open;
        if (open) drawer.removeAttribute('aria-hidden');
        else drawer.setAttribute('aria-hidden', 'true');

        if (modal) {
            drawer.setAttribute('role', 'dialog');
            drawer.setAttribute('aria-modal', 'true');
            if (!wasModal) {
                focusDrawer();
                for (const element of background) {
                    previousInert.set(element, element.inert);
                    element.inert = true;
                }
            }
        } else {
            drawer.removeAttribute('role');
            drawer.removeAttribute('aria-modal');
        }
    }

    toggle.addEventListener('click', () => setOpen(!isOpen()));
    document.addEventListener('portal:section', () => {
        const nextChat = shell.classList.contains('chat-shell');
        if (nextChat !== chat) {
            chat = nextChat;
            desktopOpen = readPreference(!chat);
        }
        mobileOpen = false;
        render();
    });
    close.addEventListener('click', () => setOpen(false));
    backdrop.addEventListener('click', () => {
        if (modal) setOpen(false);
    });

    document.addEventListener('keydown', (event) => {
        if (!modal || event.defaultPrevented) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            setOpen(false);
        } else if (event.key === 'Tab') {
            const controls = focusableControls();
            const first = controls[0];
            const last = controls.at(-1);
            const active = document.activeElement;
            if (!controls.includes(active) || (event.shiftKey ? active === first : active === last)) {
                event.preventDefault();
                (event.shiftKey ? last ?? drawer : first ?? drawer).focus({ preventScroll: true });
            }
        }
    });

    document.addEventListener('focusin', (event) => {
        if (modal && !drawer.contains(event.target)) focusDrawer();
    });

    mobile.addEventListener('change', () => {
        mobileOpen = false;
        render();
    });
    window.addEventListener('pageshow', (event) => {
        if (!event.persisted) return;
        desktopOpen = readPreference(desktopOpen);
        mobileOpen = false;
        render();
    });

    drawer.tabIndex = -1;
    close.hidden = false;
    toggle.disabled = false;
    render();
    shell.setAttribute('data-settings-ready', '');
})();
