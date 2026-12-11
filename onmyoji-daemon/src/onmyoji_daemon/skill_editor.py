"""Acesso administrativo às fontes de skills registradas do Shikigami."""

from __future__ import annotations

import argparse
import base64
import binascii
import codecs
from collections import deque
from contextlib import ExitStack, contextmanager, suppress
import ctypes
from datetime import date
from difflib import SequenceMatcher
import errno
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import tomllib
from typing import Iterator

from .config_publication import operational_file_mode
from .file_review import build_chunks, compact_chunks


MAX_TEXT_BYTES = 1024 * 1024
MAX_ASSET_BYTES = 5 * 1024 * 1024
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_TREE_RESULTS = 300
MAX_TREE_SCAN = 10000
_PREVIEW_MAX_LINES = 10_000
_PREVIEW_MAX_LINE_PAIRS = 4_000_000
_METADATA_HEADER_BYTES = 32 * 1024
_METADATA_BATCH_BYTES = 1024 * 1024
_METADATA_BATCH_FILES = 512
CATALOG_PATH = 'configs/shikigami/skills.toml'
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*\Z')
_NEW_SKILL_ID = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
_REVISION = re.compile(r'[a-f0-9]{64}\Z')
_PROPOSAL = re.compile(r'(.+)-(\d{4}-\d{2}-\d{2})\.proposed\.md\Z', re.IGNORECASE)
_MARKDOWN = {'.md', '.markdown', '.mdown', '.mkd'}
_IMAGES = {'.png', '.gif', '.jpg', '.jpeg', '.webp', '.avif', '.bmp'}
_HIDDEN = {'.git', '.hg', '.svn', '.ssh', '.venv', '__pycache__', 'node_modules'}
_MARKERS = {'skill.md', 'setupskill.py'}
_TEXT_FORMATS = ((codecs.BOM_UTF32_LE, 'utf-32-le'), (codecs.BOM_UTF32_BE, 'utf-32-be'),
                 (codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF16_BE, 'utf-16-be'))
_WINDOWS_RESERVED = re.compile(r'(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?\Z', re.IGNORECASE)
_TABLE = re.compile(rb'^\s*\[\s*skills\s*\.\s*.+\]\s*(?:#.*)?$')
_ENABLED = re.compile(rb'^[ \t]*enabled[ \t]*=[ \t]*(true|false)[ \t]*(?:#.*)?(?:\r?\n)?$')
_HEADER_OPEN = re.compile(r'\A---[ \t]*\n')
_HEADER_CLOSE = re.compile(r'^(?:---|\.\.\.)[ \t]*(?=\n|\Z)', re.MULTILINE)


class SkillEditorError(RuntimeError):
    """Falha de domínio com código estável e dados seguros para o painel."""

    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _unsafe() -> SkillEditorError:
    return SkillEditorError('unsafe_path', 'O caminho não pertence aos arquivos disponíveis da skill.')


def _missing() -> SkillEditorError:
    return SkillEditorError('not_found', 'O arquivo, pasta ou registro da skill está indisponível.')


def _stale() -> SkillEditorError:
    return SkillEditorError('stale_revision', 'O arquivo mudou. Compare com a versão atual antes de tentar novamente.')


