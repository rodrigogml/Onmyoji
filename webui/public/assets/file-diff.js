import { buildDiffRows, computeLineChunks } from './file-diff-model.js';
import { dialog, element } from './skills-editor-dom.js';
import { editorIcon } from './skills-editor-tools.js';

const rowsPerPage = 1500;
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
    const node = element('button', ('skills-review-button ' + className).trim(), label);
    node.type = 'button';
    node.addEventListener('click', onClick);
    return node;
}

function arrow(label, icon, handler) {
    const node = control('', handler, 'file-diff-arrow');
    node.append(editorIcon(icon));
    node.setAttribute('aria-label', label);
    node.title = label;
    return node;
}

function renderCell(line, side) {
    const cell = element('div', 'file-diff-cell file-diff-' + side);
    if (!line) {
        cell.classList.add('file-diff-empty');
        cell.setAttribute('aria-hidden', 'true');
        return cell;
    }
    cell.dataset.line = line.number;
    const number = element('span', 'file-diff-number', String(line.number));
    number.setAttribute('aria-hidden', 'true');
    const code = element('code', 'file-diff-code');
    const sign = element('span', 'file-diff-sign');
    sign.setAttribute('aria-hidden', 'true');
    if (line.kind === 'context') {
        code.textContent = line.text || '\u00a0';
    } else {
        cell.classList.add('file-diff-line-' + line.kind);
        sign.textContent = line.kind === 'added' ? '+' : '−';
        for (const segment of line.segments) {
            if (segment.changed) code.append(element('mark', 'file-diff-inline-' + line.kind, segment.text));
            else code.append(segment.text);
        }
        if (!line.text) code.append('\u00a0');
        if (line.eof) code.append(element('small', 'file-diff-eof', 'Sem quebra de linha no fim'));
    }
    cell.append(number, sign, code);
    return cell;
}

function interval(chunk, side) {
    if (!chunk) return '';
    const start = chunk[side + '_start'];
    const end = chunk[side + '_end'];
    if (start === end) return 'Ponto de edição ' + start;
    return end === start + 1 ? 'Linha ' + start : 'Linhas ' + start + '–' + (end - 1);
}

export function showFileDiffDialog(parent, { original, proposed, chunks, left, right, ...options }) {
    const { root } = createFileDiff({ original, proposed, chunks, left, right });
    return dialog(parent, { ...options, body: root, keyboardAware: true, className: 'skills-diff-dialog' });
}

