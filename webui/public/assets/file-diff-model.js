const lineEnding = /(?:\r\n|[\n\r\u0085\u2028\u2029])$/u;
const lineBudget = 300_000;
const matrixLimit = 100_000;
const inlineBudget = 20_000;
const inlineLengthLimit = 8_192;
const wordSegmenter = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter(undefined, { granularity: 'word' }) : null;
const graphemeSegmenter = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter(undefined, { granularity: 'grapheme' }) : null;

function words(text) {
    if (wordSegmenter) return [...wordSegmenter.segment(text)].map(({ segment }) => segment);
    return text.match(/[\p{L}\p{M}\p{N}_]+|\s+|[^\s]/gu) ?? [];
}

function graphemes(text) {
    return [...graphemeSegmenter.segment(text)].map(({ segment }) => segment);
}

function uniquePositions(values, start, end) {
    const positions = new Map();
    for (let index = start; index < end; index += 1) {
        const value = values[index];
        positions.set(value, positions.has(value) ? -1 : index);
    }
    return positions;
}

function orderedAnchors(before, after, leftStart, leftEnd, rightStart, rightEnd) {
    const leftPositions = uniquePositions(before, leftStart, leftEnd);
    const rightPositions = uniquePositions(after, rightStart, rightEnd);
    const anchors = [];
    const tails = [];
    for (const [value, left] of leftPositions) {
        const right = rightPositions.get(value);
        if (left < 0 || right == null || right < 0) continue;
        let low = 0;
        let high = tails.length;
        while (low < high) {
            const middle = Math.floor((low + high) / 2);
            if (anchors[tails[middle]].right < right) low = middle + 1;
            else high = middle;
        }
        const previous = low > 0 ? tails[low - 1] : undefined;
        tails[low] = anchors.length;
        anchors.push({ left, right, previous });
    }
    const ordered = [];
    for (let index = tails.at(-1); index !== undefined; index = anchors[index].previous) {
        ordered.push(anchors[index]);
    }
    return ordered.reverse();
}

function matrixMatches(before, after, leftStart, leftEnd, rightStart, rightEnd, append) {
    const height = leftEnd - leftStart + 1;
    const width = rightEnd - rightStart + 1;
    const matrix = new Uint16Array(height * width);
    for (let row = height - 2; row >= 0; row -= 1) {
        for (let column = width - 2; column >= 0; column -= 1) {
            const current = row * width + column;
            matrix[current] = before[leftStart + row] === after[rightStart + column]
                ? 1 + matrix[current + width + 1]
                : Math.max(matrix[current + width], matrix[current + 1]);
        }
    }
    let row = 0;
    let column = 0;
    while (row < height - 1 && column < width - 1) {
        if (before[leftStart + row] === after[rightStart + column]) {
            append(leftStart + row, rightStart + column, 1);
            row += 1;
            column += 1;
        } else if (matrix[(row + 1) * width + column] >= matrix[row * width + column + 1]) {
            row += 1;
        } else {
            column += 1;
        }
    }
}

function sequenceMatches(before, after, budget, useAnchors = false) {
    const matches = [];
    function append(left, right, count) {
        if (!count) return;
        const previous = matches.at(-1);
        if (previous && previous.left + previous.count === left && previous.right + previous.count === right) previous.count += count;
        else matches.push({ left, right, count });
    }
    function match(leftStart, leftEnd, rightStart, rightEnd, anchorsAllowed) {
        let prefix = 0;
        const maxPrefix = Math.min(leftEnd - leftStart, rightEnd - rightStart);
        while (prefix < maxPrefix && before[leftStart + prefix] === after[rightStart + prefix]) prefix += 1;
        append(leftStart, rightStart, prefix);
        leftStart += prefix;
        rightStart += prefix;
        let suffix = 0;
        const maxSuffix = Math.min(leftEnd - leftStart, rightEnd - rightStart);
        while (suffix < maxSuffix && before[leftEnd - suffix - 1] === after[rightEnd - suffix - 1]) suffix += 1;
        leftEnd -= suffix;
        rightEnd -= suffix;

        if (leftStart < leftEnd && rightStart < rightEnd) {
            const cells = (leftEnd - leftStart + 1) * (rightEnd - rightStart + 1);
            if (cells <= Math.min(budget, matrixLimit)) {
                budget -= cells;
                matrixMatches(before, after, leftStart, leftEnd, rightStart, rightEnd, append);
            } else if (anchorsAllowed) {
                // Em mudanças grandes, linhas únicas em ordem preservam o contexto sem exigir uma matriz quadrática.
                for (const { left, right } of orderedAnchors(before, after, leftStart, leftEnd, rightStart, rightEnd)) {
                    match(leftStart, left, rightStart, right, false);
                    append(left, right, 1);
                    leftStart = left + 1;
                    rightStart = right + 1;
                }
                match(leftStart, leftEnd, rightStart, rightEnd, false);
            }
        }
        append(leftEnd, rightEnd, suffix);
    }
    match(0, before.length, 0, after.length, useAnchors);
    return matches;
}