def _stat(path: Path) -> os.stat_result | None:
    try:
        value = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(value.st_mode) or getattr(value, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise _unsafe()
    if stat.S_ISREG(value.st_mode) and value.st_nlink != 1:
        raise _unsafe()
    if not (stat.S_ISDIR(value.st_mode) or stat.S_ISREG(value.st_mode)):
        raise _unsafe()
    return value


def _component(value: str) -> bool:
    normalized = value.casefold()
    return (value not in {'', '.', '..'} and len(value) <= 255
            and value.rstrip(' .') == value and not _WINDOWS_RESERVED.fullmatch(value)
            and normalized not in _HIDDEN and not (normalized == '.env' or normalized.startswith('.env.'))
            and not any(ord(character) < 32 or ord(character) == 127 or 0xd800 <= ord(character) <= 0xdfff
                        or character in '\\:<>"|?*' for character in value)
            and len(os.fsencode(value)) <= 255)


def resolve_entry(skill_root: Path, path: object, *, must_exist: bool = True, allow_root: bool = False) -> Path:
    """Resolve um caminho relativo, validando também os ancestrais e o tipo de cada entrada."""
    if path == '' and allow_root:
        return skill_root
    if not isinstance(path, str) or not 0 < len(path) <= 2048:
        raise _unsafe()
    parts = path.split('/')
    if len(parts) > 32 or not all(_component(part) for part in parts):
        raise _unsafe()
    current = skill_root
    for index, part in enumerate(parts):
        current /= part
        current_stat = _stat(current)
        if index == len(parts) - 1 and current_stat is None and not must_exist:
            return current
        if current_stat is None or (index < len(parts) - 1 and not stat.S_ISDIR(current_stat.st_mode)):
            raise _missing()
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(skill_root) or resolved != current:
        raise _unsafe()
    return resolved


def relative_path(skill_root: Path, path: Path) -> str:
    relative = path.relative_to(skill_root)
    return relative.as_posix() if relative.parts else ''


def _temporary(root: Path) -> Path:
    directory = root / 'tmp'
    value = _stat(directory)
    if value is None:
        directory.mkdir(mode=0o700, exist_ok=True)
        value = _stat(directory)
    if value is None or not stat.S_ISDIR(value.st_mode) or directory.resolve(strict=True) != directory:
        raise _unsafe()
    return directory


@contextmanager
def skill_editor_lock(root: Path) -> Iterator[None]:
    """Serializa o catálogo, a edição e a projeção com uma trava portátil em tmp/."""
    from .setup_initial import InitialSetupError, initial_installation_lock

    root = root.resolve(strict=True)
    directory = _temporary(root)
    name = 'shikigami-skills.lock'
    path = directory / name
    value = _stat(path)
    if value is not None and not stat.S_ISREG(value.st_mode):
        raise _unsafe()
    if value is None and (mode := operational_file_mode(root)) is not None:
        try:
            with path.open('xb') as handle:
                os.fchmod(handle.fileno(), mode)
        except FileExistsError:
            pass
    deadline = time.monotonic() + 1
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(initial_installation_lock(root, filename=name))
                break
            except InitialSetupError as error:
                if time.monotonic() >= deadline:
                    raise SkillEditorError('operation_pending', 'Outra operação de Skills está em andamento. Tente novamente.') from error
                time.sleep(0.03)
        yield


def revision_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def _revision_match(actual: str, expected: object) -> bool:
    return isinstance(expected, str) and bool(_REVISION.fullmatch(expected)) and hmac.compare_digest(actual, expected)


def _read_file_snapshot(path: Path, limit: int, *, prefix: bool = False) -> tuple[bytes, int]:
    value = _stat(path)
    if value is None or not stat.S_ISREG(value.st_mode):
        raise _missing()
    if not prefix and value.st_size > limit:
        raise SkillEditorError('too_large', 'O arquivo supera o limite para esta operação.')
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)), 'rb') as handle:
        before = os.fstat(handle.fileno())
        if _io_identity(value) != _io_identity(before):
            raise _stale()
        data = handle.read(limit if prefix else limit + 1)
        after = os.fstat(handle.fileno())
    if len(data) > limit:
        raise SkillEditorError('too_large', 'O arquivo supera o limite para esta operação.')
    final = _stat(path)
    if final is None or _identity(value) != _identity(final) or _identity(before) != _identity(after):
        raise _stale()
    return data, value.st_size


def read_file_bytes(path: Path, limit: int = MAX_TEXT_BYTES) -> bytes:
    data, _ = _read_file_snapshot(path, limit)
    return data


def _text_format(data: bytes) -> tuple[bytes, str]:
    return next(((bom, encoding) for bom, encoding in _TEXT_FORMATS if data.startswith(bom)), (b'', 'utf-8'))


def _decode(data: bytes, *, final: bool = True) -> str:
    bom, encoding = _text_format(data)
    try:
        text = codecs.getincrementaldecoder(encoding)().decode(data[len(bom):], final=final)
    except UnicodeDecodeError as error:
        raise SkillEditorError('unsupported_file', 'Use UTF-8 ou UTF-16/UTF-32 com BOM para editar o arquivo.') from error
    if any(ord(character) < 32 and character not in '\r\n\t' for character in text) or '\x7f' in text:
        raise SkillEditorError('unsupported_file', 'O arquivo contém caracteres que não podem ser editados como texto.')
    return text


def read_text_file(path: Path) -> tuple[bytes, str]:
    data = read_file_bytes(path)
    return data, _decode(data)


def _line_endings(text: str) -> list[str]:
    return re.findall(r'\r\n|\n|\r', text)


def _normalized(text: str) -> str:
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _frontmatter(text: str) -> str:
    opening = re.match(r'---[ \t]*(?:\r\n|\r|\n)', text)
    if not opening:
        return ''
    closing = re.search(r'(?:\A|(?<=[\r\n]))(?:---|\.\.\.)[ \t]*(?=[\r\n]|\Z)', text[opening.end():])
    return text[:opening.end() + closing.end()] if closing else ''


def encode_edited_text(text: object, original: bytes | None = None, *, preserve_frontmatter: bool = False) -> bytes:
    """Preserva a codificação e as quebras de linha de um documento editado."""
    if not isinstance(text, str):
        raise SkillEditorError('invalid_input', 'O conteúdo precisa ser texto.')
    previous = _decode(original) if original is not None else ''
    normalized = _normalized(text.removeprefix('\ufeff'))
    endings = _line_endings(previous)
    if original is not None and normalized == _normalized(previous):
        return original
    if endings and all(ending == endings[0] for ending in endings):
        normalized = normalized.replace('\n', endings[0])
    elif endings:
        old_lines = _normalized(previous).split('\n')
        new_lines = normalized.split('\n')
        counts = {ending: endings.count(ending) for ending in dict.fromkeys(endings)}
        default = max(counts, key=counts.__getitem__)
        inherited = [default] * (len(new_lines) - 1)
        for origin, result, count in SequenceMatcher(None, old_lines, new_lines).get_matching_blocks():
            count = min(count, len(endings) - origin, len(inherited) - result)
            if count > 0:
                inherited[result:result + count] = endings[origin:origin + count]
        normalized = ''.join(line + ending for line, ending in zip(new_lines, inherited)) + new_lines[-1]
    if preserve_frontmatter:
        previous_header, new_header = _frontmatter(previous), _frontmatter(normalized)
        if previous_header and _normalized(previous_header) == _normalized(new_header):
            normalized = previous_header + normalized[len(new_header):]
    bom, encoding = _text_format(original or b'')
    try:
        data = bom + normalized.encode(encoding)
    except UnicodeEncodeError as error:
        raise SkillEditorError('invalid_input', 'O conteúdo contém caracteres inválidos para a codificação do arquivo.') from error
    if len(data) > MAX_TEXT_BYTES:
        raise SkillEditorError('too_large', 'O conteúdo supera o limite de edição.')
    _decode(data)
    return data


