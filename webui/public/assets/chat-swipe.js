// Horizontal gestures share the same confirmation flow as the row menu.
export function bindThreadSwipe(chat, { findThread, chooseAction }) {
    const catalogue = chat.querySelector('[data-chat-live-catalogue]');
    const enabled = matchMedia('(max-width: 1280px), (any-pointer: coarse)');
    let gesture;
    let suppressed;

    function reset() {
        if (!gesture) return;
        const { row, pointer } = gesture;
        gesture = null;
        row.classList.remove('is-swiping');
        row.style.removeProperty('--chat-swipe-offset');
        delete row.dataset.chatSwipe;
        if (row.hasPointerCapture(pointer)) row.releasePointerCapture(pointer);
    }

    catalogue.addEventListener('pointerdown', (event) => {
        if (gesture) { reset(); return; }
        if (!enabled.matches || !event.isPrimary || event.button !== 0) return;
        const button = event.target.closest('[data-chat-thread]');
        const thread = button && findThread(button.dataset.chatThread);
        if (!thread || button.disabled || thread.deleted || thread.mutating || thread.sending || thread.recoveringDraft) return;
        gesture = { row: button.closest('[data-chat-item]'), thread, pointer: event.pointerId,
            x: event.clientX, y: event.clientY, offset: 0, locked: false };
    });

    catalogue.addEventListener('pointermove', (event) => {
        if (!gesture || gesture.pointer !== event.pointerId) return;
        if (chat.closest('[data-settings-preview]')) { reset(); return; }
        const dx = event.clientX - gesture.x;
        const dy = event.clientY - gesture.y;
        if (!gesture.locked) {
            if (Math.abs(dy) > 12 && Math.abs(dy) >= Math.abs(dx)) { reset(); return; }
            if (Math.abs(dx) < 12 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
            gesture.locked = true;
            gesture.row.setPointerCapture(event.pointerId);
            gesture.row.classList.add('is-swiping');
        }
        event.preventDefault();
        // Archived conversations can still be deleted, but cannot be archived twice.
        const limit = gesture.row.clientWidth * 0.65;
        gesture.offset = gesture.thread.record.archived ? Math.max(-limit, Math.min(0, dx))
            : Math.max(-limit, Math.min(limit, dx));
        gesture.row.dataset.chatSwipe = gesture.offset < 0 ? 'delete' : 'archive';
        gesture.row.style.setProperty('--chat-swipe-offset', `${gesture.offset}px`);
    }, { passive: false });

    catalogue.addEventListener('pointerup', (event) => {
        if (!gesture || gesture.pointer !== event.pointerId) return;
        const { row, thread, offset, locked } = gesture;
        const threshold = Math.max(48, Math.min(96, row.clientWidth * 0.25));
        if (locked) {
            event.preventDefault();
            suppressed = { row, until: Date.now() + 500 };
        }
        reset();
        if (locked && Math.abs(offset) >= threshold) chooseAction(offset < 0 ? 'delete' : 'archive', thread);
    });
    catalogue.addEventListener('pointercancel', reset);
    catalogue.addEventListener('lostpointercapture', (event) => {
        if (gesture?.row === event.target) reset();
    });
    catalogue.addEventListener('click', (event) => {
        if (suppressed?.until > Date.now() && suppressed.row.contains(event.target)) {
            event.preventDefault();
            event.stopImmediatePropagation();
            suppressed = null;
        }
    }, true);
    enabled.addEventListener('change', reset);
    document.addEventListener('visibilitychange', reset);
    document.addEventListener('portal:section', reset);
}
