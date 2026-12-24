import {
    Compartment, Decoration, EditorSelection, EditorState, EditorView, StateEffect, StateField, WidgetType,
    bracketMatching, defaultKeymap, drawSelection, GFM, HighlightStyle,
    highlightActiveLine, highlightActiveLineGutter, history, historyKeymap, indentOnInput,
    json, keymap, lineNumbers, markdown, markdownLanguage, openSearchPanel,
    codeLanguage, search, searchKeymap, syntaxHighlighting, syntaxTree, tags,
} from './skills-code-editor.js';
import { Marked } from './marked.js';
import { normalizeLink } from './skills-editor-dom.js';

const parser = new Marked({ gfm: true });
const modeExtension = new Compartment();
const runtimeExtension = new Compartment();
export const alertLabels = { note: 'Nota', tip: 'Dica', important: 'Importante', warning: 'Aviso', caution: 'Cuidado' };
export const formatActions = [
    ['bold', 'Negrito', 'bold'], ['italic', 'Itálico', 'italic'], ['underline', 'Sublinhado', 'underline'],
    ['strike', 'Tachado', 'strike'], ['code', 'Código em linha', 'inline-code'],
    ['list', 'Lista com marcadores', 'list'], ['numbered', 'Lista numerada', 'list-ordered'],
    ['task', 'Lista de tarefas', 'list-checks'], ['quote', 'Citação', 'quote'],
    ['fence', 'Bloco de código', 'code-block'], ['table', 'Inserir tabela', 'table'],
    ['details', 'Bloco recolhível', 'details'], ['alert', 'Alerta', 'alert'],
    ['link', 'Inserir link', 'link'], ['image', 'Inserir imagem', 'image'],
];
const toggleDetails = StateEffect.define();
const visualStyles = new Map([
    ['StrongEmphasis', 'strong'], ['Emphasis', 'emphasis'], ['Strikethrough', 'strike'],
    ['InlineCode', 'code'], ['Link', 'link'], ['Autolink', 'link'], ['Image', 'image'],
]);
const markers = new Set(['EmphasisMark', 'StrikethroughMark', 'CodeMark', 'HeaderMark', 'QuoteMark', 'LinkMark']);

class MarkdownMarker extends WidgetType {
    constructor(text) { super(); this.text = text; }

    eq(other) { return this.text === other.text; }

    toDOM() {
        const marker = document.createElement('span');
        marker.textContent = this.text;
        return marker;
    }
}

const bullet = new MarkdownMarker('•');
const taskMarkers = [new MarkdownMarker('☐'), new MarkdownMarker('☑')];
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

class DetailsToggle extends WidgetType {
    constructor({ from, summary, title, closed }) {
        super();
        Object.assign(this, { from, summary, title, closed });
    }

    eq(other) {
        return this.from === other.from && this.summary === other.summary && this.title === other.title && this.closed === other.closed;
    }

    toDOM(view) {
        const header = document.createElement('div');
        header.className = 'skills-md-details';
        const toggle = document.createElement('button');
        toggle.type = 'button';
        toggle.className = 'skills-tool-button';
        toggle.setAttribute('aria-expanded', String(!this.closed));
        toggle.textContent = this.title || 'Bloco recolhível';
        toggle.addEventListener('click', () => view.dispatch({ effects: toggleDetails.of(this.from) }));
        header.append(toggle);
        if (!view.state.readOnly) {
            const edit = document.createElement('button');
            edit.type = 'button';
            edit.className = 'skills-tool-button';
            edit.textContent = 'Editar título';
            edit.addEventListener('click', () => {
                view.dispatch({ selection: { anchor: this.summary }, effects: this.closed ? toggleDetails.of(this.from) : [] });
                view.focus();
            });
            header.append(edit);
        }
        return header;
    }
}

function frontmatterEnd(source) {
    const opening = /^---[ \t]*\n/.exec(source);
    if (!opening) return 0;
    const closing = /^(?:---|\.\.\.)[ \t]*(?:\n|$)/m.exec(source.slice(opening[0].length));
    return closing ? opening[0].length + closing.index + closing[0].length : 0;
}

