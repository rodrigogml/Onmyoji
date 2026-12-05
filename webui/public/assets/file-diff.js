import { element } from './skills-editor-dom.js';
import { editorIcon } from './skills-editor-tools.js';

const context = 3;
const newline = /[\n\u0085\u2028\u2029]$/u;
const changeLabels = { insert: 'Inclusão', delete: 'Exclusão', replace: 'Substituição' };

export function diffLines(text) {
    return text.match(/[^\n\u0085\u2028\u2029]*(?:[\n\u0085\u2028\u2029]|$)/gu)?.filter(Boolean) ?? [];
}

export function composeDiff(original, proposed, chunks, decisions) {
    const result = [];
    let cursor = 0;
    for (const chunk of chunks) {
        if (decisions[chunk.id] !== 'accepted') continue;
        result.push(original.slice(cursor, chunk.original_start - 1).join(''));
        result.push(proposed.slice(chunk.proposed_start - 1, chunk.proposed_end - 1).join(''));
        cursor = chunk.original_end - 1;
    }
    result.push(original.slice(cursor).join(''));
    return result.join('');
}

function control(label, onClick, className = '') {
    const node = element('button', `skills-review-button ${className}`.trim(), label);
    node.type = 'button';
    node.addEventListener('click', onClick);
    return node;
}

function coordinates(chunk, side) {
    return [chunk[`${side}_start`] - 1, chunk[`${side}_end`] - 1];
}

function excerpt(text, start, end, mark) {
    const list = element('ol', 'file-diff-lines');
    const first = Math.max(0, start - context);
    const last = Math.min(text.length, end + context);
    for (let index = first; index <= last; index += 1) {
        if (index === start && start === end) {
            list.append(element('li', 'file-diff-gap', 'Sem linhas neste bloco'));
        }
        if (index >= last) break;
        const line = text[index];
        const changed = index >= start && index < end;
        const row = element('li', changed ? `file-diff-line-${mark}` : '');
        const sign = element('span', 'file-diff-sign', changed ? (mark === 'added' ? '+' : '−') : '');
        sign.setAttribute('aria-hidden', 'true');
        const code = element('code', '', line.replace(newline, '') || '\u00a0');
        if (changed && !newline.test(line)) code.append(element('small', 'file-diff-eof', 'Sem quebra de linha no fim'));
        row.append(element('span', 'file-diff-number', String(index + 1)), sign, code);
        list.append(row);
    }
    return list;
}

function complete(text, chunks, side, mark) {
    const pane = element('pre', 'file-diff-full-text');
    let cursor = 0;
    const markers = [];
    for (const chunk of chunks) {
        const [start, end] = coordinates(chunk, side);
        pane.append(text.slice(cursor, start).join(''));
        const marker = element('span', start === end ? 'file-diff-boundary' : `file-diff-line-${mark}`, text.slice(start, end).join(''));
        markers.push(marker);
        pane.append(marker);
        cursor = end;
    }
    pane.append(text.slice(cursor).join(''));
    if (!text.length) pane.append(element('em', '', 'Arquivo vazio'));
    return { pane, markers };
}

