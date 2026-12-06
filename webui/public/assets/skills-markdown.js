import {
    Compartment, Decoration, EditorState, EditorView, StateField, WidgetType,
    bracketMatching, defaultKeymap, drawSelection, GFM, HighlightStyle,
    highlightActiveLine, highlightActiveLineGutter, history, historyKeymap, indentOnInput,
    json, keymap, lineNumbers, markdown, markdownLanguage, openSearchPanel,
    search, searchKeymap, syntaxHighlighting, syntaxTree, tags,
} from './skills-code-editor.js';
import { Marked } from './marked.js';
import { normalizeLink } from './skills-editor-dom.js';

const parser = new Marked({ gfm: true });
const modeExtension = new Compartment();
const runtimeExtension = new Compartment();
const alertLabels = { note: 'Nota', tip: 'Dica', important: 'Importante', warning: 'Aviso', caution: 'Atenção' };
const visualStyles = new Map([
    ['StrongEmphasis', 'strong'], ['Emphasis', 'emphasis'], ['Strikethrough', 'strike'],
    ['InlineCode', 'code'], ['Link', 'link'], ['Autolink', 'link'], ['Image', 'image'],
]);
const markers = new Set(['EmphasisMark', 'StrikethroughMark', 'CodeMark', 'HeaderMark', 'QuoteMark', 'LinkMark']);
const sourceHighlighting = syntaxHighlighting(HighlightStyle.define([
    { tag: [tags.meta, tags.comment], color: 'var(--muted)' },
    { tag: tags.link, textDecoration: 'underline' },
    { tag: tags.heading, textDecoration: 'underline', fontWeight: 'bold' },
    { tag: tags.emphasis, fontStyle: 'italic' },
    { tag: tags.strong, fontWeight: 'bold' },
    { tag: tags.strikethrough, textDecoration: 'line-through' },
    { tag: [tags.keyword, tags.definition(tags.variableName), tags.propertyName], color: 'var(--primary)' },
    { tag: [tags.atom, tags.bool, tags.url, tags.contentSeparator, tags.labelName], color: 'var(--info)' },
    { tag: [tags.literal, tags.inserted, tags.string], color: 'var(--success)' },
    { tag: [tags.regexp, tags.escape, tags.special(tags.string)], color: 'var(--warning)' },
    { tag: [tags.typeName, tags.namespace, tags.className, tags.local(tags.variableName), tags.special(tags.variableName), tags.macroName], color: 'var(--info)' },
    { tag: [tags.invalid, tags.deleted], color: 'var(--error)' },
]));

class TablePreview extends WidgetType {
    constructor(source) {
        super();
        this.source = source;
    }

    eq(other) { return this.source === other.source; }

    toDOM(view) {
        const frame = document.createElement('div');
        frame.className = 'skills-md-table';
        const tableToken = parser.lexer(this.source).find(({ type }) => type === 'table');
        if (!tableToken) {
            frame.textContent = this.source;
            return frame;
        }
        const table = document.createElement('table');
        const header = table.createTHead().insertRow();
        for (const cell of tableToken.header) {
            const heading = document.createElement('th');
            heading.scope = 'col';
            heading.textContent = cell.text;
            header.append(heading);
        }
        const body = table.createTBody();
        for (const row of tableToken.rows) {
            const line = body.insertRow();
            for (const cell of row) line.insertCell().textContent = cell.text;
        }
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'skills-tool-button';
        edit.textContent = 'Editar tabela';
        edit.addEventListener('click', () => {
            view.dispatch({ selection: { anchor: view.posAtDOM(frame) } });
            view.focus();
        });
        frame.append(table, edit);
        return frame;
    }
}

class ImagePreview extends WidgetType {
    constructor(url, label, from) {
        super();
        this.url = url;
        this.label = label;
        this.from = from;
    }

    eq(other) { return this.url === other.url && this.label === other.label && this.from === other.from; }

    toDOM() {
        const frame = document.createElement('span');
        frame.className = 'skills-md-image';
        frame.dataset.skillsImagePosition = this.from;
        const image = document.createElement('img');
        image.alt = this.label;
        image.loading = 'lazy';
        image.src = this.url;
        image.addEventListener('error', () => { frame.textContent = this.label || 'Imagem'; }, { once: true });
        frame.append(image);
        return frame;
    }

    ignoreEvent() { return false; }
}

class TaskToggle extends WidgetType {
    constructor(from, checked, label) {
        super();
        this.from = from;
        this.checked = checked;
        this.label = label;
    }

