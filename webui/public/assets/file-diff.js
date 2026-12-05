import { buildDiffRows, computeLineChunks, diffContextRanges } from './file-diff-model.js';
import { dialog, element } from './skills-editor-dom.js';
import { editorIcon } from './skills-editor-tools.js';
import { ensureSkillsDiffStyle } from './skills-diff-style.js';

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

export function diffBlockChoices({ selected, onChoice, original, proposed, pending, disabled = false }) {
    const group = element('div', 'file-diff-block-controls');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Texto a usar no resultado');
    const choices = [['rejected', original, 'arrow-right'], ['accepted', proposed, 'arrow-left']];
    if (pending) choices.push(['pending', pending, 'refresh']);
    for (const [choice, label, icon] of choices) {
        const node = control('', () => onChoice(choice), 'file-diff-block-action');
        node.append(editorIcon(icon), element('span', 'file-diff-action-label', label));
        node.dataset.choice = choice;
        node.title = label;
        node.disabled = disabled;
        node.setAttribute('aria-pressed', String(selected === choice));
        group.append(node);
    }
    return group;
}

export async function showFileDiffDialog(parent, { original, proposed, chunks, left, right, selectable = false, ...options }) {
    await ensureSkillsDiffStyle(parent);
    if (!parent.isConnected) return null;
    const decisions = Object.create(null);
    const comparison = createFileDiff({
        original, proposed, chunks, left, right,
        renderChoices: selectable ? (chunk) => diffBlockChoices({
            selected: decisions[chunk.id] ?? 'accepted',
            original: 'Usar versão gravada', proposed: 'Usar rascunho',
            onChoice: (choice) => {
                decisions[chunk.id] = choice;
                comparison.updateChoices(chunk.id, choice);
            },
        }) : undefined,
    });
    comparison.root.classList.add('file-diff-confirmation');
    const approved = await dialog(parent, { ...options, body: comparison.root, keyboardAware: true, className: 'skills-diff-dialog' });
    return approved && selectable ? { content: comparison.compose(decisions) } : approved;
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
    blockHeader.append(heading);

    const grid = element('div', 'file-diff-grid');
    grid.tabIndex = 0;
    grid.setAttribute('role', 'region');
    grid.setAttribute('aria-label', 'Linhas de ' + left + ' e ' + right);
    const gridHeader = element('div', 'file-diff-grid-header');
    for (const [column, label] of [left, right].entries()) {
        const title = element('h5', '', label);
        const header = element('header', 'file-diff-column-head file-diff-column-' + (column === 0 ? 'removed' : 'added'));
        header.append(title);
        if (column === 1) gridHeader.append(element('span', 'file-diff-gutter'));
        gridHeader.append(header);
    }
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
    let bands;
    const targets = new Map();
    const choiceContainers = new Map();
    const unfolded = new Set();
    const model = buildDiffRows(originalLines, proposedLines, chunks, { limit: 0 });
    const compactRanges = diffContextRanges(model.total, model.chunkOffsets, chunks);

    function updateChoices(id, focusChoice) {
        if (!renderChoices) return;
        if (id == null) {
            for (const [chunkId] of choiceContainers) updateChoices(chunkId);
            return;
        }
        const entry = choiceContainers.get(id);
        if (!entry) return;
        entry.container.replaceChildren(renderChoices(entry.chunk));
        if (focusChoice) {
            index = entry.position;
            onPosition({ index, full });
            updateNavigation();
            markCurrent();
            entry.container.querySelector('[data-choice=' + focusChoice + ']')?.focus({ preventScroll: true });
        }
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
    }

    function layoutBands() {
        const ranges = full ? [{ offset: 0, limit: model.total, fold: false }] : compactRanges;
        bands = [];
        let cursor = 0;
        for (const range of ranges) {
            if (range.fold) {
                bands.push({ ...range, position: cursor++ });
                if (!unfolded.has(range.offset)) continue;
            }
            bands.push({ ...range, fold: false, position: cursor });
            cursor += range.limit;
        }
        total = cursor;
    }

    function visibleBands() {
        const view = [];
        const end = offset + rowsPerPage;
        for (const band of bands) {
            const count = band.fold ? 1 : band.limit;
            const start = Math.max(band.position, offset);
            const stop = Math.min(band.position + count, end);
            if (start >= stop) continue;
            view.push(band.fold ? band : { ...band, offset: band.offset + start - band.position, limit: stop - start });
        }
        return view;
    }

    function foldControl(band) {
        const opened = unfolded.has(band.offset);
        const label = (opened ? 'Recolher ' : 'Exibir ') + band.limit + (band.limit === 1 ? ' linha sem alterações' : ' linhas sem alterações');
        const toggle = control(label, () => {
            const top = toggle.getBoundingClientRect().top;
            if (opened) unfolded.delete(band.offset);
            else unfolded.add(band.offset);
            layoutBands();
            offset = Math.floor(band.position / rowsPerPage) * rowsPerPage;
            draw();
            const replacement = rowList.querySelector('[data-fold="' + band.offset + '"]');
            if (replacement) {
                grid.scrollTop += replacement.getBoundingClientRect().top - top;
                replacement.focus({ preventScroll: true });
            }
        }, 'file-diff-fold');
        toggle.dataset.fold = band.offset;
        toggle.setAttribute('aria-expanded', String(opened));
        toggle.prepend(editorIcon(opened ? 'chevron-up' : 'chevron-down'));
        return toggle;
    }

    function hunkHeader(position) {
        const chunk = chunks[position];
        const header = element('div', 'file-diff-row-hunk');
        header.append(element('span', 'file-diff-chunk-label', 'Alteração ' + (position + 1) + ' · ' + changeLabels[chunk.tag]));
        const container = element('div', 'file-diff-choices');
        choiceContainers.set(chunk.id, { chunk, container, position });
        updateChoices(chunk.id);
        header.append(container);
        return header;
    }

    function draw() {
        grid.hidden = !full && !chunks.length;
        const view = visibleBands();
        const windows = view.filter((band) => !band.fold);
        const compared = buildDiffRows(originalLines, proposedLines, chunks, { windows });
        const rows = document.createDocumentFragment();
        targets.clear();
        choiceContainers.clear();
        let cursor = 0;
        for (const band of view) {
            if (band.fold) {
                rows.append(foldControl(band));
                continue;
            }
            for (let count = 0; count < band.limit; count += 1) {
                const row = compared.rows[cursor++];
                const changed = row.chunkIndex != null;
                const paired = element('div', changed ? 'file-diff-row file-diff-row-change' : 'file-diff-row file-diff-row-context');
                paired.append(renderCell(row.left, 'left'), element('span', 'file-diff-gutter'), renderCell(row.right, 'right'));
                if (changed) paired.dataset.chunk = row.chunkIndex;
                if (changed && !targets.has(row.chunkIndex)) {
                    const target = renderChoices ? hunkHeader(row.chunkIndex) : paired;
                    target.dataset.hunk = row.chunkIndex;
                    targets.set(row.chunkIndex, target);
                    if (renderChoices) rows.append(target);
                }
                rows.append(paired);
            }
        }
        if (!view.length && !grid.hidden) rows.append(element('p', 'file-diff-message', 'Arquivos vazios'));
        rowList.replaceChildren(rows);
        grid.scrollTop = 0;
        markCurrent();
        pageBar.hidden = grid.hidden || total <= rowsPerPage;
        previousPage.disabled = offset === 0;
        nextPage.disabled = offset + rowsPerPage >= total;
        pageLabel.textContent = 'Trecho ' + (Math.floor(offset / rowsPerPage) + 1) + ' de ' + Math.ceil(total / rowsPerPage);
    }

    function goToSelection(redraw = false, jump = true) {
        if (redraw || !targets.has(index)) {
            const source = model.chunkOffsets[index];
            const band = bands.find((item) => !item.fold && item.offset <= source && source < item.offset + item.limit);
            const line = band ? band.position + source - band.offset : 0;
            offset = Math.floor(line / rowsPerPage) * rowsPerPage;
            draw();
        }
        markCurrent();
        const target = targets.get(index);
        if (target && jump) requestAnimationFrame(() => {
            if (!target.isConnected || targets.get(index) !== target) return;
            grid.scrollTop += target.getBoundingClientRect().top - gridHeader.getBoundingClientRect().bottom - 34;
        });
    }

    function markCurrent() {
        for (const [position, row] of targets) row.classList.toggle('file-diff-current-marker', position === index);
    }

    function setMode(showFull) {
        if (full === showFull) return;
        full = showFull;
        onPosition({ index, full });
        layoutBands();
        updateNavigation();
        goToSelection(true, full || index > 0);
    }

    function select(position) {
        if (position < 0 || position >= chunks.length || position === index) return;
        index = position;
        onPosition({ index, full });
        updateNavigation();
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
        if (targets.size && !targets.has(index)) {
            index = targets.keys().next().value;
            onPosition({ index, full });
            updateNavigation();
        }
        markCurrent();
        grid.focus({ preventScroll: true });
    }

    layoutBands();
    updateNavigation();
    goToSelection(true, full || index > 0);
    return {
        root, updateChoices,
        compose(overrides) {
            const decisions = Object.fromEntries(chunks.map((chunk) => [chunk.id, overrides[chunk.id] ?? 'accepted']));
            return composeDiff(originalLines, proposedLines, chunks, decisions);
        },
    };
}