def _identity(value: os.stat_result) -> tuple[int, ...]:
    return value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _io_identity(value: os.stat_result) -> tuple[int, ...]:
    # O CRT e a consulta pelo caminho retornam timestamps de criação diferentes no Windows.
    identity = _identity(value)
    return identity[:-1] if os.name == 'nt' else identity


def _catalog(root: Path) -> tuple[Path, bytes, dict]:
    path = resolve_entry(root, CATALOG_PATH)
    data = read_file_bytes(path)
    try:
        catalog = tomllib.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SkillEditorError('invalid_catalog', 'O catálogo local de skills está inválido.') from error
    records = catalog.get('skills', {})
    if type(catalog.get('schema_version')) is not int or catalog['schema_version'] != 1 or not isinstance(records, dict):
        raise SkillEditorError('invalid_catalog', 'O catálogo local de skills está inválido.')
    return path, data, catalog


def _record(catalog: dict, skill_id: object) -> dict:
    if not isinstance(skill_id, str) or len(skill_id) > 255 or not _ID.fullmatch(skill_id):
        raise SkillEditorError('invalid_input', 'O identificador da skill está inválido.')
    record = catalog.get('skills', {}).get(skill_id)
    if record is None:
        raise _missing()
    if (not isinstance(record, dict) or type(record.get('enabled')) is not bool or record.get('mode') != 'managed_copy'
            or not isinstance(record.get('source', skill_id), str) or not _ID.fullmatch(record.get('source', skill_id))):
        raise SkillEditorError('invalid_catalog', 'A skill usa um registro de publicação incompatível.')
    return record


def _catalog_skill(root: Path, catalog: dict, skill_id: object) -> Path:
    record = _record(catalog, skill_id)
    source = resolve_entry(root, 'shikigami-skills/' + record.get('source', skill_id))
    if not source.is_dir():
        raise _missing()
    return source


def resolve_skill(root: Path, skill_id: object) -> Path:
    """Retorna a raiz canônica indicada no catálogo de publicação da instância."""
    root = root.resolve(strict=True)
    _, _, catalog = _catalog(root)
    return _catalog_skill(root, catalog, skill_id)


def _metadata_header(path: Path) -> tuple[str, bool]:
    data, size = _read_file_snapshot(path, _METADATA_HEADER_BYTES, prefix=True)
    final = len(data) == size
    text = _normalized(_decode(data, final=final))
    opening = _HEADER_OPEN.match(text)
    if opening is None:
        return '', size <= MAX_TEXT_BYTES and (final or re.fullmatch(r'---[ \t]*', text) is None)
    closing = _HEADER_CLOSE.search(text, opening.end())
    if closing is None:
        return text, False
    if not final and closing.end() == len(text):
        return text[:closing.start()], False
    return text[:closing.end()], size <= MAX_TEXT_BYTES


def _metadata(root: Path) -> dict:
    """Lê apenas o início do SKILL.md canônico dos registros existentes no catálogo."""
    try:
        _, _, catalog = _catalog(root)
    except SkillEditorError as error:
        if error.code == 'not_found':
            return {'skills': []}
        raise
    items = []
    remaining = _METADATA_BATCH_BYTES
    for index, skill_id in enumerate(catalog.get('skills', {})):
        header = None
        editable = False
        if index < _METADATA_BATCH_FILES and remaining > 0:
            try:
                source = _catalog_skill(root, catalog, skill_id)
                header, editable = _metadata_header(resolve_entry(source, 'SKILL.md'))
            except (OSError, SkillEditorError):
                pass
            if header is not None:
                remaining -= len(header.encode('utf-8'))
                if remaining < 0:
                    header, editable = None, False
        items.append({'id': skill_id, 'header': header, 'editable': editable})
    return {'skills': items}


def _valid_marker(source: Path, marker: str) -> bool:
    try:
        return resolve_entry(source, marker).is_file()
    except SkillEditorError:
        return False