    eq(other) { return this.from === other.from && this.checked === other.checked && this.label === other.label; }

    toDOM(view) {
        const box = document.createElement('input');
        box.type = 'checkbox';
        box.className = 'skills-md-task';
        box.checked = this.checked;
        box.disabled = view.state.readOnly;
        box.setAttribute('aria-label', this.label || 'Tarefa');
        box.addEventListener('change', () => {
            view.dispatch({ changes: { from: this.from + 1, to: this.from + 2, insert: box.checked ? 'x' : ' ' }, userEvent: 'input' });
            view.focus();
        });
        return box;
    }
}

class AlertLabel extends WidgetType {
    constructor(kind) {
        super();
        this.kind = kind;
    }

    eq(other) { return this.kind === other.kind; }

    toDOM() {
        const label = document.createElement('strong');
        label.className = 'skills-md-alert-label';
        label.textContent = alertLabels[this.kind];
        return label;
    }
}

function markdownDecorations(state, file) {
    const ranges = [];
    const decoratedLines = new Set();
    const alertMarkers = new Set();
    const references = linkReferences(state);
    const touches = (from, to) => state.selection.ranges.some((range) => range.from <= to && range.to >= from);
    syntaxTree(state).iterate({
        enter(node) {
            if (node.name === 'Blockquote') {
                const line = state.doc.lineAt(node.from);
                const alert = /^(\s*>\s*)\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]/i.exec(line.text);
                if (alert) {
                    const kind = alert[2].toLowerCase();
                    const from = line.from + alert[1].length;
                    const to = line.from + alert[0].length;
                    alertMarkers.add(from);
                    if (!touches(from, to)) ranges.push(Decoration.replace({ widget: new AlertLabel(kind) }).range(from, to));
                    for (let number = line.number; number <= state.doc.lineAt(node.to - 1).number; number += 1) {
                        ranges.push(Decoration.line({ class: `skills-md-line-alert skills-md-line-alert-${kind}` }).range(state.doc.line(number).from));
                    }
                }
            }
            if (node.name === 'TaskMarker' && !touches(node.from, node.to)) {
                const checked = /x/i.test(state.sliceDoc(node.from, node.to));
                const label = state.sliceDoc(node.to, state.doc.lineAt(node.to).to).trim();
                ranges.push(Decoration.replace({ widget: new TaskToggle(node.from, checked, label) }).range(node.from, node.to));
                return false;
            }
            if (node.name === 'Link' && alertMarkers.has(node.from)) return false;
            if (node.name === 'Image' && file.imageUrl && !touches(node.from, node.to)) {
                const address = destinationFrom(node.node, state, references);
                const linked = address && normalizeLink(file.path, address.url);
                if (linked?.path && /\.(png|jpe?g|gif|webp|avif|bmp)$/i.test(linked.path)) {
                    const label = /^!\[([^\]]*)\]/.exec(state.sliceDoc(node.from, node.to))?.[1] || '';
                    const widget = new ImagePreview(file.imageUrl(linked.path), label, node.from);
                    ranges.push(Decoration.replace({ widget }).range(node.from, node.to));
                    return false;
                }
            }
            if (node.name === 'Table' && !touches(node.from, node.to)) {
                const from = state.doc.lineAt(node.from).from;
                const to = state.doc.lineAt(node.to).to;
                ranges.push(Decoration.replace({ block: true, widget: new TablePreview(state.sliceDoc(node.from, node.to)) }).range(from, to));
                return false;
            }
            const style = visualStyles.get(node.name);
            const isLink = ['Link', 'Autolink', 'Image'].includes(node.name);
            const link = isLink ? destinationFrom(node.node, state, references) : null;
            if (style && node.from < node.to && (!isLink || link)) {
                const attributes = link ? { 'data-skills-link-position': String(node.from + 1) } : undefined;
                ranges.push(Decoration.mark({ class: `skills-md-${style}`, attributes }).range(node.from, node.to));
            }
            const heading = /^(?:ATX|Setext)Heading([1-6])$/.exec(node.name);
            if (heading || ['FencedCode', 'Blockquote', 'BulletList', 'OrderedList'].includes(node.name)) {
                const first = state.doc.lineAt(node.from).number;
                const last = heading ? first : state.doc.lineAt(Math.max(node.from, node.to - 1)).number;
                const lineStyle = heading ? `heading-${heading[1]}` : node.name.toLowerCase();
                for (let number = first; number <= last; number += 1) {
                    const line = state.doc.line(number);
                    const key = `${lineStyle}:${line.from}`;
                    if (decoratedLines.has(key)) continue;
                    decoratedLines.add(key);
                    ranges.push(Decoration.line({ class: `skills-md-line-${lineStyle}` }).range(line.from));
                }
            }
            if (node.name === 'URL' && ['Link', 'Image'].includes(node.node.parent?.name)) {
                const parent = node.node.parent;
                const prefix = state.sliceDoc(parent.from, node.from);
                const destinationStart = prefix.lastIndexOf('](');
                if (destinationStart >= 0 && !touches(parent.from, parent.to)) {
                    ranges.push(Decoration.replace({}).range(parent.from + destinationStart + 1, parent.to));
                    return false;
                }
            }
            if (markers.has(node.name) && !touches(node.node.parent?.from ?? node.from, node.node.parent?.to ?? node.to)) {
                const parent = node.node.parent?.name;
                const source = state.sliceDoc(node.from, node.to);
                if (node.name === 'LinkMark' && !(['[', '![', ']'].includes(source) && ['Link', 'Image'].includes(parent)
                    && destinationFrom(node.node.parent, state, references))) return;
                if (node.name === 'CodeMark' && parent === 'FencedCode') return;
                if (node.name === 'QuoteMark') return;
                ranges.push(Decoration.replace({}).range(node.from, node.to));
            }
        },
    });
    return Decoration.set(ranges, true);
}