function frontmatterDecoration(state) {
    const end = frontmatterEnd(state.doc.toString());
    return end ? Decoration.set([Decoration.replace({ block: true }).range(0, end)]) : Decoration.none;
}

const hiddenFrontmatter = StateField.define({
    create: frontmatterDecoration,
    update(decorations, transaction) { return transaction.docChanged ? frontmatterDecoration(transaction.state) : decorations; },
    provide: (field) => [EditorView.decorations.from(field), EditorView.atomicRanges.of((view) => view.state.field(field))],
});

const protectFrontmatter = EditorState.transactionFilter.of((transaction) => {
    if (!transaction.docChanged) return transaction;
    const boundary = frontmatterEnd(transaction.startState.doc.toString());
    if (!boundary) return transaction;
    let editsHeader = false;
    transaction.changes.iterChangedRanges((from) => { if (from < boundary) editsHeader = true; });
    if (editsHeader) return [];
    if (boundary === transaction.startState.doc.length && transaction.startState.doc.sliceString(boundary - 1) !== '\n'
        && transaction.newDoc.sliceString(boundary, boundary + 1) !== '\n') {
        return [transaction, { changes: { from: boundary, insert: '\n' }, sequential: true }];
    }
    return transaction;
});

function decodeSummary(text) {
    const escapes = { '&amp;': '&', '&lt;': '<', '&gt;': '>' };
    return text.replace(/&amp;|&lt;|&gt;/g, (match) => escapes[match]);
}

function detailDecorations(state, closed, excluded, touches) {
    const ranges = [];
    const stack = [];
    let codeBlock = 0;
    for (let number = 1; number <= state.doc.lines; number += 1) {
        const line = state.doc.line(number);
        while (excluded[codeBlock]?.[1] <= line.from) codeBlock += 1;
        if (line.from >= excluded[codeBlock]?.[0]) continue;
        if (/^<details>\s*$/.test(line.text) && number < state.doc.lines) {
            const summary = state.doc.line(number + 1);
            const title = /^<summary>(.*?)<\/summary>\s*$/.exec(summary.text);
            if (title) stack.push({ from: line.from, summary: summary.from + '<summary>'.length, headerEnd: summary.to, title: decodeSummary(title[1]) });
        } else if (/^<\/details>\s*$/.test(line.text) && stack.length) {
            const block = stack.pop();
            if (!touches(block.from, block.headerEnd)) {
                const folded = closed.has(block.from);
                const widget = new DetailsToggle({ ...block, closed: folded });
                ranges.push(Decoration.replace({ block: true, widget }).range(block.from, folded ? line.to : block.headerEnd));
            }
            if (!closed.has(block.from) && !touches(line.from, line.to)) {
                ranges.push(Decoration.replace({ block: true }).range(line.from, line.to));
            }
        }
    }
    return ranges;
}

const closedDetails = StateField.define({
    create: () => new Set(),
    update(closed, transaction) {
        const changes = transaction.effects.filter((effect) => effect.is(toggleDetails));
        if (!transaction.docChanged && changes.length === 0) return closed;
        const next = new Set([...closed].map((position) => transaction.changes.mapPos(position, 1)));
        for (const change of changes) {
            if (!next.delete(change.value)) next.add(change.value);
        }
        return next;
    },
});

