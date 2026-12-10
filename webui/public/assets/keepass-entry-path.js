(() => {
    const customizeSelector = '[data-keepass-entry-customize]';
    const customPaths = new WeakMap();

    function updatePath(form) {
        const customize = form.querySelector(customizeSelector);
        const path = form.elements.namedItem('credential_entry_path');
        path.disabled = !customize.checked;
        if (!customize.checked) {
            const profile = form.elements.namedItem(path.dataset.keepassEntryName ?? 'name').value.trim();
            path.value = !profile && path.hasAttribute('data-keepass-entry-require-profile')
                ? '' : path.dataset.keepassEntryPrefix + profile + (path.dataset.keepassEntrySuffix ?? '');
        }
    }

    document.addEventListener('input', ({target}) => {
        if (target.matches('[data-keepass-entry-profile]')) updatePath(target.form);
    });

    document.addEventListener('change', ({target}) => {
        if (!target.matches(customizeSelector)) return;
        const form = target.form;
        const path = form.elements.namedItem('credential_entry_path');
        if (target.checked && customPaths.has(form)) path.value = customPaths.get(form);
        else if (!target.checked) customPaths.set(form, path.value);
        updatePath(form);
        if (target.checked) path.focus();
    });

    document.addEventListener('reset', ({target}) => {
        if (!target.querySelector(customizeSelector)) return;
        customPaths.delete(target);
        queueMicrotask(() => updatePath(target));
    });
    document.documentElement.dataset.keepassEntryPathReady = '1';
})();