function modeFor(mode, file) {
    if (mode === 'md') {
        file.visualMarkdown ??= StateField.define({
            create: (state) => markdownDecorations(state, file),
            update(decorations, transaction) {
                if (transaction.docChanged || transaction.selection || syntaxTree(transaction.startState) !== syntaxTree(transaction.state)) {
                    return markdownDecorations(transaction.state, file);
                }
                return decorations;
            },
            provide: (field) => EditorView.decorations.from(field),
        });
        return [EditorView.editorAttributes.of({ class: 'skills-md-editor' }), file.visualMarkdown];
    }
    return [lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), sourceHighlighting];
}

function languageFor(file) {
    if (file.kind === 'markdown' || file.kind === 'proposal') return markdown({ base: markdownLanguage, extensions: [GFM] });
    return /\.json$/i.test(file.path) ? json() : [];
}

function normalizedLabel(value) { return value.trim().replace(/\s+/g, ' ').toLowerCase(); }

function linkReferences(state) {
    const references = new Map();
    syntaxTree(state).iterate({
        enter(definition) {
            if (definition.name !== 'LinkReference') return;
            const ref = definition.node.getChild('LinkLabel');
            const url = definition.node.getChild('URL');
            if (ref && url) {
                const key = normalizedLabel(state.sliceDoc(ref.from + 1, ref.to - 1));
                if (!references.has(key)) references.set(key, state.sliceDoc(url.from, url.to));
            }
        },
    });
    return references;
}

function destinationFrom(node, state, references) {
    const url = node.getChild('URL');
    if (url) return { url: state.sliceDoc(url.from, url.to), from: node.from, to: node.to };
    const label = node.getChild('LinkLabel');
    const explicit = label && state.sliceDoc(label.from + 1, label.to - 1);
    const lookup = explicit || /^!?\[([^\]]+)\]/.exec(state.sliceDoc(node.from, node.to))?.[1];
    const reference = lookup && references.get(normalizedLabel(lookup));
    return reference ? { url: reference, from: node.from, to: node.to } : null;
}

export function linkAt(view, position = view.state.selection.main.head) {
    for (const side of [-1, 1]) {
        let node = syntaxTree(view.state).resolveInner(position, side);
        for (; node; node = node.parent) {
            if (['Link', 'Autolink', 'Image'].includes(node.name)) return destinationFrom(node, view.state, linkReferences(view.state));
        }
    }
    return null;
}

function ignoreTouchReleaseClick(view, origin) {
    const doc = view.dom.ownerDocument;
    const listeners = new AbortController();
    const options = { capture: true, signal: listeners.signal };
    let timeout;
    function cleanup() {
        clearTimeout(timeout);
        listeners.abort();
    }
    function finishTouch() {
        clearTimeout(timeout);
        timeout = setTimeout(cleanup, 750);
    }
    // Ao abrir o diálogo durante o toque, o navegador pode direcionar o clique de soltura para um botão recém-exibido.
    doc.addEventListener('click', (event) => {
        if (!event.isTrusted || !(event.pointerType === 'touch' || event.sourceCapabilities?.firesTouchEvents)) return;
        if (Math.hypot(event.clientX - origin.clientX, event.clientY - origin.clientY) > 20) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        cleanup();
    }, options);
    doc.addEventListener('pointerup', finishTouch, options);
    doc.addEventListener('touchend', finishTouch, options);
    doc.addEventListener('touchcancel', finishTouch, options);
    doc.addEventListener('pointerdown', cleanup, options);
}

