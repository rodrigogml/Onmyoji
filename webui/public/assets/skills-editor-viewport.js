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
    const tree = layout.querySelector('[data-skills-tree]');
    const documentPanel = workspace.querySelector('[data-skills-document]');
    const topbar = shell.querySelector('.topbar');
    const events = new AbortController();
    const options = { signal: events.signal };
    let frame;
    let caretFrame;
    let pageTop;
    let previousWidth;
    let previousEditorHeight;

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
        shell.removeAttribute('data-skills-short-tree');
        shell.style.removeProperty('--skills-editor-viewport-top');
        shell.style.removeProperty('--skills-editor-viewport-height');
        if (caretFrame != null) cancelAnimationFrame(caretFrame);
        caretFrame = undefined;
        if (restorePage && root.isConnected) window.scrollTo(0, pageTop);
        pageTop = undefined;
        previousWidth = undefined;
        previousEditorHeight = undefined;
    }

    function availableEditorHeight() {
        if (documentPanel?.hidden || documentPanel?.querySelector('.skills-document-review:not([hidden])')) return Infinity;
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

    function availableTreeHeight() {
        if (!tree || narrow.matches) return Infinity;
        const chrome = [...tree.children].filter(child => child.getClientRects().length
            && !child.matches('.skills-tree-list, .panel-resize-handle, [popover]'));
        const { paddingBlockStart, paddingBlockEnd, rowGap } = getComputedStyle(tree);
        const spacing = parseFloat(paddingBlockStart) + parseFloat(paddingBlockEnd) + parseFloat(rowGap) * chrome.length;
        return tree.clientHeight - spacing - chrome.reduce((height, child) => height + blockSize(child), 0);
    }

    function update() {
        frame = undefined;
        if (narrow.matches && !layout.hasAttribute('data-skills-file-open')) {
            clear(true);
            return;
        }
        // Ampliar a página não equivale a abrir o teclado.
        if (Math.abs((viewport?.scale ?? 1) - 1) > 0.01) return;
        const height = viewport?.height ?? window.innerHeight;
        const offset = viewport?.offsetTop ?? 0;
        const heightValue = `${height}px`;
        const topValue = `${offset}px`;
        const moved = shell.style.getPropertyValue('--skills-editor-viewport-height') !== heightValue
            || shell.style.getPropertyValue('--skills-editor-viewport-top') !== topValue;
        const width = window.innerWidth;
        pageTop ??= window.scrollY;
        shell.style.setProperty('--skills-editor-viewport-top', topValue);
        shell.style.setProperty('--skills-editor-viewport-height', heightValue);
        shell.setAttribute('data-skills-file-viewport', '');
        shell.toggleAttribute('data-skills-short-tree', availableTreeHeight() < 32);
        const editorHeight = availableEditorHeight();
        const short = editorHeight < 72;
        const scrollerChanged = shell.hasAttribute('data-skills-short-viewport') !== short;
        shell.toggleAttribute('data-skills-short-viewport', short);
        if (moved || scrollerChanged || width !== previousWidth || editorHeight !== previousEditorHeight) scheduleCaret();
        previousWidth = width;
        previousEditorHeight = editorHeight;
    }

    function schedule() {
        if (frame == null) frame = requestAnimationFrame(update);
    }

    const dimensions = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
    function observeControls() {
        dimensions?.disconnect();
        const controls = [...workspace.children, ...(documentPanel?.children ?? []), ...(tree?.children ?? [])];
        for (const control of [workspace, topbar, tree, ...controls]) {
            if (control && !control.matches('.skills-code-surface, .skills-tree-list')) dimensions?.observe(control);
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
