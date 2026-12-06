"""Contrato do editor de fontes, incluindo revisões e projeção no workspace."""

import base64
import codecs
from pathlib import Path
import stat
import tomllib

import pytest

from onmyoji_daemon.shikigami_skills import ShikigamiSkillMaterializer
from onmyoji_daemon.skill_editor import MAX_TEXT_BYTES, SkillEditorError, dispatch, revision_bytes


@pytest.fixture
def instance(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / 'instance'
    catalog = root / 'configs/shikigami/skills.toml'
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(b'schema_version = 1\r\n\r\n[skills."public-id"] # ficha\r\n'
                        b'enabled = false # publicacao\r\nmode = "managed_copy"\r\nsource = "local-name"\r\n')
    source = root / 'shikigami-skills/local-name'
    source.mkdir(parents=True)
    (source / 'SKILL.md').write_bytes(b'---\r\nname: demo\r\n---\r\n\r\n# Exemplo\r\n')
    return root, source, catalog


def call(instance: tuple[Path, Path, Path], action: str, **payload):
    return dispatch(instance[0], action, {'skill': 'public-id', **payload})


def test_create_skill_appends_disabled_record_and_writes_escaped_metadata(instance, tmp_path):
    root, source, catalog = instance
    previous = catalog.read_bytes()
    new = dispatch(root, 'create-skill', {
        'id': 'nova-skill', 'name': ' Rotina: "Ágil" ', 'description': 'Linha 1\r\n---\nLinha 2', 'enabled': True,
    })
    contents = catalog.read_bytes()
    assert contents.startswith(previous) and b'\n' not in contents.replace(b'\r\n', b'')
    assert new == {'id': 'nova-skill', 'source': 'nova-skill', 'enabled': False, 'revision': revision_bytes(contents)}
    record = tomllib.loads(contents.decode('utf-8'))['skills']['nova-skill']
    assert record == {'enabled': False, 'mode': 'managed_copy', 'source': 'nova-skill'}
    definition = source.parent / 'nova-skill' / 'SKILL.md'
    assert definition.read_bytes() == ('---\nname: "Rotina: \\"Ágil\\""\n'
                                      'description: "Linha 1\\n---\\nLinha 2"\n---\n\n').encode('utf-8')
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    ShikigamiSkillMaterializer(root).synchronize(workspace)
    assert not (workspace / '.agents/skills/nova-skill').exists()


@pytest.mark.parametrize(('overrides', 'field'), [
    ({'id': ''}, 'id'), ({'id': 'a' * 65}, 'id'), ({'id': 'Nova-skill'}, 'id'), ({'id': 'nova_skill'}, 'id'),
    ({'id': '../nova'}, 'id'), ({'id': 'nova--skill'}, 'id'), ({'id': 'nul'}, 'id'),
    ({'name': None}, 'name'), ({'name': '  '}, 'name'), ({'name': 'Nome\nTítulo'}, 'name'),
    ({'description': 'inválido\x00'}, 'description'),
])
def test_create_skill_rejects_invalid_id_and_metadata_without_creating_files(tmp_path, overrides, field):
    with pytest.raises(SkillEditorError) as caught:
        dispatch(tmp_path, 'create-skill', {'id': 'nova-skill', 'name': 'Nome', **overrides})
    assert caught.value.code == 'invalid_input'
    assert caught.value.details == {'field': field}
    assert list(tmp_path.iterdir()) == []


def test_create_first_skill_initializes_catalog_and_rejects_existing_ids(tmp_path):
    initial = {'id': 'primeira-skill', 'name': 'Primeira'}
    dispatch(tmp_path, 'create-skill', initial)
    definition = tmp_path / 'shikigami-skills/primeira-skill/SKILL.md'
    assert definition.read_text(encoding='utf-8') == '---\nname: "Primeira"\n---\n\n'
    with pytest.raises(SkillEditorError, match='catálogo') as caught:
        dispatch(tmp_path, 'create-skill', {**initial, 'name': 'Outro nome'})
    assert caught.value.code == 'already_exists'
    assert 'Primeira' in definition.read_text(encoding='utf-8')


def test_terminal_keeps_skill_created_after_the_menu_loaded_the_catalog(instance):
    from onmyoji_daemon.setup_initial import Skill, change_skill_publication

    root, source, catalog = instance
    menu = [Skill('public-id', 'Skill existente', source, '')]
    dispatch(root, 'create-skill', {'id': 'nova-skill', 'name': 'Nova skill'})

    assert change_skill_publication(root, 'public-id', True, menu)[0]

    records = tomllib.loads(catalog.read_text(encoding='utf-8'))['skills']
    assert set(records) == {'public-id', 'nova-skill'}
    assert records['public-id']['enabled'] is True
    assert records['nova-skill'] == {'source': 'nova-skill', 'mode': 'managed_copy', 'enabled': False}
    assert (source.parent / 'nova-skill' / 'SKILL.md').is_file()


def test_create_skill_does_not_claim_a_reserved_source_or_existing_folder(instance):
    root, source, catalog = instance
    source.rename(source.with_name('OUTRA-SKILL'))
    previous = catalog.read_bytes()
    for skill_id in ('local-name', 'outra-skill'):
        with pytest.raises(SkillEditorError) as caught:
            dispatch(root, 'create-skill', {'id': skill_id, 'name': 'Nome'})
        assert caught.value.code == 'already_exists'
    assert catalog.read_bytes() == previous
    assert (source.parent / 'OUTRA-SKILL/SKILL.md').exists()


def test_create_skill_can_retry_after_catalog_write_fails(instance, monkeypatch):
    from onmyoji_daemon import skill_editor

    root, source, catalog = instance
    previous = catalog.read_bytes()
    write = skill_editor.write_atomic

    def fail_catalog(root, path, data, *, previous):
        if path == catalog:
            raise PermissionError('catálogo indisponível')
        write(root, path, data, previous=previous)

    values = {'id': 'nova-skill', 'name': 'Nome'}
    with monkeypatch.context() as patch:
        patch.setattr(skill_editor, 'write_atomic', fail_catalog)
        with pytest.raises(PermissionError):
            dispatch(root, 'create-skill', values)
    assert catalog.read_bytes() == previous
    assert not (source.parent / 'nova-skill').exists()
    assert dispatch(root, 'create-skill', values)['enabled'] is False


def test_catalog_metadata_reads_only_canonical_headers_in_order(instance):
    root, source, catalog = instance
    definition = source / 'SKILL.md'
    definition.write_bytes(codecs.BOM_UTF16_LE + '---\r\nname: Publicado\r\ndescription: Definição\r\n...\r\n# Corpo\r\n'.encode('utf-16-le'))
    (source / 'SKILL-2026-12-05.proposed.md').write_bytes(b'---\nname: Proposta\n---\n')
    with catalog.open('ab') as stream:
        for identifier in ('legacy', 'unavailable', 'incomplete', 'binary'):
            stream.write(f'\r\n[skills.{identifier}]\r\nenabled = false\r\nmode = "managed_copy"\r\n'.encode('ascii'))
    for identifier, contents in {'legacy': b'# Sem YAML\r\n', 'incomplete': b'---\r\nname: Sem fim', 'binary': b'\x00\x02'}.items():
        directory = root / 'shikigami-skills' / identifier
        directory.mkdir()
        (directory / 'SKILL.md').write_bytes(contents)

    assert dispatch(root, 'metadata', {}) == {'skills': [
        {'id': 'public-id', 'header': '---\nname: Publicado\ndescription: Definição\n...', 'editable': True},
        {'id': 'legacy', 'header': '', 'editable': True},
        {'id': 'unavailable', 'header': None, 'editable': False},
        {'id': 'incomplete', 'header': '---\nname: Sem fim', 'editable': False},
        {'id': 'binary', 'header': None, 'editable': False},
    ]}
    assert not (root / 'tmp').exists()


def test_catalog_metadata_preserves_valid_header_of_document_too_large_to_edit(instance):
    root, source, _ = instance
    (source / 'SKILL.md').write_bytes(b'---\nname: Publicado\n---\n' + b'.' * MAX_TEXT_BYTES)
    assert dispatch(root, 'metadata', {}) == {'skills': [
        {'id': 'public-id', 'header': '---\nname: Publicado\n---', 'editable': False},
    ]}


def test_catalog_metadata_truncated_candidate_is_never_treated_as_closed(instance, monkeypatch):
    from onmyoji_daemon import skill_editor

    root, source, _ = instance
    sample = '---\nname: João\n---'.encode('utf-8')
    monkeypatch.setattr(skill_editor, '_METADATA_HEADER_BYTES', len(sample))
    (source / 'SKILL.md').write_bytes(sample + b' continua\n')
    assert dispatch(root, 'metadata', {}) == {'skills': [
        {'id': 'public-id', 'header': '---\nname: João\n', 'editable': False},
    ]}


def test_catalog_metadata_without_existing_catalog_does_not_create_one(tmp_path):
    assert dispatch(tmp_path, 'metadata', {}) == {'skills': []}
    assert list(tmp_path.iterdir()) == []


def test_publication_uses_catalog_id_preserving_the_existing_format(instance, tmp_path):
    root, source, catalog = instance
    proposal = source / 'SKILL-2026-12-05.Proposed.MD'
    proposal.write_bytes(b'# Review\n')
    original = catalog.read_bytes()
    first = call(instance, 'publication', enabled=True, revision=revision_bytes(original))
    assert first['enabled'] is True
    assert catalog.read_bytes() == original.replace(b'false', b'true')
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    assert ShikigamiSkillMaterializer(root).synchronize(workspace) is True
    published = workspace / '.agents/skills/public-id'
    assert (published / 'SKILL.md').read_bytes() == (source / 'SKILL.md').read_bytes()
    assert not (published / proposal.name).exists()
    with pytest.raises(SkillEditorError, match='catálogo mudou') as caught:
        call(instance, 'publication', enabled=False, revision=revision_bytes(original))
    assert caught.value.code == 'stale_revision'
    assert caught.value.details == first


def test_setup_script_is_a_marker_for_editing_but_not_for_publication(instance):
    _, source, catalog = instance
    (source / 'SKILL.md').unlink()
    script = source / 'setupSkill.py'
    script.write_bytes(b'raise SystemExit("Do not execute")\n')
    assert call(instance, 'tree')['items'][0]['path'] == 'setupSkill.py'
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'publication', enabled=True, revision=revision_bytes(catalog.read_bytes()))
    assert caught.value.code == 'missing_definition'
    catalog.write_bytes(catalog.read_bytes().replace(b'false', b'true'))
    script.unlink()
    assert call(instance, 'publication', enabled=False, revision=revision_bytes(catalog.read_bytes()))['enabled'] is False