def _replace_windows(source: Path, destination: Path) -> None:
    from ctypes import wintypes

    replace = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
    replace.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID)
    replace.restype = wintypes.BOOL
    if not replace(str(destination), str(source), None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _preserve_posix(source: Path, original: Path, original_stat: os.stat_result) -> None:
    current = source.stat()
    if (current.st_uid, current.st_gid) != (original_stat.st_uid, original_stat.st_gid):
        os.chown(source, original_stat.st_uid, original_stat.st_gid)
    os.chmod(source, stat.S_IMODE(original_stat.st_mode))
    if hasattr(os, 'listxattr'):
        attributes = os.listxattr(original, follow_symlinks=False)
        acl = 'system.posix_acl_access'
        if acl not in attributes and acl in os.listxattr(source, follow_symlinks=False):
            os.removexattr(source, acl, follow_symlinks=False)
        for attribute in attributes:
            value = os.getxattr(original, attribute, follow_symlinks=False)
            os.setxattr(source, attribute, value, follow_symlinks=False)


def write_atomic(root: Path, path: Path, data: bytes, *, previous: bytes | None) -> None:
    """Publica bytes no mesmo volume, preserva permissões e recusa sobreposição concorrente."""
    root = root.resolve(strict=True)
    resolve_entry(root, relative_path(root, path), must_exist=False)
    descriptor, name = tempfile.mkstemp(prefix='skill-editor-', suffix='.tmp', dir=_temporary(root))
    staging = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        resolve_entry(root, relative_path(root, path), must_exist=False)
        if staging.stat().st_dev != path.parent.stat().st_dev:
            raise SkillEditorError('storage_failed', 'O destino e a pasta temporária da instância precisam estar no mesmo volume.')
        current = _stat(path)
        if previous is None:
            if current is not None:
                raise SkillEditorError('already_exists', 'Já existe uma entrada com esse nome.')
            if os.name == 'nt':
                staging.rename(path)
            else:
                if (mode := operational_file_mode(root)) is not None:
                    staging.chmod(mode)
                os.link(staging, path)
            return
        if current is None or current.st_size != len(previous) or read_file_bytes(path, len(previous)) != previous:
            raise _stale()
        if previous == data:
            return
        if os.name == 'nt':
            _replace_windows(staging, path)
        else:
            _preserve_posix(staging, path, current)
            if (fresh := _stat(path)) is None or _identity(fresh) != _identity(current):
                raise _stale()
            staging.replace(path)
    except FileExistsError as error:
        raise SkillEditorError('already_exists', 'Já existe uma entrada com esse nome.') from error
    finally:
        staging.unlink(missing_ok=True)


def _replace_enabled(data: bytes, catalog: dict, skill_id: str, enabled: bool) -> bytes:
    table = ''
    offset = 0
    for line in data.splitlines(keepends=True):
        stripped = line.rstrip(b'\r\n')
        if stripped.lstrip().startswith(b'['):
            table = ''
            if _TABLE.fullmatch(stripped):
                try:
                    table = next(iter(tomllib.loads(stripped.decode('utf-8')).get('skills', {})), '')
                except (UnicodeDecodeError, tomllib.TOMLDecodeError):
                    pass
        elif table == skill_id and (match := _ENABLED.fullmatch(line)):
            left, right = match.span(1)
            candidate = data[:offset + left] + (b'true' if enabled else b'false') + data[offset + right:]
            intended = {**catalog, 'skills': {**catalog['skills'], skill_id: {**catalog['skills'][skill_id], 'enabled': enabled}}}
            if tomllib.loads(candidate.decode('utf-8')) == intended:
                return candidate
        offset += len(line)
    raise SkillEditorError('invalid_catalog', 'A entrada de publicação não pode ser alterada mantendo o formato do catálogo.')


def _publication(root: Path, payload: dict) -> dict:
    skill_id, enabled = payload.get('skill'), payload.get('enabled')
    if type(enabled) is not bool:
        raise SkillEditorError('invalid_input', 'Informe o estado de publicação da skill.')
    with skill_editor_lock(root):
        path, data, catalog = _catalog(root)
        record = _record(catalog, skill_id)
        state = {'id': skill_id, 'enabled': record['enabled'], 'revision': revision_bytes(data)}
        if not _revision_match(state['revision'], payload.get('revision')):
            raise SkillEditorError('stale_revision', 'O catálogo mudou. Confira o estado atual antes de tentar novamente.', state)
        if record['enabled'] == enabled:
            return state
        if enabled and not _valid_marker(resolve_skill(root, skill_id), 'SKILL.md'):
            raise SkillEditorError('missing_definition', 'Crie o arquivo SKILL.md antes de habilitar a publicação.')
        updated = _replace_enabled(data, catalog, skill_id, enabled)
        write_atomic(root, path, updated, previous=data)
        return {'id': skill_id, 'enabled': enabled, 'revision': revision_bytes(updated)}


def _new_skill_metadata(value: object, field: str, *, limit: int, multiline: bool = False) -> str:
    label = 'no nome' if field == 'name' else 'na descrição'
    if not isinstance(value, str) or len(value) > limit or any(
        (ord(character) < 32 and not (multiline and character in '\r\n\t'))
        or 127 <= ord(character) <= 159 or 0xd800 <= ord(character) <= 0xdfff
        or (not multiline and character in '\u2028\u2029') for character in value
    ):
        raise SkillEditorError('invalid_input', f'Use até {limit} caracteres válidos {label}.', {'field': field})
    return _normalized(value).strip()


def _yaml_scalar(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace('\u2028', r'\u2028').replace('\u2029', r'\u2029')


def _append_skill_record(previous: bytes | None, catalog: dict, skill_id: str) -> bytes:
    data = b'schema_version = 1\n' if previous is None else previous
    newline = b'\r\n' if b'\r\n' in data else b'\n'
    lines = [f'[skills."{skill_id}"]', 'enabled = false', 'mode = "managed_copy"', f'source = "{skill_id}"', '']
    separator = newline if data.endswith(b'\n') else newline * 2
    candidate = data + separator + newline.join(line.encode('ascii') for line in lines)
    if len(candidate) > MAX_TEXT_BYTES:
        raise SkillEditorError('too_large', 'O catálogo atingiu o limite de tamanho.')
    record = {'enabled': False, 'mode': 'managed_copy', 'source': skill_id}
    expected = {**catalog, 'skills': {**catalog.get('skills', {}), skill_id: record}}
    try:
        if tomllib.loads(candidate.decode('utf-8')) == expected:
            return candidate
    except tomllib.TOMLDecodeError:
        pass
    raise SkillEditorError('invalid_catalog', 'Não foi possível acrescentar a skill mantendo o formato do catálogo.')


def _create_skill(root: Path, payload: dict) -> dict:
    skill_id = payload.get('id')
    if (not isinstance(skill_id, str) or not 1 <= len(skill_id) <= 64
            or not _NEW_SKILL_ID.fullmatch(skill_id) or not _component(skill_id)):
        raise SkillEditorError('invalid_input', 'Use um ID de até 64 caracteres com letras minúsculas, números e hífens entre os grupos.', {'field': 'id'})
    name = _new_skill_metadata(payload.get('name'), 'name', limit=128)
    if not name:
        raise SkillEditorError('invalid_input', 'Informe o nome da skill.', {'field': 'name'})
    description = _new_skill_metadata(payload.get('description', ''), 'description', limit=2048, multiline=True)
    header = ['---', f'name: {_yaml_scalar(name)}']
    if description:
        header.append(f'description: {_yaml_scalar(description)}')
    definition_bytes = '\n'.join([*header, '---', '', '']).encode('utf-8')

    with skill_editor_lock(root):
        try:
            catalog_path, previous, catalog = _catalog(root)
        except SkillEditorError as error:
            if error.code != 'not_found':
                raise
            previous, catalog = None, {'schema_version': 1}
            for directory in ('configs', 'configs/shikigami'):
                resolve_entry(root, directory, must_exist=False).mkdir(exist_ok=True)
            catalog_path = resolve_entry(root, CATALOG_PATH, must_exist=False)

        sources = resolve_entry(root, 'shikigami-skills', must_exist=False)
        sources.mkdir(exist_ok=True)
        for identifier in catalog.get('skills', {}):
            record = _record(catalog, identifier)
            if skill_id in (identifier.casefold(), record.get('source', identifier).casefold()):
                raise SkillEditorError('already_exists', 'Esse ID já está em uso no catálogo de skills.', {'field': 'id'})
        if any(entry.name.casefold() == skill_id for entry in sources.iterdir()):
            raise SkillEditorError('already_exists', 'Já existe uma pasta ou arquivo com esse ID na raiz das skills.', {'field': 'id'})

        updated = _append_skill_record(previous, catalog, skill_id)
        source = resolve_entry(sources, skill_id, must_exist=False)
        source.mkdir()
        reservation = source.stat()
        definition = source / 'SKILL.md'
        written = None
        try:
            write_atomic(root, definition, definition_bytes, previous=None)
            written = _stat(definition)
            write_atomic(root, catalog_path, updated, previous=previous)
        except (OSError, SkillEditorError):
            # Remova somente a reserva e a definição que esta tentativa ainda possui.
            with suppress(OSError, SkillEditorError):
                current = _stat(source)
                if current is not None and os.path.samestat(current, reservation):
                    saved = _stat(definition)
                    if written is not None and saved is not None and _identity(saved) == _identity(written):
                        definition.unlink()
                    source.rmdir()
            raise
        return {'id': skill_id, 'source': skill_id, 'enabled': False, 'revision': revision_bytes(updated)}


def is_proposal(path: Path) -> bool:
    return path.name.casefold().endswith('.proposed.md')


def _proposal_parts(path: Path) -> tuple[str, str] | None:
    match = _PROPOSAL.fullmatch(path.name)
    if not match:
        return None
    stem, timestamp = match.groups()
    try:
        date.fromisoformat(timestamp)
    except ValueError:
        return None
    return stem, timestamp


def proposal_candidates(skill_root: Path, path: Path) -> list[Path]:
    """Lista propostas datadas do mesmo arquivo e diretório, da mais recente à mais antiga."""
    if path.suffix.casefold() not in _MARKDOWN or is_proposal(path):
        return []
    candidates = []
    stem_to_match = path.stem.casefold() if os.name == 'nt' else path.stem
    for candidate in path.parent.iterdir():
        if (parts := _proposal_parts(candidate)) is None:
            continue
        stem, timestamp = parts
        if (stem.casefold() if os.name == 'nt' else stem) != stem_to_match:
            continue
        try:
            resolved = resolve_entry(skill_root, relative_path(skill_root, candidate))
        except SkillEditorError:
            continue
        if resolved.is_file() and _proposal_base(skill_root, resolved) == relative_path(skill_root, path):
            candidates.append((timestamp, resolved))
    return [candidate for _, candidate in sorted(candidates, key=lambda entry: (entry[0], entry[1].name), reverse=True)]


def _proposal_base(skill_root: Path, path: Path) -> str | None:
    parts = _proposal_parts(path)
    if parts is None:
        return None
    matches = []
    for child in path.parent.iterdir():
        if child.suffix.casefold() not in _MARKDOWN or is_proposal(child):
            continue
        # A proposta não carrega a extensão original. O pareamento só é válido quando único.
        same_stem = child.stem.casefold() == parts[0].casefold() if os.name == 'nt' else child.stem == parts[0]
        if same_stem:
            try:
                resolved = resolve_entry(skill_root, relative_path(skill_root, child))
            except SkillEditorError:
                continue
            if resolved.is_file():
                matches.append(relative_path(skill_root, resolved))
    return matches[0] if len(matches) == 1 else None


def _kind(path: Path, value: os.stat_result) -> str:
    if stat.S_ISDIR(value.st_mode):
        return 'directory'
    if is_proposal(path):
        return 'proposal'
    if path.suffix.casefold() in _MARKDOWN:
        return 'markdown'
    if path.suffix.casefold() in _IMAGES:
        return 'image'
    if value.st_size <= MAX_TEXT_BYTES:
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)), 'rb') as source:
            sample = source.read(4096)
        # Um caractere pode ter sido cortado no limite da amostra.
        trim_limit = 3 if value.st_size > len(sample) else 0
        for trim in range(trim_limit + 1):
            try:
                _decode(sample[:len(sample) - trim])
            except SkillEditorError:
                continue
            return 'text'
    return 'binary'


