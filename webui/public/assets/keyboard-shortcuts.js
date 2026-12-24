const dialog = document.getElementById('keyboard-shortcuts');
const trigger = document.querySelector('[data-keyboard-shortcuts-trigger]');
const navigation = document.getElementById('keyboard-navigation');
const destinations = [...(navigation?.querySelectorAll('[data-navigation-key]') ?? [])];
const combinations = new Map();
const chatShortcuts = new WeakMap();

for (const row of dialog?.querySelectorAll('[data-shortcut-combinations]') ?? []) {
    const { shortcutAction, shortcutCombinations } = row.dataset;
    for (const combination of shortcutCombinations.split(' ')) combinations.set(combination, shortcutAction);
    if (shortcutAction === 'open-help') trigger.setAttribute('aria-keyshortcuts', shortcutCombinations);
}
trigger?.addEventListener('click', () => dialog.showModal());

navigation?.addEventListener('click', (event) => {
    if (event.target === navigation || event.target.closest('[data-navigation-key]')) navigation.close();
});

navigation?.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const current = destinations.indexOf(document.activeElement);
        const next = event.key === 'ArrowDown' ? (current + 1) % destinations.length
            : (current <= 0 ? destinations.length - 1 : current - 1);
        event.preventDefault();
        destinations[next].focus();
        return;
    }
    const destination = destinations.find((link) => link.dataset.navigationKey === event.key.toUpperCase());
    if (!destination) return;
    event.preventDefault();
    if (!event.repeat) destination.click();
});

export function bindChatShortcuts(chat, input, actions) {
    chatShortcuts.set(chat, { input, actions });
}

function keyCombination(event) {
    const keys = [];
    if (event.ctrlKey) keys.push('Control');
    if (event.altKey) keys.push('Alt');
    // Em alguns teclados, produzir a barra ou a interrogação exige Shift.
    if (event.shiftKey && event.key !== '/' && event.key !== '?') keys.push('Shift');
    if (event.metaKey) keys.push('Meta');
    keys.push(event.key.toUpperCase());
    return keys.join('+');
}

function typeInPrompt(event, input, altGraph) {
    const target = event.target;
    if (target instanceof HTMLElement && (target.isContentEditable
        || target.closest('input, textarea, select, [role="textbox"], [role="combobox"], [role="menu"], [role="listbox"]'))) return;
    const deadKey = event.key === 'Dead';
    if (event.metaKey || (!altGraph && (event.ctrlKey || event.altKey))
        || (!deadKey && !/^[\p{L}\p{M}\p{N}\p{P}\p{S}]$/u.test(event.key))
        || input.disabled || input.readOnly || input.closest('[inert]') || !input.getClientRects().length
        || getComputedStyle(input).visibility !== 'visible') return;

    const { selectionStart, selectionEnd } = input;
    input.focus();
    if (document.activeElement !== input || deadKey) return;
    event.preventDefault();
    input.setRangeText(event.key, selectionStart, selectionEnd, 'end');
    input.dispatchEvent(new InputEvent('input', { bubbles: true, data: event.key, inputType: 'insertText' }));
}

document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.isComposing || document.querySelector('dialog:modal, #settings-drawer[aria-modal="true"]')) return;
    const altGraph = event.getModifierState('AltGraph');
    const action = altGraph ? undefined : combinations.get(keyCombination(event));
    if (action === 'open-help' && !event.repeat) {
        event.preventDefault();
        dialog.showModal();
        return;
    }
    if (action === 'open-navigation' && navigation && !event.repeat) {
        event.preventDefault();
        navigation.showModal();
        return;
    }

    const chat = document.querySelector('#portal-view [data-chat]');
    const binding = chatShortcuts.get(chat);
    if (!binding || !chat.getClientRects().length) return;
    if (action && Object.hasOwn(binding.actions, action)) {
        if (!event.repeat) {
            event.preventDefault();
            binding.actions[action]();
        }
    } else {
        typeInPrompt(event, binding.input, altGraph);
    }
});
