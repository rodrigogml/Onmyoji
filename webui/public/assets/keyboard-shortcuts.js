const dialog = document.getElementById('keyboard-shortcuts');
const trigger = document.querySelector('[data-keyboard-shortcuts-trigger]');
const helpCombinations = dialog.querySelector('[data-shortcut-action="open-help"]').dataset.shortcutCombinations;

trigger.setAttribute('aria-keyshortcuts', helpCombinations);
trigger.addEventListener('click', () => dialog.showModal());
const helpKeys = new Set(helpCombinations.split(' '));

document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.isComposing || event.repeat || !event.ctrlKey || event.altKey || event.metaKey
        || !helpKeys.has(`Control+${event.key}`)
        || document.querySelector('dialog:modal, #settings-drawer[aria-modal="true"]')) return;

    event.preventDefault();
    dialog.showModal();
});
