import { Compartment, EditorState, EditorView, defaultKeymap, history, historyKeymap, keymap } from './skills-code-editor.js';
import { compactMarkdown } from './skills-markdown.js';

// Mantém a interface de texto e seleção usada por formulários e sugestões.
export function mountMarkdownInput(textarea, nonce) {
    const access = new Compartment();
    const placeholderAttributes = new Compartment();
    const attributes = Object.fromEntries([...textarea.attributes]
        .filter(({ name }) => name.startsWith('aria-') || name.startsWith('data-'))
        .map(({ name, value }) => [name, value]));
    let { disabled, readOnly, placeholder } = textarea;
    let changingValue = false;
    const accessMode = () => [
        EditorState.readOnly.of(disabled || readOnly),
        EditorView.editable.of(!disabled && !readOnly),
        EditorView.contentAttributes.of({
            tabindex: disabled ? '-1' : '0', 'aria-disabled': String(disabled), 'aria-readonly': String(readOnly),
        }),
    ];
    const placeholderExtension = () => EditorView.contentAttributes.of({ 'data-placeholder': placeholder });
    const extensions = [
        nonce ? EditorView.cspNonce.of(nonce) : [],
        EditorView.editorAttributes.of({ class: 'markdown-input' }),
        EditorView.contentAttributes.of({ ...attributes, spellcheck: String(textarea.spellcheck) }),
        EditorView.lineWrapping, compactMarkdown(), history(), keymap.of([...defaultKeymap, ...historyKeymap]),
        EditorView.updateListener.of((update) => {
            if (changingValue || (!update.docChanged && !update.selectionSet)) return;
            queueMicrotask(() => {
                if (!input.isConnected) return;
                if (update.docChanged) input.dispatchEvent(new InputEvent('input', { bubbles: true }));
                else if (view.hasFocus) input.dispatchEvent(new Event('selectionchange'));
            });
        }),
    ];
    const state = (doc) => EditorState.create({ doc, selection: { anchor: doc.length },
        extensions: [...extensions, access.of(accessMode()), placeholderAttributes.of(placeholderExtension())] });
    const view = new EditorView({ state: state(textarea.value) });
    const input = view.contentDOM;
    const offset = (index) => Math.max(0, Math.min(index, view.state.doc.length));
    const change = (transaction) => {
        changingValue = true;
        try { view.dispatch(transaction); } finally { changingValue = false; }
    };
    input.addEventListener('input', (event) => {
        // O editor sincroniza o DOM com o documento antes de emitir seu próprio evento.
        if (event.isTrusted) event.stopImmediatePropagation();
    }, true);
    input.addEventListener('beforeinput', (event) => {
        if (!event.cancelable || event.isComposing || event.inputType !== 'insertText' || event.data == null || view.state.readOnly) return;
        const { from, to } = view.state.selection.main;
        if (view.state.doc.lineAt(from).number === view.state.doc.lineAt(to).number) return;
        // A seleção nativa de várias linhas pode deixar um bloco vazio ao substituir o texto.
        event.preventDefault();
        view.dispatch(view.state.replaceSelection(event.data), { scrollIntoView: true, userEvent: 'input.type' });
    }, true);
    input.setSelectionRange = (start, end) => {
        const from = offset(Math.min(start, end));
        change({ selection: { anchor: from, head: offset(end) }, scrollIntoView: true });
    };
    input.select = () => input.setSelectionRange(0, view.state.doc.length);
    input.setRangeText = (insert, start, end, mode) => {
        const from = offset(start);
        const to = offset(end);
        const inserted = from + insert.length;
        const selection = mode === 'end' ? { anchor: inserted } : mode === 'start' ? { anchor: from }
            : mode === 'select' ? { anchor: from, head: inserted } : undefined;
        change({ changes: { from, to, insert }, selection, scrollIntoView: true, userEvent: 'input' });
    };
    Object.defineProperties(input, {
        value: {
            get: () => view.state.doc.toString(),
            set(value) {
                const doc = String(value).replace(/\r\n?/g, '\n');
                if (doc === input.value) return;
                // Cada rascunho começa com seu próprio histórico de desfazer.
                view.setState(state(doc));
            },
        },
        selectionStart: { get: () => view.state.selection.main.from },
        selectionEnd: { get: () => view.state.selection.main.to },
        scrollTop: { get: () => view.scrollDOM.scrollTop, set: (value) => { view.scrollDOM.scrollTop = value; } },
        scrollHeight: { get: () => view.scrollDOM.scrollHeight },
        placeholder: {
            get: () => placeholder,
            set(value) {
                if (value === placeholder) return;
                placeholder = value;
                change({ effects: placeholderAttributes.reconfigure(placeholderExtension()) });
            },
        },
        disabled: {
            get: () => disabled,
            set(value) {
                if (value === disabled) return;
                disabled = value;
                change({ effects: access.reconfigure(accessMode()) });
            },
        },
        readOnly: {
            get: () => readOnly,
            set(value) {
                if (value === readOnly) return;
                readOnly = value;
                change({ effects: access.reconfigure(accessMode()) });
            },
        },
    });
    textarea.replaceWith(view.dom);
    return { input, destroy: () => view.destroy() };
}