def _entry_revision(value: os.stat_result) -> str:
    return revision_bytes(json.dumps(_identity(value)).encode('ascii'))


def _marker(skill_root: Path, path: Path) -> bool:
    return path.parent == skill_root and path.name.casefold() in _MARKERS


def listing_entry(skill_root: Path, path: Path) -> dict:
    value = _stat(path)
    if value is None:
        raise _missing()
    kind = _kind(path, value)
    proposal_count = len(proposal_candidates(skill_root, path)) if kind == 'markdown' else 0
    mutable = not (_marker(skill_root, path) or kind == 'proposal' or proposal_count)
    return {'path': relative_path(skill_root, path), 'name': path.name, 'kind': kind, 'revision': _entry_revision(value),
            'editable': kind in {'markdown', 'text'} and value.st_size <= MAX_TEXT_BYTES,
            'movable': mutable, 'deletable': mutable, 'proposalCount': proposal_count}


def _entries(directory: Path) -> Iterator[Path]:
    for child in directory.iterdir():
        if not _component(child.name):
            continue
        try:
            if _stat(child) is not None:
                yield child
        except SkillEditorError:
            continue


def _tree(skill_root: Path, payload: dict) -> dict:
    path = resolve_entry(skill_root, payload.get('path', ''), allow_root=True)
    if not path.is_dir():
        raise _missing()
    offset = payload.get('offset', 0)
    if isinstance(offset, str) and re.fullmatch(r'[0-9]{1,5}', offset):
        offset = int(offset)
    if type(offset) is not int or not 0 <= offset <= MAX_TREE_SCAN:
        raise SkillEditorError('invalid_input', 'A posição da próxima página da pasta está inválida.')
    entries = []
    truncated = False
    for entry in _entries(path):
        if len(entries) >= MAX_TREE_SCAN:
            truncated = True
            break
        entries.append(entry)
    entries.sort(key=lambda entry: (not entry.is_dir(), entry.name.casefold(), entry.name))
    end = offset + MAX_TREE_RESULTS
    next_offset = end if end < len(entries) else None
    return {'path': relative_path(skill_root, path), 'revision': _entry_revision(path.stat()),
            'items': [listing_entry(skill_root, entry) for entry in entries[offset:end]],
            'nextOffset': next_offset, 'truncated': truncated or next_offset is not None}