def test_markdown_confirmation_binds_path_revision_result_and_session(instance):
    _, source, _ = instance
    key = 'a' * 64
    current = call(instance, 'file', path='SKILL.md')
    assert current['content'] == '---\nname: demo\n---\n\n# Exemplo\n'
    assert current['newline'] == 'CRLF'
    assert current['movable'] is False and current['editable'] is True
    payload = {'path': 'SKILL.md', 'revision': current['revision'], 'content': '# Edição\n', '_confirmationKey': key}
    prepared = call(instance, 'prepare-save', **payload)
    for changes in ({'content': '# Outra edição\n'}, {'_confirmationKey': 'b' * 64}):
        with pytest.raises(SkillEditorError) as caught:
            call(instance, 'save', **(payload | changes), resultHash=prepared['resultHash'])
        assert caught.value.code == 'confirmation_required'
    assert b'name: demo' in (source / 'SKILL.md').read_bytes()
    content = '---\nname: demo\n---\n\n# Edição\n'
    payload['content'] = content
    prepared = call(instance, 'prepare-save', **payload)
    assert prepared['chunks'] == [{
        'id': 'chunk-0', 'tag': 'replace', 'original_start': 5, 'original_end': 6,
        'proposed_start': 5, 'proposed_end': 6, 'decision': 'pending',
    }]
    saved = call(instance, 'save', **payload, resultHash=prepared['resultHash'])
    assert saved['content'] == content
    assert (source / 'SKILL.md').read_bytes() == content.replace('\n', '\r\n').encode('utf-8')
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'save', **payload, resultHash=prepared['resultHash'])
    assert caught.value.code == 'stale_revision'