function linkGestures(file, openLink) {
    let press;
    let held = false;
    const stop = () => {
        if (press) clearTimeout(press.timer);
        press = null;
    };
    const pointedLink = (view, event) => {
        if (file.mode !== 'md') return null;
        const target = event.target.closest('[data-skills-link-position], [data-skills-image-position]');
        if (!target) return null;
        const position = target.dataset.skillsLinkPosition ?? target.dataset.skillsImagePosition;
        return linkAt(view, Number(position));
    };
    const activate = (target, event) => openLink(target, { x: event.clientX, y: event.clientY });
    return EditorView.domEventHandlers({
        click(event, view) {
            const target = (event.ctrlKey || event.metaKey) && pointedLink(view, event);
            if (!target) return false;
            event.preventDefault();
            activate(target, event);
            return true;
        },
        pointerdown(event, view) {
            stop();
            held = false;
            if (event.pointerType !== 'touch' || !event.isPrimary) return false;
            const target = pointedLink(view, event);
            if (!target) return false;
            press = { x: event.clientX, y: event.clientY, id: event.pointerId, timer: setTimeout(() => {
                stop();
                if (!view.dom.isConnected || file.mode !== 'md') return;
                held = true;
                ignoreTouchReleaseClick(view, event);
                activate(target, event);
            }, 550) };
            return false;
        },
        pointermove(event) {
            if (press && (event.pointerId !== press.id || Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10)) stop();
            return false;
        },
        pointerup() { stop(); return false; },
        pointercancel() { stop(); return false; },
        contextmenu(event, view) {
            const target = pointedLink(view, event);
            if (!target) return false;
            event.preventDefault();
            stop();
            if (!held) {
                if (event.pointerType === 'touch' || event.sourceCapabilities?.firesTouchEvents) ignoreTouchReleaseClick(view, event);
                activate(target, event);
            }
            return true;
        },
        scroll() { stop(); return false; },
    });
}

export function attachFileEditor(parent, file, { nonce, imageUrl, onChange, onOpenLink, onSave }) {
    file.imageUrl = imageUrl;
    let view;
    const updateFile = EditorView.updateListener.of((update) => {
        file.editorState = update.state;
        if (update.docChanged) onChange(update.state.doc.toString());
    });
    const bindings = keymap.of([
        { key: 'Mod-s', run: () => { onSave(); return true; } },
        ...[['Mod-b', 'bold'], ['Mod-i', 'italic']].map(([key, command]) => ({ key, run: (editor) => {
            if (!file.editable || !['markdown', 'proposal'].includes(file.kind)) return false;
            formatFileSelection(editor, command);
            return true;
        } })),
        { key: 'Mod-Enter', run: (editor) => {
            if (file.mode !== 'md') return false;
            const link = linkAt(editor);
            if (!link) return false;
            onOpenLink(link);
            return true;
        } },
        ...defaultKeymap, ...historyKeymap, ...searchKeymap,
    ]);
    const handlers = [updateFile, bindings, linkGestures(file, onOpenLink)];
    if (file.editorState) {
        file.editorState = file.editorState.update({ effects: runtimeExtension.reconfigure(handlers) }).state;
    } else {
        file.editorState = EditorState.create({
            doc: file.draft,
            extensions: [
                nonce ? EditorView.cspNonce.of(nonce) : [], EditorView.lineWrapping,
                EditorState.readOnly.of(!file.editable), EditorView.editable.of(file.editable),
                EditorView.contentAttributes.of({ 'aria-label': `Editor de ${file.name}` }),
                languageFor(file), history(), search(), drawSelection(), indentOnInput(), bracketMatching(),
                modeExtension.of(modeFor(file.mode, file)), runtimeExtension.of(handlers),
            ],
        });
    }
    view = new EditorView({ state: file.editorState, parent });
    if (file.scroll) view.scrollDOM.scrollTop = file.scroll;
    return view;
}

export function switchFileEditorMode(view, file, mode) {
    file.mode = mode;
    view.dispatch({ effects: [modeExtension.reconfigure(modeFor(mode, file)), EditorView.scrollIntoView(view.state.selection.main.head)] });
}

export function findInFile(view) {
    openSearchPanel(view);
}