function visitRanges(before, after, matches, onChanged, onEqual) {
    let leftStart = 0;
    let rightStart = 0;
    for (const { left, right, count } of matches) {
        if (left > leftStart || right > rightStart) onChanged(leftStart, left, rightStart, right);
        onEqual?.(left, right, count);
        leftStart = left + count;
        rightStart = right + count;
    }
    if (leftStart < before.length || rightStart < after.length) onChanged(leftStart, before.length, rightStart, after.length);
}

/** Retorna coordenadas 1-based com fim exclusivo, iguais às usadas pelos blocos do servidor. */
export function computeLineChunks(originalLines, proposedLines) {
    const chunks = [];
    const matches = sequenceMatches(originalLines, proposedLines, lineBudget, true);
    visitRanges(originalLines, proposedLines, matches, (leftStart, leftEnd, rightStart, rightEnd) => {
        chunks.push({
            id: `local-${chunks.length}`,
            tag: leftStart === leftEnd ? 'insert' : rightStart === rightEnd ? 'delete' : 'replace',
            original_start: leftStart + 1, original_end: leftEnd + 1,
            proposed_start: rightStart + 1, proposed_end: rightEnd + 1,
        });
    });
    return chunks;
}

function span(text, changed) {
    return text ? [{ text, changed }] : [];
}

/** Marca palavras alteradas e refina os trechos substituídos por grafemas, quando cabe no orçamento. */
export function inlineSegments(before, after) {
    if (before === after) return { before: span(before, false), after: span(after, false) };
    if (!before || !after || !graphemeSegmenter || before.length + after.length > inlineLengthLimit) {
        return { before: span(before, true), after: span(after, true) };
    }
    const result = { before: [], after: [] };
    let remaining = inlineBudget;
    function append(side, text, changed) {
        if (!text) return;
        const previous = result[side].at(-1);
        if (previous?.changed === changed) previous.text += text;
        else result[side].push({ text, changed });
    }
    function compare(left, right, refine) {
        const maxCells = (left.length + 1) * (right.length + 1);
        const budget = Math.min(remaining, maxCells);
        remaining -= budget;
        const matches = sequenceMatches(left, right, budget);
        visitRanges(left, right, matches, (leftStart, leftEnd, rightStart, rightEnd) => {
            const from = left.slice(leftStart, leftEnd).join('');
            const to = right.slice(rightStart, rightEnd).join('');
            if (refine && from && to) compare(graphemes(from), graphemes(to), false);
            else {
                append('before', from, true);
                append('after', to, true);
            }
        }, (leftStart, _rightStart, count) => {
            const text = left.slice(leftStart, leftStart + count).join('');
            append('before', text, false);
            append('after', text, false);
        });
    }
    compare(words(before), words(after), true);
    return result;
}

function coordinates(chunk) {
    return [chunk.original_start - 1, chunk.original_end - 1, chunk.proposed_start - 1, chunk.proposed_end - 1];
}

function cell(value, index, kind) {
    if (value === undefined) return null;
    const text = value.replace(lineEnding, '');
    return { number: index + 1, text, kind, segments: span(text, false), eof: text === value };
}