def test_markdown_partial_save_requires_ticket_for_the_selected_content(instance):
    _, source, _ = instance
    definition = source / 'SKILL.md'
    original = 'Primeiro anterior\r\nPonte\r\nÚltimo anterior\r\n'.encode('utf-8')
    definition.write_bytes(original)
    current = call(instance, 'file', path=definition.name)
    payload = {'path': definition.name, 'revision': current['revision'], '_confirmationKey': 'a' * 64}
    complete = 'Primeiro novo\nPonte\nÚltimo novo\n'
    selected = 'Primeiro novo\nPonte\nÚltimo anterior\n'

    preview = call(instance, 'prepare-save', **payload, content=complete)
    assert len(preview['chunks']) == 2
    with pytest.raises(SkillEditorError) as rejected:
        call(instance, 'save', **payload, content=selected, resultHash=preview['resultHash'])
    assert rejected.value.code == 'confirmation_required'
    assert definition.read_bytes() == original

    narrowed = call(instance, 'prepare-save', **payload, content=selected)
    assert len(narrowed['chunks']) == 1
    saved = call(instance, 'save', **payload, content=selected, resultHash=narrowed['resultHash'])
    assert saved['content'] == selected
    assert definition.read_bytes() == selected.replace('\n', '\r\n').encode('utf-8')


