function blockSize(element) {
    return element?.getBoundingClientRect().height ?? 0;
}

export function mountSkillsEditorViewport(root, revealCaret = () => {}) {
    const shell = root.closest('[data-settings-shell]');
    const layout = root.querySelector('[data-skills-file-layout]');
    const workspace = root.querySelector('[data-skills-workspace]');
    if (!shell || !layout || !workspace) return () => {};

    const viewport = window.visualViewport;
    const narrow = window.matchMedia('(width <= 820px)');
    const touch = window.matchMedia('(pointer: coarse)');
    const documentPanel = workspace.querySelector('[data-skills-document]');
    const topbar = shell.querySelector('.topbar');
    const events = new AbortController();
    const options = { signal: events.signal };
    let layoutWidth = window.innerWidth;
    let fullHeight = window.innerHeight;
    let frame;
    let caretFrame;
    let pageTop;

    function scheduleCaret() {
        if (caretFrame != null) cancelAnimationFrame(caretFrame);
        caretFrame = requestAnimationFrame(() => {
            caretFrame = undefined;
            if (root.isConnected && layout.hasAttribute('data-skills-file-open')) revealCaret();
        });
    }

    function clear(restorePage = false) {
        if (pageTop == null) return;
        shell.removeAttribute('data-skills-file-viewport');
        shell.removeAttribute('data-skills-short-viewport');
        shell.style.removeProperty('--skills-editor-viewport-top');
        shell.style.removeProperty('--skills-editor-viewport-height');
        if (caretFrame != null) cancelAnimationFrame(caretFrame);
        caretFrame = undefined;
        if (restorePage && root.isConnected) window.scrollTo(0, pageTop);
        pageTop = undefined;
    }

    function availableEditorHeight() {
        if (documentPanel?.hidden) return Infinity;
        const surface = documentPanel?.querySelector('.skills-code-surface');
        if (!surface) return Infinity;
        let remaining = workspace.clientHeight;
        for (const child of workspace.children) {
            if (child !== documentPanel) remaining -= blockSize(child);
        }
        for (const child of documentPanel.children) {
            if (child !== surface) remaining -= blockSize(child);
        }
        return remaining;
    }

    function update() {
        frame = undefined;
        if (!layout.hasAttribute('data-skills-file-open')) {
            clear(true);
            return;
        }
        // Ampliar a página não equivale a abrir o teclado.
        if (Math.abs((viewport?.scale ?? 1) - 1) > 0.01) return;
        if (window.innerWidth !== layoutWidth) {
            layoutWidth = window.innerWidth;
            fullHeight = window.innerHeight;
        }
        fullHeight = Math.max(fullHeight, window.innerHeight);
        const height = viewport?.height ?? window.innerHeight;
        const offset = viewport?.offsetTop ?? 0;
        const keyboard = window.innerHeight - height > 70 || offset > 1 || (touch.matches && fullHeight - height > 70);
        if (!narrow.matches && !keyboard) {
            const wasDocked = pageTop != null;
            clear(true);
            if (wasDocked) scheduleCaret();
            return;
        }
        const heightValue = `${height}px`;
        const topValue = `${offset}px`;
        const moved = shell.style.getPropertyValue('--skills-editor-viewport-height') !== heightValue
            || shell.style.getPropertyValue('--skills-editor-viewport-top') !== topValue;
        pageTop ??= window.scrollY;
        shell.style.setProperty('--skills-editor-viewport-top', topValue);
        shell.style.setProperty('--skills-editor-viewport-height', heightValue);
        shell.setAttribute('data-skills-file-viewport', '');
        const short = availableEditorHeight() < 72;
        const scrollerChanged = shell.hasAttribute('data-skills-short-viewport') !== short;
        shell.toggleAttribute('data-skills-short-viewport', short);
        if (moved || scrollerChanged) scheduleCaret();
    }

    function schedule() {
        if (frame == null) frame = requestAnimationFrame(update);
    }

    const dimensions = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
    function observeControls() {
        dimensions?.disconnect();
        const controls = [...workspace.children, ...(documentPanel?.children ?? [])];
        for (const control of [workspace, topbar, ...controls]) {
            if (control && !control.matches('.skills-code-surface')) dimensions?.observe(control);
        }
        schedule();
    }
    const changes = new MutationObserver(observeControls);
    changes.observe(layout, { attributes: true, attributeFilter: ['data-skills-file-open'] });
    changes.observe(workspace, { childList: true });
    if (documentPanel) changes.observe(documentPanel, { childList: true });
    observeControls();
    viewport?.addEventListener('resize', schedule, options);
    viewport?.addEventListener('scroll', schedule, options);
    narrow.addEventListener('change', schedule, options);
    touch.addEventListener('change', schedule, options);
    window.addEventListener('resize', schedule, options);
    window.addEventListener('pageshow', schedule, options);
    root.addEventListener('focusin', schedule, options);
    return () => {
        events.abort();
        changes.disconnect();
        dimensions?.disconnect();
        if (frame != null) cancelAnimationFrame(frame);
        if (caretFrame != null) cancelAnimationFrame(caretFrame);
        clear();
    };
}
