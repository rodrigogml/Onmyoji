(() => {
    const shell = document.querySelector('[data-settings-shell]');
    if (!shell) return;

    const drawer = shell.querySelector('[data-settings-drawer]');
    const toggle = shell.querySelector('[data-settings-toggle]');
    const close = drawer?.querySelector('[data-settings-close]');
    const backdrop = shell.querySelector('[data-settings-backdrop]');
    const edge = shell.querySelector('[data-settings-edge]');
    const title = drawer?.querySelector('[data-settings-title]');
    const next = drawer?.querySelector('[data-settings-next]');
    const back = drawer?.querySelector('[data-settings-back]');
    if (!drawer || !toggle || !close || !backdrop || !title || !next || !back) return;

    const mobile = window.matchMedia('(max-width: 820px)');
    const views = [...drawer.querySelectorAll('[data-drawer-view]')];
    const initialView = drawer.dataset.settingsView === 'settings' ? 'settings' : 'main';
    let chat = shell.classList.contains('chat-shell');
    const preference = () => chat ? 'onmyoji.settings-drawer.desktop.chat' : 'onmyoji.settings-drawer.desktop';
    const background = [shell.querySelector('.topbar'), shell.querySelector('#main-content'), document.querySelector('.skip-link')]
        .filter(Boolean);
    const previousInert = new Map();
    let desktopOpen = initialView === 'settings' || readPreference(!chat);
    let mobileOpen = initialView === 'settings';
    let modal = false;
    let edgeGesture;

    const pressTime = 300;
    const pressTolerance = 10;
    const previewWidth = 28;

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

    function cancelEdgeGesture() {
        const gesture = edgeGesture;
        if (!gesture) return;
        edgeGesture = undefined;
        clearTimeout(gesture.timer);
        shell.removeAttribute('data-settings-preview');
        shell.style.removeProperty('--settings-preview-width');
        if (edge.hasPointerCapture(gesture.id)) edge.releasePointerCapture(gesture.id);
    }

    function previewEdge(gesture, distance = 0) {
        const exposed = Math.min(gesture.width, previewWidth + Math.max(0, distance));
        shell.style.setProperty('--settings-preview-width', `${exposed}px`);
        shell.setAttribute('data-settings-preview', '');
    }

    function beginEdgeGesture(event) {
        if (!mobile.matches || isOpen() || edgeGesture || !event.isPrimary || event.button !== 0
            || document.querySelector('dialog:modal')) return;
        event.preventDefault();
        const gesture = { id: event.pointerId, x: event.clientX, y: event.clientY, width: drawer.offsetWidth, active: false };
        edge.setPointerCapture(event.pointerId);
        edgeGesture = gesture;
        gesture.timer = setTimeout(() => {
            gesture.active = true;
            previewEdge(gesture);
        }, pressTime);
    }

    function moveEdgeGesture(event) {
        const gesture = edgeGesture;
        if (gesture?.id !== event.pointerId) return;
        const distance = event.clientX - gesture.x;
        const vertical = Math.abs(event.clientY - gesture.y);
        if (!gesture.active) {
            if (Math.hypot(distance, vertical) > pressTolerance) cancelEdgeGesture();
            return;
        }
        if (vertical > Math.max(18, Math.abs(distance) * 1.2)) cancelEdgeGesture();
        else previewEdge(gesture, distance);
    }

    function finishEdgeGesture(event) {
        const gesture = edgeGesture;
        if (gesture?.id !== event.pointerId) return;
        if (event.type === 'pointerup' && gesture.active && event.clientX - gesture.x >= Math.min(72, gesture.width / 3)) {
            setView('main');
            setOpen(true);
        }
        cancelEdgeGesture();
    }

    function focusableControls() {
        return [...drawer.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')]
            .filter((element) => element.tabIndex >= 0 && !element.matches(':disabled') && !element.closest('[hidden]')
                && element.getClientRects().length && window.getComputedStyle(element).visibility === 'visible');
    }

    function focusDrawer() {
        (focusableControls()[0] ?? drawer).focus({ preventScroll: true });
    }

    function setView(view, moveFocus = false) {
        const settings = view === 'settings';
        drawer.dataset.settingsView = view;
        title.textContent = settings ? title.dataset.settingsSecondaryTitle : title.dataset.settingsMainTitle;
        for (const element of views) element.hidden = element.dataset.drawerView !== view;
        if (moveFocus) (settings ? back : next).focus({ preventScroll: true });
    }

    function bindView(link, view) {
        link.addEventListener('click', (event) => {
            if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
            event.preventDefault();
            setView(view, true);
        });
    }

    function render() {
        const open = isOpen();
        if (open || !mobile.matches) cancelEdgeGesture();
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

    bindView(next, 'settings');
    bindView(back, 'main');
    if (edge) {
        edge.addEventListener('pointerdown', beginEdgeGesture);
        edge.addEventListener('pointermove', moveEdgeGesture);
        edge.addEventListener('pointerup', finishEdgeGesture);
        edge.addEventListener('pointercancel', finishEdgeGesture);
        edge.addEventListener('lostpointercapture', finishEdgeGesture);
        edge.addEventListener('contextmenu', (event) => event.preventDefault());
        edge.addEventListener('click', (event) => event.preventDefault());
        document.addEventListener('pointerdown', (event) => {
            if (edgeGesture && event.pointerId !== edgeGesture.id) cancelEdgeGesture();
        }, true);
        window.addEventListener('resize', cancelEdgeGesture);
        window.addEventListener('pagehide', cancelEdgeGesture);
    }
    toggle.addEventListener('click', () => {
        if (!isOpen()) {
            setView('main');
            setOpen(true);
        } else if (drawer.dataset.settingsView === 'settings') {
            setView('main', true);
        } else {
            setOpen(false);
        }
    });
    document.addEventListener('portal:section', () => {
        cancelEdgeGesture();
        const nextChat = shell.classList.contains('chat-shell');
        if (nextChat !== chat) {
            const keepSettingsOpen = !nextChat && !mobile.matches && desktopOpen && drawer.dataset.settingsView === 'settings';
            chat = nextChat;
            desktopOpen = keepSettingsOpen || readPreference(!chat);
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
    setView(initialView);
    render();
    shell.setAttribute('data-settings-ready', '');
})();