def test_markdown_preview_uses_normalized_lines_for_encoded_document(instance):
    _, source, _ = instance
    definition = source / 'SKILL.md'
    original = codecs.BOM_UTF16_LE + 'Título\r\nPonte\u2028Antigo\r\n'.encode('utf-16-le')
    definition.write_bytes(original)
    current = call(instance, 'file', path=definition.name)
    payload = {'path': definition.name, 'revision': current['revision'], 'content': current['content'], '_confirmationKey': 'a' * 64}
    unchanged = call(instance, 'prepare-save', **payload)
    assert not unchanged['changed'] and unchanged['chunks'] == []

    payload['content'] = 'Título\nPonte\u2028Novo\n'
    prepared = call(instance, 'prepare-save', **payload)
    assert prepared['chunks'] == [{
        'id': 'chunk-0', 'tag': 'replace', 'original_start': 3, 'original_end': 4,
        'proposed_start': 3, 'proposed_end': 4, 'decision': 'pending',
    }]
    assert definition.read_bytes() == original
    updated = call(instance, 'save', **payload, resultHash=prepared['resultHash'])
    assert updated['content'] == payload['content']
    assert definition.read_bytes() == codecs.BOM_UTF16_LE + 'Título\r\nPonte\u2028Novo\r\n'.encode('utf-16-le')


def test_markdown_preview_keeps_repeated_context_between_changes(instance):
    _, source, _ = instance
    definition = source / 'SKILL.md'
    context = 'Linha repetida\n' * 256
    original = 'Início\nPrimeiro valor\n' + context + 'Último valor\nFim\n'
    definition.write_text(original, encoding='utf-8')
    current = call(instance, 'file', path=definition.name)
    draft = 'Início\nPrimeiro ajuste\n' + context + 'Último ajuste\nFim\n'

    prepared = call(instance, 'prepare-save', path=definition.name, revision=current['revision'], content=draft,
                    _confirmationKey='a' * 64)

    assert [(chunk['tag'], chunk['original_start'], chunk['original_end']) for chunk in prepared['chunks']] == [
        ('replace', 2, 3), ('replace', 259, 260),
    ]


@pytest.mark.parametrize('line_count', [2_100, 10_001], ids=['pair-budget', 'line-limit'])
def test_markdown_preview_fallback_keeps_confirmation_valid_at_the_file_limit(instance, line_count):
    _, source, _ = instance
    definition = source / 'SKILL.md'
    prefix = 'Linha\n' * (line_count - 1)
    original = prefix + 'a' * (MAX_TEXT_BYTES - len(prefix))
    definition.write_bytes(original.encode())
    desired = original[:-1] + 'b'
    payload = {'path': definition.name, 'revision': revision_bytes(original.encode()), 'content': desired, '_confirmationKey': 'a' * 64}

    prepared = call(instance, 'prepare-save', **payload)
    assert prepared['changed'] and prepared['chunks'] is None
    assert definition.read_bytes() == original.encode()
    saved = call(instance, 'save', **payload, resultHash=prepared['resultHash'])
    assert saved['content'] == desired
    assert definition.read_bytes() == desired.encode()


@pytest.mark.parametrize(('bom', 'codec', 'expected_bom'), (
    (codecs.BOM_UTF8, 'utf-8', codecs.BOM_UTF8),
    (codecs.BOM_UTF16_LE, 'utf-16-le', codecs.BOM_UTF16_LE),
    (codecs.BOM_UTF16_BE, 'utf-16-be', codecs.BOM_UTF16_BE),
    (codecs.BOM_UTF32_LE, 'utf-32-le', codecs.BOM_UTF32_LE),
    (codecs.BOM_UTF32_BE, 'utf-32-be', codecs.BOM_UTF32_BE),
))
def test_text_saves_preserve_the_original_encoding_and_line_endings(instance, bom, codec, expected_bom):
    _, source, _ = instance
    path = source / 'boas práticas.txt'
    path.write_bytes(bom + 'começo\nmeio\r\nfim\n'.encode(codec))
    previous = call(instance, 'file', path=path.name)
    assert previous['encoding'] == codec.upper()
    assert previous['bom'] is True and previous['newline'] == 'mixed'
    call(instance, 'save', path=path.name, revision=previous['revision'], content='começo\nmeio\nfim\nmais\n')
    assert path.read_bytes() == expected_bom + 'começo\nmeio\r\nfim\nmais\n'.encode(codec)