function markdownDecorations(state, file, compact) {
    const ranges = [];
    const decoratedLines = new Set();
    const alertMarkers = new Set();
    const references = linkReferences(state);
    const code = [];
    const underline = [];
    const touches = (from, to) => state.selection.ranges.some((range) => range.from <= to && range.to >= from);
    const editingMarker = (from, to) => touches(from, to - 1);
    syntaxTree(state).iterate({
        enter(node) {
            if (['FencedCode', 'CodeBlock'].includes(node.name)) code.push([node.from, node.to]);
            if (node.name === 'HTMLTag') {
                const html = state.sliceDoc(node.from, node.to).toLowerCase();
                if (html === '<u>') underline.push({ from: node.from, to: node.to });
                if (html === '</u>' && underline.length) {
                    const start = underline.pop();
                    if (start.to < node.from) ranges.push(Decoration.mark({ class: 'skills-md-underline' }).range(start.to, node.from));
                    if (compact ? !editingMarker(start.from, start.to) && !editingMarker(node.from, node.to) : !touches(start.from, node.to)) {
                        ranges.push(Decoration.replace({}).range(start.from, start.to), Decoration.replace({}).range(node.from, node.to));
                    }
                }
            }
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
                const widget = compact ? taskMarkers[Number(checked)] : new TaskToggle(node.from, checked, label);
                ranges.push(Decoration.replace({ widget }).range(node.from, node.to));
                return false;
            }
            if (node.name === 'Link' && alertMarkers.has(node.from)) return false;
            if (node.name === 'Image' && file.imageUrl && !touches(node.from, node.to)) {
                const address = destinationFrom(node.node, state, references);
                const url = address && file.imageUrl(address.url);
                if (url) {
                    const label = /^!\[([^\]]*)\]/.exec(state.sliceDoc(node.from, node.to))?.[1] || '';
                    const widget = new ImagePreview(url, label, node.from);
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
            if (heading || ['FencedCode', 'Blockquote', 'BulletList', 'OrderedList'].includes(node.name)
                || (compact && node.name === 'CodeBlock')) {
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
                if (destinationStart >= 0 && !(compact ? editingMarker(parent.from + destinationStart + 1, parent.to) : touches(parent.from, parent.to))) {
                    ranges.push(Decoration.replace({}).range(parent.from + destinationStart + 1, parent.to));
                    return false;
                }
            }
            if (compact && node.name === 'ListMark' && /^[-+*]$/.test(state.sliceDoc(node.from, node.to)) && !editingMarker(node.from, node.to)) {
                ranges.push(Decoration.replace({ widget: bullet }).range(node.from, node.to));
            }
            if (compact && node.name === 'HorizontalRule' && !touches(node.from, node.to)) {
                ranges.push(Decoration.line({ class: 'markdown-input-rule' }).range(state.doc.lineAt(node.from).from),
                    Decoration.replace({}).range(node.from, node.to));
            }
            if (markers.has(node.name) && !(compact ? editingMarker(node.from, node.to) : touches(node.node.parent?.from ?? node.from, node.node.parent?.to ?? node.to))) {
                const parent = node.node.parent?.name;
                const source = state.sliceDoc(node.from, node.to);
                if (node.name === 'LinkMark' && !(['[', '![', ']'].includes(source) && ['Link', 'Image'].includes(parent)
                    && destinationFrom(node.node.parent, state, references))) return;
                if (node.name === 'CodeMark' && parent === 'FencedCode') {
                    const line = state.doc.lineAt(node.from);
                    if (!compact || touches(line.from, line.to)) return;
                }
                if (!compact && node.name === 'QuoteMark') return;
                const to = compact && ['HeaderMark', 'QuoteMark'].includes(node.name) && state.sliceDoc(node.to, node.to + 1) === ' '
                    ? node.to + 1 : node.to;
                ranges.push(Decoration.replace({}).range(node.from, to));
            }
        },
    });
    ranges.push(...detailDecorations(state, state.field(closedDetails, false) ?? new Set(), code, touches));
    return Decoration.set(ranges, true);
}

function visualMarkdown(file, compact = false) {
    const decorations = StateField.define({
        create: (state) => markdownDecorations(state, file, compact),
        update(decorations, transaction) {
            if (transaction.docChanged || transaction.selection || transaction.effects.some((effect) => effect.is(toggleDetails))
                || syntaxTree(transaction.startState) !== syntaxTree(transaction.state)) {
                return markdownDecorations(transaction.state, file, compact);
            }
            return decorations;
        },
        provide: (field) => EditorView.decorations.from(field),
    });
    return [EditorView.editorAttributes.of({ class: 'skills-md-editor' }), sourceHighlighting, closedDetails, decorations];
}

