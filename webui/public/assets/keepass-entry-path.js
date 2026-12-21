(() => {
    const customizeSelector = '[data-keepass-entry-customize]';
    const customPaths = new WeakMap();

    function updatePath(customize) {
        const form = customize.form;
        const path = form.elements.namedItem(customize.getAttribute('aria-controls'));
        path.disabled = !customize.checked;
        if (!customize.checked) {
            const profile = form.elements.namedItem(path.dataset.keepassEntryName ?? 'name').value.trim();
            path.value = !profile && path.hasAttribute('data-keepass-entry-require-profile')
                ? '' : path.dataset.keepassEntryPrefix + profile + (path.dataset.keepassEntrySuffix ?? '');
        }
    }

    document.addEventListener('input', ({target}) => {
        if (target.matches('[data-keepass-entry-profile]')) target.form.querySelectorAll(customizeSelector).forEach(updatePath);
    });

    document.addEventListener('change', ({target}) => {
        if (!target.matches(customizeSelector)) return;
        const path = target.form.elements.namedItem(target.getAttribute('aria-controls'));
        if (target.checked && customPaths.has(target)) path.value = customPaths.get(target);
        else if (!target.checked) customPaths.set(target, path.value);
        updatePath(target);
        if (target.checked) path.focus();
    });

    document.addEventListener('reset', ({target}) => {
        for (const customize of target.querySelectorAll(customizeSelector)) {
            customPaths.delete(customize);
            queueMicrotask(() => updatePath(customize));
        }
    });
    document.documentElement.dataset.keepassEntryPathReady = '1';
})();