def test_tree_uses_exact_dated_proposals_and_does_not_follow_links(instance):
    _, source, _ = instance
    nested = source / 'Referências'
    nested.mkdir()
    original = nested / 'guia.md'
    original.write_bytes(b'# Guia\n')
    for name in ('guia-2026-12-05.proposed.md', 'guia-2026-12-01.proposed.md', 'guia-2026-11-31.proposed.md',
                 'outro-2026-12-05.proposed.md'):
        (nested / name).write_bytes(b'# Proposta\n')
    try:
        (nested / 'link').symlink_to(source.parent, target_is_directory=True)
    except OSError:
        pass  # O host Windows pode exigir uma permissão especial para criar links em fixtures.
    path = 'Referências/guia.md'
    opened = call(instance, 'file', path=path)
    assert [item['path'].rsplit('/', 1)[-1] for item in opened['proposals']] == [
        'guia-2026-12-05.proposed.md', 'guia-2026-12-01.proposed.md',
    ]
    assert call(instance, 'file', path=opened['proposals'][0]['path'])['original'] == path
    assert call(instance, 'file', path='Referências/outro-2026-12-05.proposed.md')['original'] is None
    assert all(entry['name'] != 'link' for entry in call(instance, 'tree', path='Referências')['items'])
    (nested / 'guia.markdown').write_bytes(b'# Duplicado\n')
    assert call(instance, 'file', path=path)['proposals'] == []
    assert call(instance, 'search', query='GUia')['items']


def test_tree_pages_are_sorted_and_keep_previous_entries_accessible(instance, monkeypatch):
    from onmyoji_daemon import skill_editor

    _, source, _ = instance
    (source / 'Z').mkdir()
    (source / 'a.txt').write_bytes(b'a\n')
    monkeypatch.setattr(skill_editor, 'MAX_TREE_RESULTS', 2)
    first = call(instance, 'tree')
    assert [entry['path'] for entry in first['items']] == ['Z', 'a.txt']
    assert first['nextOffset'] == 2 and first['truncated'] is True
    second = call(instance, 'tree', offset='2')
    assert [entry['path'] for entry in second['items']] == ['SKILL.md']
    assert second['nextOffset'] is None and second['truncated'] is False


@pytest.mark.parametrize('path', ('../other/SKILL.md', '/SKILL.md', 'x\\a.txt', 'C:foo', 'x/.git/config', '.env', 'nul.txt'))
def test_inputs_cannot_address_other_roots_or_reserved_names(instance, path):
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'file', path=path)
    assert caught.value.code == 'unsafe_path'


def test_file_management_has_revisions_and_never_overwrites_existing_entries(instance):
    _, source, _ = instance
    folder = call(instance, 'create', path='assets', kind='directory')
    content = b'\x89PNG\r\n\x1a\nrestante-para-teste'
    image = call(instance, 'import', path='assets/ícone.png', content=base64.b64encode(content).decode('ascii'))
    assert call(instance, 'asset', path=image['path'])['mime'] == 'image/png'
    assert (source / image['path']).read_bytes() == content
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'create', path=image['path'], kind='file')
    assert caught.value.code == 'already_exists'
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'delete', path=folder['path'], revision=folder['revision'])
    assert caught.value.code == 'stale_revision'
    current = next(entry for entry in call(instance, 'tree')['items'] if entry['name'] == 'assets')
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'delete', path=current['path'], revision=current['revision'])
    assert caught.value.code == 'not_empty'
    moved = call(instance, 'move', path=image['path'], to='imagem.png', revision=image['revision'])
    assert (source / moved['path']).read_bytes() == content
    moved = call(instance, 'move', path=moved['path'], to='Imagem.png', revision=moved['revision'])
    assert moved['path'] == 'Imagem.png'
    assert 'Imagem.png' in {entry.name for entry in source.iterdir()}
    call(instance, 'delete', path=moved['path'], revision=moved['revision'])
    assert not (source / moved['path']).exists()


def test_replacing_text_preserves_permissions_and_rejects_a_stale_save(instance):
    _, source, _ = instance
    path = source / 'script.sh'
    path.write_bytes(b'#!/bin/sh\n')
    path.chmod(0o750)
    expected_mode = stat.S_IMODE(path.stat().st_mode)
    original = call(instance, 'file', path=path.name)
    call(instance, 'save', path=path.name, revision=original['revision'], content='#!/bin/sh\nexit 0\n')
    assert stat.S_IMODE(path.stat().st_mode) == expected_mode
    with pytest.raises(SkillEditorError) as caught:
        call(instance, 'save', path=path.name, revision=original['revision'], content='#!/bin/sh\nexit 1\n')
    assert caught.value.code == 'stale_revision'
    assert path.read_bytes() == b'#!/bin/sh\nexit 0\n'
