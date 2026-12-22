"""Política compartilhada de execução e migração das opções do Telegram."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import tomllib

from ..config_publication import operational_file_mode, publish_file
from ..instance import telegram_configuration_path
from ..state_layout import StateLayoutError, _active, execution_policy_path, telegram_state_path

DEFAULTS = {
    "max_parallel_conversations": 1,
    "turn_timeout_enabled": True,
    "turn_timeout_seconds": 900,
    "interrupt_grace_seconds": 15,
    "max_pending_items": 50,
    "max_global_pending_items": 1024,
    "post_turn_results": False,
}
_MAXIMUM = {"max_parallel_conversations": 16, "interrupt_grace_seconds": 60}
_QUEUE_FIELDS = {"max_pending_items", "max_global_pending_items"}


def _valid(field: str, value: object) -> bool:
    if type(DEFAULTS[field]) is bool:
        return type(value) is bool
    return type(value) is int and 1 <= value <= _MAXIMUM.get(field, 2**31 - 1)


def validate_policy(values: dict) -> dict:
    """Exige a política integral, inclusive a duração preservada no modo sem limite."""
    if not isinstance(values, dict) or values.keys() != DEFAULTS.keys():
        raise ValueError("Informe todos os campos da configuração de execução do Gateway.")
    for field in DEFAULTS:
        if not _valid(field, values[field]):
            raise ValueError(f"Valor inválido para {field}.")
    return {field: values[field] for field in DEFAULTS}


def _document(path: Path) -> tuple[dict, bool]:
    """Recupera as opções escalares legíveis se uma linha do TOML estiver inválida."""
    try:
        source = path.read_bytes().decode("utf-8-sig", errors="replace")
    except FileNotFoundError:
        return {}, False
    try:
        return tomllib.loads(source), True
    except ValueError:
        document = {}
        table = document
        for line in source.splitlines():
            if match := re.fullmatch(r"\s*\[([\w-]+)]\s*(?:#.*)?", line):
                table = document.setdefault(match[1], {})
            elif isinstance(table, dict) and "=" in line and "\ufffd" not in line:
                try:
                    table.update(tomllib.loads(line))
                except ValueError:
                    continue
        return document, False


def _effective(current: dict, legacy: dict) -> dict:
    values = {}
    for field, default in DEFAULTS.items():
        sections = ("limits", "agent") if field in _QUEUE_FIELDS else ("agent", "limits")
        sources = (current, *(legacy.get(name) for name in sections))
        values[field] = next((source[field] for source in sources
                              if isinstance(source, dict) and _valid(field, source.get(field))), default)
    return values


def read_policy(root: Path) -> dict:
    """Lê sem gravar. Uma opção ausente ou incompatível herda o valor legado válido."""
    current, _ = _document(execution_policy_path(root))
    if all(_valid(field, current.get(field)) for field in DEFAULTS):
        return {field: current[field] for field in DEFAULTS}
    legacy, _ = _document(telegram_configuration_path(root))
    return _effective(current, legacy)


def publish_configuration(root: Path, path: Path, text: str) -> None:
    """Publica TOML validado em uma troca atômica, com staging privado em tmp/."""
    staging = root.resolve() / "tmp"
    if staging.resolve() != staging or path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError("Caminho de configuração do Gateway inválido.")
    path.parent.mkdir(parents=True, exist_ok=True)
    staging.mkdir(exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix="gateway-config-", dir=staging)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        publish_file(temporary, path, mode=operational_file_mode(root))
    finally:
        temporary.unlink(missing_ok=True)


def save_policy(root: Path, values: dict) -> None:
    """Publica somente opções reconhecidas. Um campo inválido preserva o arquivo anterior."""
    document = {"schema_version": 1, **validate_policy(values)}
    text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in document.items())
    publish_configuration(root, execution_policy_path(root), text)


def ensure_policy(root: Path) -> None:
    """Inicializa o arquivo antes que uma configuração de canal seja criada ou regravada."""
    current, valid = _document(execution_policy_path(root))
    if not valid or not all(_valid(field, current.get(field)) for field in DEFAULTS):
        save_policy(root, read_policy(root))


def _toml_value(value: object) -> str:
    """Serializa os valores lidos pelo tomllib sem converter tipos de opções do canal."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_toml_value(k)} = {_toml_value(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, (bool, int, float)):
        return str(value).lower()
    return value.isoformat()


def _channel_text(document: dict) -> str:
    def key(name: str) -> str:
        return name if re.fullmatch(r"[a-zA-Z0-9_-]+", name) else _toml_value(name)

    lines = [f"{key(name)} = {_toml_value(value)}" for name, value in document.items() if not isinstance(value, dict)]
    for section, fields in document.items():
        if isinstance(fields, dict):
            lines.extend(("", f"[{key(section)}]"))
            lines.extend(f"{key(name)} = {_toml_value(value)}" for name, value in fields.items())
    return "\n".join(lines) + "\n"


def migrate_policy(root: Path) -> None:
    """Consolida a política com o serviço parado e só depois remove as opções transferidas.

    Em caso de falha entre as duas publicações, a próxima execução usa os
    campos já publicados no Gateway e termina a limpeza sem perder a precedência.
    """
    root = root.resolve()
    path, channel = execution_policy_path(root), telegram_configuration_path(root)
    backup = "config-before-delegation-v1.toml"
    backups = (channel.with_name(backup), telegram_state_path(root) / backup)
    for source in (path, channel, *backups):
        if source.resolve() != source or source.is_symlink():
            raise StateLayoutError("A migração exige arquivos locais do Gateway.")
    current, valid = _document(path)
    legacy, channel_valid = _document(channel)
    policy = _effective(current, legacy)
    expected = {"schema_version": 1, **policy}
    update = not valid or current != expected or any(type(current[k]) is not type(v) for k, v in expected.items())
    rewrite = channel.exists() and not channel_valid
    if channel.exists() and (type(legacy.get("schema_version")) is not int or legacy["schema_version"] != 2):
        legacy["schema_version"] = 2
        rewrite = True
    for section in ("agent", "limits"):
        if section in legacy and not isinstance(legacy[section], dict):
            legacy[section] = {}
            rewrite = True
        table = legacy.get(section)
        if isinstance(table, dict):
            for field in DEFAULTS.keys() & table.keys():
                del table[field]
                rewrite = True
    if not (update or rewrite or any(p.exists() for p in backups)):
        return
    if _active(root):
        raise StateLayoutError("Pare o daemon antes de migrar as configurações do Gateway.")
    if rewrite:
        text = _channel_text(legacy)
        tomllib.loads(text)
    if update:
        save_policy(root, policy)
    if tomllib.loads(path.read_text(encoding="utf-8")) != expected:
        raise ValueError("A configuração de execução do Gateway mudou durante a migração.")
    if rewrite:
        publish_configuration(root, channel, text)
    for obsolete in backups:
        obsolete.unlink(missing_ok=True)