def _search(skill_root: Path, payload: dict) -> dict:
    query = payload.get('query')
    if not isinstance(query, str) or not 0 < len(query.strip()) <= 200:
        raise SkillEditorError('invalid_input', 'Informe um termo de busca válido.')
    query = query.strip().casefold()
    results = []
    directories = deque([skill_root])
    visited = 0
    while directories:
        directory = directories.popleft()
        for entry in _entries(directory):
            if visited >= MAX_TREE_SCAN:
                return {'items': results, 'truncated': True}
            visited += 1
            if entry.is_dir():
                directories.append(entry)
            if query in relative_path(skill_root, entry).casefold():
                if len(results) >= MAX_TREE_RESULTS:
                    return {'items': results, 'truncated': True}
                results.append(listing_entry(skill_root, entry))
    return {'items': results, 'truncated': False}


def _file(skill_root: Path, path: Path) -> dict:
    result = listing_entry(skill_root, path)
    if result['kind'] == 'directory':
        raise _missing()
    result['entryRevision'] = result['revision']
    if result['kind'] in {'markdown', 'text', 'proposal'}:
        try:
            data, text = read_text_file(path)
        except SkillEditorError as error:
            if error.code not in {'unsupported_file', 'too_large'}:
                raise
            result.update({'editable': False, 'reason': error.code})
        else:
            endings = set(_line_endings(text))
            newline = {frozenset({'\r\n'}): 'CRLF', frozenset({'\r'}): 'CR'}.get(frozenset(endings), 'mixed' if len(endings) > 1 else 'LF')
            bom, encoding = _text_format(data)
            result.update({'revision': revision_bytes(data), 'content': _normalized(text), 'encoding': encoding.upper(),
                           'bom': bool(bom), 'newline': newline})
    if is_proposal(path):
        result['original'] = _proposal_base(skill_root, path)
    result['proposals'] = []
    for candidate in proposal_candidates(skill_root, path):
        try:
            revision = revision_bytes(read_file_bytes(candidate))
        except SkillEditorError as error:
            if error.code == 'too_large':
                continue
            raise
        result['proposals'].append({'path': relative_path(skill_root, candidate), 'revision': revision})
    return result


