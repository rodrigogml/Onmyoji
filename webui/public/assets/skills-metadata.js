import { isMap, isScalar, parseDocument } from './skills-yaml.js';

const fields = ['name', 'description'];

function metadataBounds(source) {
    const opening = /^---[ \t]*\n/.exec(source);
    if (!opening) return null;
    const start = opening[0].length;
    const closing = /^(?:---|\.\.\.)[ \t]*(?=\n|$)/m.exec(source.slice(start));
    return closing ? { start, end: start + closing.index, endOfHeader: start + closing.index + closing[0].length } : { start };
}

export function skillMetadataHeader(source) {
    const bounds = metadataBounds(source);
    return bounds ? source.slice(0, bounds.endOfHeader ?? bounds.start) : '';
}

export function readSkillMetadata(source) {
    const bounds = metadataBounds(source);
    if (!bounds) return { kind: 'legacy', fields: {} };
    const { start, end } = bounds;
    if (end === undefined) return { kind: 'invalid' };
    const text = source.slice(start, end);
    const doc = parseDocument(text, { keepSourceTokens: true });
    if (doc.errors.length || doc.warnings.length || (doc.contents && !isMap(doc.contents))) return { kind: 'invalid' };
    const map = doc.contents;
    const entries = {};
    for (const key of fields) {
        const entry = map?.items.find(({ key: node }) => isScalar(node) && node.value === key);
        if (!entry) {
            if (map?.flow) return { kind: 'raw' };
            continue;
        }
        const value = entry.value;
        if (!isScalar(value) || (value.value !== null && typeof value.value !== 'string') || !value.range) return { kind: 'raw' };
        entries[key] = value;
    }
    return { kind: 'yaml', fields: entries, start, text };
}

export function editSkillMetadata(source, metadata, values) {
    const serialized = {};
    for (const key of fields) {
        if (typeof values[key] !== 'string' || !values[key].trim()) throw new Error('Preencha o nome e a descrição da skill.');
        serialized[key] = JSON.stringify(values[key]);
    }
    if (metadata.kind === 'legacy') {
        const header = fields.map((key) => `${key}: ${serialized[key]}\n`).join('');
        return [{ from: 0, to: 0, insert: `---\n${header}---\n${source ? '\n' : ''}` }];
    }
    if (metadata.kind !== 'yaml') throw new Error('Abra o modo Raw para editar este cabeçalho.');
    const changes = [];
    const additions = [];
    for (const key of fields) {
        const node = metadata.fields[key];
        if (!node) {
            additions.push(`${key}: ${serialized[key]}\n`);
            continue;
        }
        if (node.value === values[key]) continue;
        const [start, end] = node.range;
        let insert = serialized[key];
        if (node.srcToken?.type === 'block-scalar') {
            insert += node.srcToken.props.slice(1).map((property) => property.source).join('');
            const blankLines = /\n(?:[ \t]*\n)+$/.exec(node.srcToken.source)?.[0];
            if (blankLines) insert += blankLines.slice(1);
        } else if (start === end) {
            if (!/\s/.test(metadata.text[start - 1] || '')) insert = ` ${insert}`;
            if (metadata.text[start] === '#') insert += ' ';
        }
        changes.push({ from: metadata.start + start, to: metadata.start + end, insert });
    }
    if (additions.length) {
        const end = metadata.start + metadata.text.length;
        changes.push({ from: end, to: end, insert: additions.join('') });
    }
    return changes.sort((left, right) => left.from - right.from);
}