/** Displays two complete documents and line-based change blocks, independently of where they are stored. */
export function createFileDiff({ original, proposed, chunks, left = 'Original', right = 'Proposta',
    index = 0, full = false, onPosition = () => {}, renderChoices }) {
    const documents = [diffLines(original), diffLines(proposed)];
    const sides = ['original', 'proposed'];
    const labels = [left, right];
    const marks = ['removed', 'added'];
    const root = element('section', 'file-diff');
    root.setAttribute('aria-label', `${left} e ${right}`);
    const bar = element('div', 'file-diff-bar');
    const modes = element('div', 'file-diff-modes');
    modes.setAttribute('role', 'group');
    modes.setAttribute('aria-label', 'Exibição da comparação');
    const changeMode = control('Alterações', () => setMode(false), 'file-diff-mode');
    const fullMode = control('Arquivos completos', () => setMode(true), 'file-diff-mode');
    modes.append(changeMode, fullMode);
    bar.append(modes);

    const navigation = element('div', 'file-diff-navigation');
    const previous = control('', () => move(-1), 'file-diff-arrow');
    previous.append(editorIcon('arrow-left'));
    previous.setAttribute('aria-label', 'Alteração anterior');
    previous.title = 'Alteração anterior';
    const next = control('', () => move(1), 'file-diff-arrow');
    next.append(editorIcon('arrow-right'));
    next.setAttribute('aria-label', 'Próxima alteração');
    next.title = 'Próxima alteração';
    const selector = element('select', 'file-diff-jump');
    selector.setAttribute('aria-label', 'Ir para alteração');
    for (const position of chunks.keys()) {
        const label = `${position + 1} / ${chunks.length}`;
        const option = element('option', '', label);
        option.value = String(position);
        selector.append(option);
    }
    selector.addEventListener('change', () => select(Number(selector.value)));
    navigation.append(previous, selector, next);
    navigation.hidden = !chunks.length;
    bar.append(navigation);

    const heading = element('h4', 'file-diff-current');
    heading.setAttribute('aria-live', 'polite');
    const blockHeader = element('div', 'file-diff-block-header');
    const choices = element('div', 'file-diff-choices');
    blockHeader.append(heading, choices);
    const columns = element('div', 'file-diff-columns');
    const columnsContent = labels.map((label, column) => {
        const section = element('section', 'file-diff-column');
        const title = element('h5', '', label);
        const range = element('span', 'file-diff-range');
        const header = element('header', `file-diff-column-head file-diff-column-${marks[column]}`);
        header.append(title, range);
        const scroll = element('div', 'file-diff-scroll');
        scroll.tabIndex = 0;
        scroll.setAttribute('role', 'region');
        scroll.setAttribute('aria-label', label);
        section.append(header, scroll);
        columns.append(section);
        return { range, scroll };
    });
    root.append(bar, blockHeader, columns);

    let fullColumns;
    let activeMarkers = [];
    index = Math.max(0, Math.min(index, chunks.length - 1));

    function updateChoices() {
        choices.replaceChildren();
        if (renderChoices && chunks[index]) choices.append(renderChoices(chunks[index]));
        choices.hidden = !choices.firstElementChild;
    }

    function draw(scrollToChange = false) {
        const chunk = chunks[index];
        previous.disabled = index === 0;
        next.disabled = index >= chunks.length - 1;
        selector.value = String(index);
        changeMode.setAttribute('aria-pressed', String(!full));
        fullMode.setAttribute('aria-pressed', String(full));
        heading.textContent = chunk ? `Alteração ${index + 1} de ${chunks.length} · ${changeLabels[chunk.tag]}`
            : 'Os documentos têm o mesmo conteúdo';
        updateChoices();
        columns.hidden = !full && !chunk;
        if (columns.hidden) return;
        if (full) fullColumns ??= sides.map((side, column) => complete(documents[column], chunks, side, marks[column]));
        for (const marker of activeMarkers) marker.classList.remove('file-diff-current-marker');
        activeMarkers = [];
        for (const [column, side] of sides.entries()) {
            const { range, scroll } = columnsContent[column];
            const [start, end] = chunk ? coordinates(chunk, side) : [0, 0];
            range.textContent = !chunk ? '' : start === end ? `Ponto de edição ${start + 1}`
                : end === start + 1 ? `Linha ${end}` : `Linhas ${start + 1}–${end}`;
            if (!full) {
                scroll.replaceChildren(excerpt(documents[column], start, end, marks[column]));
                scroll.scrollTop = 0;
                continue;
            }
            const { pane, markers } = fullColumns[column];
            if (scroll.firstChild !== pane) scroll.replaceChildren(pane);
            const marker = markers[index];
            if (marker) {
                marker.classList.add('file-diff-current-marker');
                activeMarkers.push(marker);
                if (scrollToChange) scroll.scrollTop += marker.getBoundingClientRect().top - scroll.getBoundingClientRect().top - 30;
            }
        }
    }

    function setMode(showFull) {
        full = showFull;
        onPosition({ index, full });
        draw(full);
    }

    function select(position) {
        if (position < 0 || position >= chunks.length || position === index) return;
        index = position;
        onPosition({ index, full });
        draw(true);
    }

    function move(offset) {
        const focused = document.activeElement;
        select(index + offset);
        if (focused.disabled) (offset > 0 ? previous : next).focus();
    }

    draw();
    if (full) requestAnimationFrame(() => { if (root.isConnected && full) draw(true); });
    return { root, updateChoices };
}