def _confirmation(payload: dict, path: str, previous: str, data: bytes) -> str:
    key = payload.get('_confirmationKey')
    if not isinstance(key, str) or len(key) < 32:
        raise SkillEditorError('confirmation_required', 'Revise e confirme o conteúdo antes de salvar.')
    signed = json.dumps(['skill-editor:save', payload['skill'], path, previous, revision_bytes(data)], ensure_ascii=False)
    return hmac.new(key.encode('utf-8'), signed.encode('utf-8'), sha256).hexdigest()


def _save_preview(original: str, data: bytes) -> list[dict] | None:
    """Calcula intervalos no texto normalizado, com fallback para a conferência no navegador."""
    before = _normalized(original)
    after = _normalized(_decode(data))
    if before == after:
        return []
    old_lines = len(before.splitlines())
    new_lines = len(after.splitlines())
    # Limita a memória dos blocos e o custo de comparar documentos densos.
    if max(old_lines, new_lines) > _PREVIEW_MAX_LINES or old_lines * new_lines > _PREVIEW_MAX_LINE_PAIRS:
        return None
    return compact_chunks(build_chunks(before, after, autojunk=False))


def _save(root: Path, skill_root: Path, path: Path, payload: dict, *, prepare: bool = False) -> dict:
    if is_proposal(path):
        raise SkillEditorError('protected', 'Use a revisão de proposta para alterar a definição correspondente.')
    kind = listing_entry(skill_root, path)['kind']
    if kind not in {'markdown', 'text'}:
        raise SkillEditorError('unsupported_file', 'A edição está disponível para arquivos de texto.')
    original, original_text = read_text_file(path)
    previous_revision = revision_bytes(original)
    if not _revision_match(previous_revision, payload.get('revision')):
        raise _stale()
    relative = relative_path(skill_root, path)
    data = encode_edited_text(payload.get('content'), original, preserve_frontmatter=relative == 'SKILL.md')
    if kind == 'markdown':
        ticket = _confirmation(payload, relative, previous_revision, data)
        if prepare:
            changed = data != original
            return {'path': relative, 'revision': previous_revision, 'resultHash': ticket, 'changed': changed, 'kind': kind,
                    'chunks': _save_preview(original_text, data) if changed else []}
        if not _revision_match(ticket, payload.get('resultHash')):
            raise SkillEditorError('confirmation_required', 'Revise e confirme novamente o conteúdo antes de salvar.')
    elif prepare:
        raise SkillEditorError('invalid_input', 'Este arquivo pode ser salvo diretamente.')
    write_atomic(root, path, data, previous=original)
    return _file(skill_root, path)