/** Alinha as linhas em duas colunas, com janelas ordenadas e disjuntas antes da paginação. */
export function buildDiffRows(originalLines, proposedLines, chunks, {
    index = null, context = 3, offset = 0, limit = Infinity, windows = [{ offset, limit }],
} = {}) {
    const rows = [];
    const chunkOffsets = new Array(chunks.length).fill(null);
    let total = 0;
    let firstChange = null;
    let windowIndex = 0;

    function append(leftStart, leftEnd, rightStart, rightEnd, chunkIndex = null) {
        const count = Math.max(leftEnd - leftStart, rightEnd - rightStart);
        const changed = chunkIndex !== null;
        if (changed) {
            chunkOffsets[chunkIndex] = total;
            firstChange ??= total;
        }
        for (let window = windows[windowIndex]; window && window.offset < total + count; window = windows[windowIndex]) {
            const start = Math.max(0, window.offset - total);
            const end = Math.min(count, window.offset + window.limit - total);
            for (let row = start; row < end; row += 1) {
                const a = leftStart + row;
                const b = rightStart + row;
                const left = cell(a < leftEnd ? originalLines[a] : undefined, a, changed ? 'removed' : 'context');
                const right = cell(b < rightEnd ? proposedLines[b] : undefined, b, changed ? 'added' : 'context');
                if (changed && left && right) {
                    const segments = inlineSegments(left.text, right.text);
                    left.segments = segments.before;
                    right.segments = segments.after;
                }
                rows.push({ left, right, chunkIndex });
            }
            if (window.offset + window.limit > total + count) break;
            windowIndex += 1;
        }
        total += count;
    }

    const leftLength = originalLines.length;
    const rightLength = proposedLines.length;
    if (index === null) {
        let leftCursor = 0;
        let rightCursor = 0;
        for (const [chunkIndex, chunk] of chunks.entries()) {
            const [leftStart, leftEnd, rightStart, rightEnd] = coordinates(chunk);
            append(leftCursor, leftStart, rightCursor, rightStart);
            append(leftStart, leftEnd, rightStart, rightEnd, chunkIndex);
            leftCursor = leftEnd;
            rightCursor = rightEnd;
        }
        append(leftCursor, leftLength, rightCursor, rightLength);
    } else if (chunks[index]) {
        const [leftStart, leftEnd, rightStart, rightEnd] = coordinates(chunks[index]);
        const previous = chunks[index - 1] ? coordinates(chunks[index - 1]) : [0, 0, 0, 0];
        const next = chunks[index + 1] ? coordinates(chunks[index + 1]) : [leftLength, leftLength, rightLength, rightLength];
        const before = Math.min(context, leftStart - previous[1], rightStart - previous[3]);
        const after = Math.min(context, next[0] - leftEnd, next[2] - rightEnd);
        append(leftStart - before, leftStart, rightStart - before, rightStart);
        append(leftStart, leftEnd, rightStart, rightEnd, index);
        append(leftEnd, leftEnd + after, rightEnd, rightEnd + after);
    }
    return { rows, total, firstChange, chunkOffsets };
}

/** Define trechos sem alterações recolhíveis, preservando contexto ao redor dos blocos. */
export function diffContextRanges(total, chunkOffsets, chunks, context = 3) {
    const ranges = [];
    let cursor = 0;
    for (const [index, chunk] of chunks.entries()) {
        const start = Math.max(0, chunkOffsets[index] - context);
        const count = Math.max(chunk.original_end - chunk.original_start, chunk.proposed_end - chunk.proposed_start);
        const end = Math.min(total, chunkOffsets[index] + count + context);
        if (start > cursor + 1) {
            ranges.push({ offset: cursor, limit: start - cursor, fold: true });
            cursor = start;
        }
        const last = ranges.at(-1);
        if (last && !last.fold) last.limit = end - last.offset;
        else ranges.push({ offset: cursor, limit: end - cursor, fold: false });
        cursor = end;
    }
    if (cursor < total) ranges.push({ offset: cursor, limit: total - cursor, fold: true });
    return ranges;
}
