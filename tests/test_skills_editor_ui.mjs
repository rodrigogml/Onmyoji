import assert from 'node:assert/strict';
import { test } from 'node:test';
import { EditorState, GFM, markdown, markdownLanguage } from '../webui/public/assets/skills-code-editor.js';
import { normalizeLink } from '../webui/public/assets/skills-editor-dom.js';
import { linkAt } from '../webui/public/assets/skills-markdown.js';
import { editSkillMetadata, readSkillMetadata, skillMetadataHeader } from '../webui/public/assets/skills-metadata.js';
import { applyDefinitionDraftEdits, applySourceEdits, changed } from '../webui/public/assets/skills-workspaces.js';

function edit(source, values) {
    const changes = editSkillMetadata(source, readSkillMetadata(source), values);
    return changes.reverse().reduce((text, { from, to, insert }) => text.slice(0, from) + insert + text.slice(to), source);
}

test('edits only the selected YAML scalar spans in a skill definition', () => {
    const source = '---\n# Keep a record\nname: &original guia # ordinary comment\n'
        + 'description: >- # existing inline comment\n  A folded\n  description\n\noptions: {other: field}\n---\n# Guia\n';
    const current = readSkillMetadata(source);
    assert.equal(current.fields.description.value, 'A folded description');
    const result = edit(source, { name: 'novo', description: 'Primeiro\nSegundo' });
    assert.equal(result, '---\n# Keep a record\nname: &original "novo" # ordinary comment\n'
        + 'description: "Primeiro\\nSegundo" # existing inline comment\n\noptions: {other: field}\n---\n# Guia\n');
    const updated = readSkillMetadata(result);
    assert.equal(updated.fields.description.value, 'Primeiro\nSegundo');
    assert.deepEqual(editSkillMetadata(result, updated, { name: 'novo', description: 'Primeiro\nSegundo' }), []);
});

test('adds metadata to legacy Markdown and distinguishes unsupported and invalid YAML', () => {
    const original = '# Guia\n\nTexto original.\n';
    assert.equal(edit(original, { name: 'guia', description: 'Uso' }), `---\nname: "guia"\ndescription: "Uso"\n---\n\n${original}`);
    assert.equal(readSkillMetadata('---\nname: [entrada\n---\n').kind, 'invalid');
    assert.equal(readSkillMetadata('---\nname: \"guia\"\n# sem encerramento\n').kind, 'invalid');
    assert.equal(readSkillMetadata('---\nname: [válido, mas complexo]\n---\n').kind, 'raw');
});

test('adds catalog metadata edits to the existing buffer while leaving the saved file intact', () => {
    const content = '---\nname: guia\ndescription: Uso\n---\n\n# Título\n';
    const draft = `${content}\nMudança pendente no corpo.\n`;
    const state = EditorState.create({ doc: draft, selection: { anchor: draft.indexOf('Mudança') } });
    const file = { loaded: true, content, draft, editorState: state };
    const edits = editSkillMetadata(draft, readSkillMetadata(draft), { name: 'novo', description: 'Uso' });
    applyDefinitionDraftEdits(file, edits);
    assert.equal(file.draft, applySourceEdits(draft, edits));
    assert.equal(file.content, content);
    assert.equal(file.editorState.doc.toString(), file.draft);
    assert.equal(file.editorState.selection.main.head, file.draft.indexOf('Mudança'));
    assert.equal(changed(file), true);
    assert.equal(skillMetadataHeader(file.draft), '---\nname: "novo"\ndescription: Uso\n---');
    assert.equal(changed({ loaded: true, kind: 'binary', draft: '' }), false);
});

test('resolves internal paths, anchors and external destinations for Markdown links', () => {
    assert.deepEqual(normalizeLink('docs/início.md', '<../referências/a%20b.md#t%C3%ADtulo>'), {
        path: 'referências/a b.md', anchor: 'título',
    });
    assert.deepEqual(normalizeLink('docs/início.md', '#resumo'), { path: 'docs/início.md', anchor: 'resumo' });
    assert.deepEqual(normalizeLink('SKILL.md', 'https://example.com/docs'), { external: 'https://example.com/docs' });
    assert.equal(normalizeLink('docs/início.md', '../../fora.md'), null);
    assert.equal(normalizeLink('docs/início.md', '%2Ffora.md'), null);
    assert.equal(normalizeLink('SKILL.md', 'file:///C:/local.md'), null);
});

test('retrieves inline and reference destinations from their Markdown source spans', () => {
    const source = '[Referência][arquivo]\n\n[Arquivo]: ./guia.md\n\n[Inline](<recursos/a b.md#passos>)\n';
    const state = EditorState.create({
        doc: source,
        extensions: [markdown({ base: markdownLanguage, extensions: [GFM] })],
    });
    assert.equal(linkAt({ state }, source.indexOf('Referência') + 1).url, './guia.md');
    assert.equal(linkAt({ state }, source.indexOf('Inline') + 1).url, '<recursos/a b.md#passos>');
});