def _import_data(value: object) -> bytes:
    if not isinstance(value, str):
        raise SkillEditorError('invalid_input', 'Selecione um arquivo para importar.')
    if len(value) > 4 * ((MAX_ASSET_BYTES + 2) // 3):
        raise SkillEditorError('too_large', 'O arquivo supera o limite de importação.')
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise SkillEditorError('invalid_input', 'O conteúdo do arquivo importado está inválido.') from error
    if len(data) > MAX_ASSET_BYTES:
        raise SkillEditorError('too_large', 'O arquivo supera o limite de importação.')
    return data


def _asset(path: Path) -> dict:
    data = read_file_bytes(path, MAX_ASSET_BYTES)
    mime = 'application/octet-stream'
    extension = path.suffix.casefold()
    if extension == '.png' and data.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif extension == '.gif' and data.startswith((b'GIF87a', b'GIF89a')):
        mime = 'image/gif'
    elif extension in {'.jpg', '.jpeg'} and data.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif extension == '.webp' and data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        mime = 'image/webp'
    elif extension == '.avif' and data[4:12] == b'ftypavif':
        mime = 'image/avif'
    elif extension == '.bmp' and data.startswith(b'BM'):
        mime = 'image/bmp'
    return {'mime': mime, 'content': base64.b64encode(data).decode('ascii'), 'revision': revision_bytes(data), 'name': path.name}


def _rename(source: Path, target: Path) -> None:
    if os.name == 'nt':
        source.rename(target)
        return
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith('linux') and hasattr(library, 'renameat2'):
        rename = library.renameat2
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        result = rename(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    elif sys.platform == 'darwin' and hasattr(library, 'renamex_np'):
        rename = library.renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        result = rename(os.fsencode(source), os.fsencode(target), 4)
    else:
        raise SkillEditorError('storage_failed', 'A plataforma não oferece movimentação sem substituição.')
    if result:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def _move_or_delete(skill_root: Path, path: Path, action: str, payload: dict) -> dict:
    listed = listing_entry(skill_root, path)
    if not _revision_match(listed['revision'], payload.get('revision')):
        raise _stale()
    if not listed['movable']:
        raise SkillEditorError('protected', 'A entrada é protegida ou tem proposta pendente de revisão.')
    directory = listed['kind'] == 'directory'
    if action == 'delete':
        try:
            path.rmdir() if directory else path.unlink()
        except OSError as error:
            if directory and (error.errno in {errno.ENOTEMPTY, errno.EEXIST} or getattr(error, 'winerror', None) == 145):
                raise SkillEditorError('not_empty', 'Remova ou mova os itens da pasta antes de excluí-la.') from error
            raise
        return {'path': listed['path']}
    target = resolve_entry(skill_root, payload.get('to'), must_exist=False)
    if target == path:
        requested_name = payload['to'].rsplit('/', 1)[-1]
        if os.name == 'nt' and requested_name != path.name:
            target = path.with_name(requested_name)
            _rename(path, target)
            return listing_entry(skill_root, target)
        return listed
    if is_proposal(target) or _marker(skill_root, target):
        raise SkillEditorError('protected', 'O nome de destino é reservado para a definição ou para uma proposta.')
    if directory and target.is_relative_to(path):
        raise SkillEditorError('invalid_input', 'Uma pasta não pode ser movida para dentro dela própria.')
    if _stat(target) is not None:
        raise SkillEditorError('already_exists', 'Já existe uma entrada com esse nome.')
    _rename(path, target)
    return listing_entry(skill_root, target)


def _create_or_import(root: Path, skill_root: Path, path: Path, action: str, payload: dict) -> dict:
    if is_proposal(path):
        raise SkillEditorError('protected', 'O nome é reservado para propostas de revisão.')
    if _stat(path) is not None:
        raise SkillEditorError('already_exists', 'Já existe uma entrada com esse nome.')
    if action == 'import':
        write_atomic(root, path, _import_data(payload.get('content')), previous=None)
    elif payload.get('kind') == 'directory':
        if _marker(skill_root, path):
            raise SkillEditorError('protected', 'O nome é reservado para um arquivo da skill.')
        path.mkdir()
    elif payload.get('kind') == 'file':
        write_atomic(root, path, b'', previous=None)
    else:
        raise SkillEditorError('invalid_input', 'Selecione arquivo ou pasta.')
    return listing_entry(skill_root, path)


def dispatch(root: Path, action: str, payload: dict) -> dict:
    """Recebe caminhos relativos ao registro da skill e devolve metadados para o portal."""
    if not isinstance(payload, dict):
        raise SkillEditorError('invalid_input', 'Operação de Skills inválida.')
    root = root.resolve(strict=True)
    if action == 'metadata':
        return _metadata(root)
    if action == 'publication':
        return _publication(root, payload)
    if action == 'create-skill':
        return _create_skill(root, payload)
    if action in {'review-open', 'review-status', 'review-save', 'review-apply', 'review-discard', 'review-cleanup', 'review-preview'}:
        from .skill_editor_review import handle_review

        return handle_review(root, payload.get('skill'), action, payload)
    reads = {'tree', 'search', 'file', 'asset', 'prepare-save'}
    writes = {'create', 'import', 'save', 'move', 'delete'}
    if action in reads:
        skill_root = resolve_skill(root, payload.get('skill'))
        if action == 'tree':
            return _tree(skill_root, payload)
        if action == 'search':
            return _search(skill_root, payload)
        path = resolve_entry(skill_root, payload.get('path'))
        if action == 'file':
            return _file(skill_root, path)
        if action == 'asset':
            return _asset(path)
        return _save(root, skill_root, path, payload, prepare=True)
    if action in writes:
        with skill_editor_lock(root):
            skill_root = resolve_skill(root, payload.get('skill'))
            path = resolve_entry(skill_root, payload.get('path'), must_exist=action not in {'create', 'import'})
            if action in {'create', 'import'}:
                return _create_or_import(root, skill_root, path, action, payload)
            if action == 'save':
                return _save(root, skill_root, path, payload)
            return _move_or_delete(skill_root, path, action, payload)
    raise SkillEditorError('invalid_input', 'Operação de Skills inválida.')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('action')
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise SkillEditorError('too_large', 'A solicitação de Skills supera o limite de tamanho.')
        data = dispatch(args.home, args.action, json.loads(raw))
        response, status = {'ok': True, 'data': data}, 0
    except (json.JSONDecodeError, UnicodeError):
        response, status = {'ok': False, 'error': {'code': 'invalid_input', 'message': 'Operação de Skills inválida.'}}, 2
    except SkillEditorError as error:
        response, status = {'ok': False, 'error': {'code': error.code, 'message': str(error), 'details': error.details}}, 2
    except FileExistsError:
        response, status = {'ok': False, 'error': {'code': 'already_exists', 'message': 'Já existe uma entrada com esse nome.'}}, 2
    except FileNotFoundError:
        error = _missing()
        response, status = {'ok': False, 'error': {'code': error.code, 'message': str(error)}}, 2
    except OSError:
        response, status = {'ok': False, 'error': {'code': 'storage_failed', 'message': 'Não foi possível acessar os arquivos da skill.'}}, 2
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode('utf-8') + b'\n')
    return status


if __name__ == '__main__':
    # O adaptador de revisão usa as mesmas exceções pelo nome canônico do módulo.
    from onmyoji_daemon.skill_editor import main as run_editor

    raise SystemExit(run_editor())