function headingAt(view, position) {
    const tree = syntaxTree(view.state);
    for (const side of [1, -1]) {
        for (let node = tree.resolveInner(position, side); node; node = node.parent) {
            if (/^(?:ATX|Setext)Heading[1-6]$/.test(node.name)) return node;
        }
    }
    return null;
}

export function fileBlockStyle(view) {
    const heading = headingAt(view, view.state.selection.main.head);
    return heading ? Number(heading.name.at(-1)) : 0;
}

function replaceSelection(view, content, offset = content.length, selected = 0, range = view.state.selection.main) {
    const anchor = range.from + offset;
    view.dispatch({ changes: { from: range.from, to: range.to, insert: content }, selection: { anchor, head: anchor + selected }, scrollIntoView: true });
    view.focus();
}

export function formatFileSelection(view, command, value, range = view.state.selection.main) {
    const text = view.state.sliceDoc(range.from, range.to);
    const wraps = { bold: '**', italic: '_', strike: '~~', code: '`' };
    const wrap = wraps[command];
    if (wrap) {
        const content = text || 'texto';
        if (view.state.sliceDoc(Math.max(0, range.from - wrap.length), range.from) === wrap
            && view.state.sliceDoc(range.to, range.to + wrap.length) === wrap) {
            replaceSelection(view, text, 0, text.length, { from: range.from - wrap.length, to: range.to + wrap.length });
        } else {
            replaceSelection(view, `${wrap}${content}${wrap}`, wrap.length, content.length, range);
        }
    } else if (command === 'link' || command === 'image') {
        const label = value.label || (command === 'image' ? 'imagem' : 'link');
        const url = value.url.replace(/[<>\r\n]/g, '');
        const href = /[\s()]/.test(url) ? `<${url}>` : url;
        replaceSelection(view, `${command === 'image' ? '!' : ''}[${label.replace(/]/g, '\\]')}](${href})`, undefined, 0, range);
    } else if (command === 'table') {
        replaceSelection(view, '\n| Coluna 1 | Coluna 2 |\n| --- | --- |\n| Valor 1 | Valor 2 |\n', 3, 8, range);
    } else if (command === 'fence') {
        replaceSelection(view, `\n\`\`\`\n${text || 'código'}\n\`\`\`\n`, 5, (text || 'código').length, range);
    } else {
        const from = view.state.doc.lineAt(range.from).from;
        const to = view.state.doc.lineAt(Math.max(range.from, range.to - 1)).to;
        const lines = view.state.sliceDoc(from, to).split('\n');
        const prefixes = { quote: '> ', list: '- ', numbered: '1. ', task: '- [ ] ' };
        const prefix = command === 'heading' ? (value ? `${'#'.repeat(value)} ` : '') : prefixes[command];
        if (prefix === undefined) return;
        const heading = command === 'heading' ? headingAt(view, range.from) : null;
        if (heading?.name.startsWith('Setext') && range.to <= heading.to) {
            const first = view.state.doc.lineAt(heading.from);
            const indent = view.state.sliceDoc(first.from, heading.from);
            if (!indent.trim()) {
                const underline = view.state.doc.lineAt(heading.to - 1);
                const title = view.state.sliceDoc(heading.from, underline.from - 1);
                const result = indent + prefix + (value ? title.replace(/\s*\n\s*/g, ' ') : title);
                replaceSelection(view, result, undefined, 0, { from: first.from, to: underline.to });
                return;
            }
        }
        const result = lines.map((line) => prefix + (command === 'heading' ? line.replace(/^#{1,6}\s+/, '') : line)).join('\n');
        replaceSelection(view, result, result.length, 0, { from, to });
    }
}

export function scrollToMarkdownHeading(view, anchor) {
    let position;
    const used = new Map();
    syntaxTree(view.state).iterate({
        enter(node) {
            if (position !== undefined || !/^(?:ATX|Setext)Heading[1-6]$/.test(node.name)) return;
            const text = view.state.sliceDoc(node.from, node.to).split('\n')[0];
            const slug = text.replace(/^#+\s+|\s+#+$/g, '').trim().toLowerCase().replace(/[^\p{L}\p{N}_\s-]/gu, '').replace(/\s+/g, '-');
            const previous = used.get(slug) ?? 0;
            used.set(slug, previous + 1);
            if (anchor === (previous === 0 ? slug : `${slug}-${previous}`)) position = node.from;
        },
    });
    if (position === undefined) return false;
    view.dispatch({ selection: { anchor: position }, effects: EditorView.scrollIntoView(position, { y: 'start' }) });
    view.focus();
    return true;
}
