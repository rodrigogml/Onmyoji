import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildDiffRows, computeLineChunks, diffContextRanges, inlineSegments } from '../webui/public/assets/file-diff-model.js';

test('retains common words and marks only the altered graphemes inside replacement words', () => {
    const before = 'Cor antiga e Cafe\u0301';
    const after = 'Cor antiga e Café';
    const segments = inlineSegments(before, after);
    assert.deepEqual(segments.before, [{ text: 'Cor antiga e Caf', changed: false }, { text: 'e\u0301', changed: true }]);
    assert.deepEqual(segments.after, [{ text: 'Cor antiga e Caf', changed: false }, { text: 'é', changed: true }]);
    assert.deepEqual(inlineSegments('A 👩🏽‍💻 fez', 'A 👨🏽‍💻 fez').before, [
        { text: 'A ', changed: false }, { text: '👩🏽‍💻', changed: true }, { text: ' fez', changed: false },
    ]);
    const multiple = inlineSegments('O gato viu uma bola.', 'O pato viu uma mola.');
    assert.deepEqual(multiple.before.filter(({ changed }) => changed).map(({ text }) => text), ['g', 'b']);
});

test('produces one-based exclusive chunks that transform the original into the proposed text', () => {
    const original = ['Abertura\n', 'Excluir\n', 'Ponte A\n', 'Cor azul\n', 'Ponte B\n', 'Fecho'];
    const proposed = ['Abertura\n', 'Ponte A\n', 'Cor verde\n', 'Ponte B\n', 'Inserir\n', 'Fecho'];
    const chunks = computeLineChunks(original, proposed);
    assert.deepEqual(chunks.map((chunk) => [chunk.tag, chunk.original_start, chunk.original_end, chunk.proposed_start, chunk.proposed_end]), [
        ['delete', 2, 3, 2, 2], ['replace', 4, 5, 3, 4], ['insert', 6, 6, 5, 6],
    ]);
    const text = original.slice();
    for (const chunk of chunks.toReversed()) {
        const inserted = proposed.slice(chunk.proposed_start - 1, chunk.proposed_end - 1);
        text.splice(chunk.original_start - 1, chunk.original_end - chunk.original_start, ...inserted);
    }
    assert.deepEqual(text, proposed);
    assert.deepEqual(computeLineChunks([], []), []);
});

test('aligns context, paired replacements and blank counterpart rows across earlier edits', () => {
    const original = ['Abertura\n', 'Excluir\n', 'Ponte A\n', 'Cor azul\n', 'Segunda cor\n', 'Ponte B\n', 'Fecho'];
    const proposed = ['Abertura\n', 'Ponte A\n', 'Cor verde\n', 'Ponte B\n', 'Inserir\n', 'Fecho'];
    const chunks = computeLineChunks(original, proposed);
    const full = buildDiffRows(original, proposed, chunks);
    assert.deepEqual(full.rows.map(({ left, right, chunkIndex }) => [left?.number, right?.number, chunkIndex]), [
        [1, 1, null], [2, undefined, 0], [3, 2, null], [4, 3, 1], [5, undefined, 1], [6, 4, null], [undefined, 5, 2], [7, 6, null],
    ]);
    const selected = buildDiffRows(original, proposed, chunks, { index: 1, context: 3 });
    assert.deepEqual(selected.rows, full.rows.slice(2, 6));
    assert.deepEqual(selected.chunkOffsets, [null, 1, null]);
    assert.equal(selected.firstChange, 1);
    assert.equal(selected.rows[1].left.kind, 'removed');
    assert.equal(selected.rows[1].right.kind, 'added');
    assert.equal(selected.rows[2].right, null);
    assert.equal(selected.rows[3].right.kind, 'context');
});

test('recognizes added final line breaks and preserves the original side number', () => {
    const original = ['Última linha'];
    const proposed = ['Última linha\n'];
    const { rows } = buildDiffRows(original, proposed, computeLineChunks(original, proposed));
    assert.equal(rows.length, 1);
    assert.equal(rows[0].left.number, 1);
    assert.equal(rows[0].left.eof, true);
    assert.equal(rows[0].right.eof, false);
    assert.deepEqual(rows[0].left.segments, [{ text: 'Última linha', changed: false }]);
    assert.deepEqual(buildDiffRows([], [], []).rows, []);
});

test('returns only the requested row window even in a file with half a million lines', () => {
    const original = new Array(500_000).fill('contexto\n');
    const proposed = original.slice();
    proposed[250_000] = 'modificado\n';
    const chunks = computeLineChunks(original, proposed);
    const page = buildDiffRows(original, proposed, chunks, { offset: 249_999, limit: 3 });
    assert.equal(page.rows.length, 3);
    assert.equal(page.total, 500_000);
    assert.equal(page.firstChange, 250_000);
    assert.deepEqual(page.chunkOffsets, [250_000]);
    assert.deepEqual(page.rows.map(({ left, right }) => [left?.number, right?.kind]), [
        [250_000, 'context'], [250_001, 'added'], [250_002, 'context'],
    ]);
});

test('uses ordered unique lines to retain context without a large matrix', () => {
    const original = Array.from({ length: 600 }, (_, index) => `${index % 100 === 0 ? 'Ponte' : 'Antes'} ${index}\n`);
    const proposed = Array.from({ length: 600 }, (_, index) => `${index % 100 === 0 ? 'Ponte' : 'Depois'} ${index}\n`);
    const chunks = computeLineChunks(original, proposed);
    assert.deepEqual(chunks.map(({ original_start, original_end }) => [original_start, original_end]), [
        [2, 101], [102, 201], [202, 301], [302, 401], [402, 501], [502, 601],
    ]);
});

test('folds only unchanged runs and materializes disjoint windows in document order', () => {
    const original = Array.from({ length: 60 }, (_, index) => `Contexto ${index}\n`);
    const proposed = original.slice();
    proposed[9] = 'Primeira mudança\n';
    proposed.splice(49, 1);
    const chunks = computeLineChunks(original, proposed);
    const { total, chunkOffsets } = buildDiffRows(original, proposed, chunks, { limit: 0 });
    assert.equal(total, 60);
    assert.deepEqual(chunkOffsets, [9, 49]);
    const ranges = diffContextRanges(total, chunkOffsets, chunks);
    assert.deepEqual(ranges, [
        { offset: 0, limit: 6, fold: true }, { offset: 6, limit: 7, fold: false },
        { offset: 13, limit: 33, fold: true }, { offset: 46, limit: 7, fold: false },
        { offset: 53, limit: 7, fold: true },
    ]);
    const visible = buildDiffRows(original, proposed, chunks, { windows: ranges.filter((range) => !range.fold) });
    assert.deepEqual(visible.rows.map((row) => row.left.number), [7, 8, 9, 10, 11, 12, 13, 47, 48, 49, 50, 51, 52, 53]);
    assert.deepEqual(visible.rows.filter((row) => row.chunkIndex !== null).map((row) => row.right?.text), ['Primeira mudança', undefined]);
});
