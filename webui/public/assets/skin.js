function skinColorRow(target) {
    return target instanceof HTMLElement ? target.closest('[data-skin-color]') : null;
}

document.addEventListener('input', (event) => {
    const row = skinColorRow(event.target);
    if (row === null) {
        return;
    }
    const hex = row.querySelector('[data-skin-hex]');
    const swatch = row.querySelector('[data-skin-swatch]');
    if (event.target === swatch) {
        hex.value = swatch.value.toUpperCase();
    } else if (event.target === hex) {
        swatch.value = /^#[a-f0-9]{6}$/i.test(hex.value) ? hex.value : hex.placeholder;
    }
});

document.addEventListener('click', (event) => {
    if (!(event.target instanceof Element) || !event.target.closest('[data-skin-default]')) {
        return;
    }
    const row = skinColorRow(event.target);
    const hex = row.querySelector('[data-skin-hex]');
    hex.value = '';
    row.querySelector('[data-skin-swatch]').value = hex.placeholder;
    hex.focus();
});