/** Displays aligned change blocks or complete documents in a single scrolling pane. */
export function createFileDiff({ original, proposed, chunks, left = 'Original', right = 'Proposta',
    index = 0, full = false, onPosition = () => {}, renderChoices }) {
    const originalLines = diffLines(original);
    const proposedLines = diffLines(proposed);
    chunks ??= computeLineChunks(originalLines, proposedLines);
    const removed = chunks.reduce((count, chunk) => count + chunk.original_end - chunk.original_start, 0);
    const added = chunks.reduce((count, chunk) => count + chunk.proposed_end - chunk.proposed_start, 0);
    const root = element('section', 'file-diff');
    root.setAttribute('aria-label', left + ' e ' + right);

    const bar = element('div', 'file-diff-bar');
    const modes = element('div', 'file-diff-modes');
    modes.setAttribute('role', 'group');
    modes.setAttribute('aria-label', 'Exibição da comparação');
    const changeMode = control('Alterações', () => setMode(false), 'file-diff-mode');
    const fullMode = control('Arquivos completos', () => setMode(true), 'file-diff-mode');
    modes.append(changeMode, fullMode);
    const totals = element('div', 'file-diff-totals');
    const addedTotal = element('span', 'file-diff-added-total', '+' + added);
    const removedTotal = element('span', 'file-diff-removed-total', '−' + removed);
    addedTotal.setAttribute('aria-label', added + ' linhas adicionadas');
    removedTotal.setAttribute('aria-label', removed + ' linhas removidas');
    totals.append(addedTotal, removedTotal);

    const navigation = element('div', 'file-diff-navigation');
    const previous = arrow('Alteração anterior', 'arrow-left', () => move(-1));
    const next = arrow('Próxima alteração', 'arrow-right', () => move(1));
    const manyChanges = chunks.length > rowsPerPage;
    const selector = element(manyChanges ? 'input' : 'select', 'file-diff-jump');
    selector.setAttribute('aria-label', 'Ir para alteração');
    const selectedOption = manyChanges ? null : element('option');
    let optionsLoaded = false;
    function populateJump() {
        if (optionsLoaded) return;
        const options = document.createDocumentFragment();
        for (const position of chunks.keys()) {
            const option = element('option', '', (position + 1) + ' / ' + chunks.length);
            option.value = String(position);
            options.append(option);
        }
        selector.replaceChildren(options);
        selector.value = String(index);
        optionsLoaded = true;
    }
    if (manyChanges) {
        selector.type = 'number';
        selector.min = '1';
        selector.max = String(chunks.length);
        selector.title = 'Ir para alteração de 1 a ' + chunks.length;
        selector.addEventListener('change', () => {
            const desired = selector.valueAsNumber - 1;
            if (selector.checkValidity() && Number.isInteger(desired)) select(desired);
            selector.value = String(index + 1);
        });
        selector.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') {
                event.preventDefault();
                selector.blur();
            }
        });
    } else {
        selector.append(selectedOption);
        selector.addEventListener('focus', populateJump);
        selector.addEventListener('change', () => select(Number(selector.value)));
    }
    navigation.append(previous, selector, next);
    navigation.hidden = !chunks.length;
    bar.append(modes, totals, navigation);

    const blockHeader = element('div', 'file-diff-block-header');
    const heading = element('h4', 'file-diff-current');
    heading.setAttribute('aria-live', 'polite');
    const choices = element('div', 'file-diff-choices');
    blockHeader.append(heading, choices);

    const grid = element('div', 'file-diff-grid');
    grid.tabIndex = 0;
    grid.setAttribute('role', 'region');
    grid.setAttribute('aria-label', 'Linhas de ' + left + ' e ' + right);
    const gridHeader = element('div', 'file-diff-grid-header');
    const ranges = [left, right].map((label, column) => {
        const title = element('h5', '', label);
        const range = element('span', 'file-diff-range');
        const header = element('header', 'file-diff-column-head file-diff-column-' + (column === 0 ? 'removed' : 'added'));
        header.append(title, range);
        gridHeader.append(header);
        return range;
    });
    const rowList = element('div', 'file-diff-rows');
    grid.append(gridHeader, rowList);
    const pageBar = element('div', 'file-diff-pagination');
    const previousPage = arrow('Trecho anterior', 'arrow-left', () => turnPage(-1));
    const nextPage = arrow('Próximo trecho', 'arrow-right', () => turnPage(1));
    const pageLabel = element('span', '', '');
    pageLabel.setAttribute('role', 'status');
    pageBar.append(previousPage, pageLabel, nextPage);
    root.append(bar, blockHeader, grid, pageBar);

    index = Math.max(0, Math.min(index, chunks.length - 1));
    let offset = 0;
    let total = 0;
    const offsets = buildDiffRows(originalLines, proposedLines, chunks, { limit: 0 }).chunkOffsets;

    function updateChoices() {
        choices.replaceChildren();
        if (renderChoices && chunks[index]) choices.append(renderChoices(chunks[index]));
        choices.hidden = !choices.firstElementChild;
    }

    function updateNavigation() {
        previous.disabled = index === 0;
        next.disabled = index >= chunks.length - 1;
        if (selectedOption && !optionsLoaded) {
            selectedOption.value = String(index);
            selectedOption.textContent = (index + 1) + ' / ' + chunks.length;
        }
        selector.value = String(manyChanges ? index + 1 : index);
        changeMode.setAttribute('aria-pressed', String(!full));
        fullMode.setAttribute('aria-pressed', String(full));
        const chunk = chunks[index];
        heading.textContent = chunk ? 'Alteração ' + (index + 1) + ' de ' + chunks.length + ' · ' + changeLabels[chunk.tag]
            : 'Os documentos têm o mesmo conteúdo';
        ranges[0].textContent = full ? originalLines.length + ' linhas' : interval(chunk, 'original');
        ranges[1].textContent = full ? proposedLines.length + ' linhas' : interval(chunk, 'proposed');
        updateChoices();
    }

    function draw(jump = false) {
        grid.hidden = !full && !chunks.length;
        const model = buildDiffRows(originalLines, proposedLines, chunks, { index: full ? null : index, offset, limit: rowsPerPage });
        total = model.total;
        const rows = document.createDocumentFragment();
        let activeRow;
        for (const row of model.rows) {
            const paired = element('div', row.chunkIndex == null ? 'file-diff-row file-diff-row-context' : 'file-diff-row file-diff-row-change');
            paired.append(renderCell(row.left, 'left'), renderCell(row.right, 'right'));
            if (!activeRow && row.chunkIndex === index) {
                activeRow = paired;
                if (full) paired.classList.add('file-diff-current-marker');
            }
            rows.append(paired);
        }
        if (!model.rows.length && !grid.hidden) rows.append(element('p', 'file-diff-message', 'Arquivos vazios'));
        rowList.replaceChildren(rows);
        grid.scrollTop = 0;
        if (jump && activeRow) {
            requestAnimationFrame(() => {
                if (!activeRow.isConnected) return;
                grid.scrollTop = activeRow.getBoundingClientRect().top - rowList.getBoundingClientRect().top;
            });
        }
        pageBar.hidden = grid.hidden || total <= rowsPerPage;
        previousPage.disabled = offset === 0;
        nextPage.disabled = offset + rowsPerPage >= total;
        pageLabel.textContent = 'Linhas comparadas ' + (offset + 1) + '–' + Math.min(offset + rowsPerPage, total) + ' de ' + total;
    }

    function goToSelection() {
        offset = full && chunks.length ? Math.floor(offsets[index] / rowsPerPage) * rowsPerPage : 0;
        updateNavigation();
        draw(full);
    }

    function setMode(showFull) {
        if (full === showFull) return;
        full = showFull;
        onPosition({ index, full });
        goToSelection();
    }

    function select(position) {
        if (position < 0 || position >= chunks.length || position === index) return;
        index = position;
        onPosition({ index, full });
        goToSelection();
    }

    function move(delta) {
        const focused = document.activeElement;
        select(index + delta);
        if (focused?.disabled) (delta > 0 ? previous : next).focus();
    }

    function turnPage(delta) {
        const position = offset + delta * rowsPerPage;
        if (position < 0 || position >= total) return;
        offset = position;
        draw();
        grid.focus({ preventScroll: true });
    }

    goToSelection();
    return { root, updateChoices };
}
