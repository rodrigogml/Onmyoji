(() => {
    const customizeSelector = '[data-vintem-customize-path]';
    const customPaths = new WeakMap();

    function updatePath(form) {
        const customize = form.querySelector(customizeSelector);
        const path = form.elements.namedItem('credential_entry_path');
        path.readOnly = !customize.checked;
        if (!customize.checked) {
            path.value = path.dataset.vintemEntryPrefix + form.elements.namedItem('name').value.trim();
        }
    }

    document.addEventListener('input', ({target}) => {
        if (target.matches('[data-vintem-profile-name]')) updatePath(target.form);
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
})();