export function compactMarkdown() {
    return [markdown({ base: markdownLanguage, extensions: [GFM], codeLanguages: codeLanguage }), visualMarkdown({}, true)];
}

function modeFor(mode, file) {
    if (mode === 'md') {
        file.visualMarkdown ??= visualMarkdown(file);
        return [file.visualMarkdown, file.protectFrontmatter ? [hiddenFrontmatter, protectFrontmatter] : []];
    }
    return [lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), sourceHighlighting];
}

function languageFor(file) {
    if (file.kind === 'markdown' || file.kind === 'proposal') {
        return markdown({ base: markdownLanguage, extensions: [GFM], codeLanguages: codeLanguage });
    }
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

export function attachFileEditor(parent, file, { nonce, imageUrl, resolveImage, onChange, onOpenLink, onSave }) {
    file.imageUrl = resolveImage || (imageUrl && ((address) => {
        const linked = normalizeLink(file.path, address);
        return linked?.path && /\.(png|jpe?g|gif|webp|avif|bmp)$/i.test(linked.path) ? imageUrl(linked.path) : null;
    }));
    let view;
    const updateFile = EditorView.updateListener.of((update) => {
        file.editorState = update.state;
        if (update.docChanged) onChange(update.state.doc.toString());
    });
    const bindings = keymap.of([
        { key: 'Mod-s', run: () => { onSave(); return true; } },
        { key: 'Mod-a', run: (editor) => {
            const boundary = file.mode === 'md' && file.protectFrontmatter && frontmatterEnd(editor.state.doc.toString());
            if (!boundary) return false;
            editor.dispatch({ selection: EditorSelection.single(boundary, editor.state.doc.length) });
            return true;
        } },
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
            selection: { anchor: file.mode === 'md' && file.protectFrontmatter ? frontmatterEnd(file.draft) : 0 },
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
    const anchor = view.state.selection.main.head;
    const boundary = mode === 'md' && file.protectFrontmatter ? frontmatterEnd(view.state.doc.toString()) : 0;
    view.dispatch({ selection: anchor < boundary ? { anchor: boundary } : undefined,
        effects: [modeExtension.reconfigure(modeFor(mode, file)), EditorView.scrollIntoView(Math.max(anchor, boundary))] });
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
    if (command === 'underline') {
        const content = text || 'texto';
        if (range.from >= 3 && view.state.sliceDoc(range.from - 3, range.from) === '<u>'
            && view.state.sliceDoc(range.to, range.to + 4) === '</u>') {
            replaceSelection(view, content, 0, content.length, { from: range.from - 3, to: range.to + 4 });
        } else replaceSelection(view, `<u>${content}</u>`, 3, content.length, range);
    } else if (wrap) {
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
        const language = /^[a-z\d_+#.-]{1,48}$/i.test(value) ? value : '';
        let width = 3;
        for (const [part] of text.matchAll(/`+/g)) width = Math.max(width, part.length + 1);
        const fence = '`'.repeat(width);
        replaceSelection(view, `\n${fence}${language}\n${text || 'código'}\n${fence}\n`, fence.length + language.length + 2, (text || 'código').length, range);
    } else if (command === 'details') {
        const title = (value?.trim() || 'Detalhes').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const start = `\n<details>\n<summary>${title}</summary>\n\n`;
        replaceSelection(view, `${start}${text || 'Conteúdo'}\n\n</details>\n`, start.length, (text || 'Conteúdo').length, range);
    } else if (command === 'alert') {
        const kind = Object.hasOwn(alertLabels, value) ? value.toUpperCase() : 'NOTE';
        const start = `\n> [!${kind}]\n`;
        const lines = (text || 'Texto do alerta').split('\n').map((line) => `> ${line}`).join('\n');
        replaceSelection(view, `${start}${lines}\n`, start.length + 2, lines.length - 2, range);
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
