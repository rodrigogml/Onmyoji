"""Políticas da conta e cópias integrais usadas na retenção remota."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile

from .contracts import EmailError, identifier, require


KEEP = {"mode": "keep"}
MAX_DAYS = 36525


def validate_retention(policy):
    require(isinstance(policy, dict) and policy.get("mode") in ("keep", "after_turn", "after_days"),
            "invalid_retention", "Selecione uma política de retenção válida.")
    dated = policy["mode"] == "after_days"
    require(policy.keys() == ({"mode", "days"} if dated else {"mode"}),
            "invalid_retention", "Informe o prazo somente na política por dias.")
    require(not dated or type(policy["days"]) is int and 1 <= policy["days"] <= MAX_DAYS,
            "invalid_retention", f"Informe um prazo entre 1 e {MAX_DAYS} dias.")


def archive_path(workspace: Path, account: str, event_id: str) -> Path:
    from ...agent_notification.contract import is_uuid7

    require(is_uuid7(event_id), "invalid_event", "Identificador de arquivo inválido.")
    directories = (workspace / ".onmyoji", workspace / ".onmyoji" / "email-archive",
                   workspace / ".onmyoji" / "email-archive" / identifier(account))
    for directory in directories:
        require(directory.resolve() == directory and not directory.is_symlink(),
                "archive_path_unsafe", "Diretório da cópia integral inseguro.")
    path = directories[-1] / (event_id + ".eml")
    require(path.resolve() == path and not path.is_symlink(), "archive_path_unsafe", "Caminho da cópia integral inseguro.")
    return path


def read_archive(path: Path, expected: str, max_bytes: int) -> bytes:
    require(path.is_file() and not path.is_symlink(), "archive_unavailable", "A cópia integral está indisponível.")
    try:
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
    except OSError as error:
        raise EmailError("archive_unavailable", "A cópia integral está indisponível.") from error
    require(len(data) <= max_bytes and hashlib.sha256(data).hexdigest() == expected,
            "archive_mismatch", "A cópia integral não passou na verificação.")
    return data


def save_archive(path: Path, data: bytes) -> str:
    """Publica o original completo antes de registrar seu resumo no SQLite."""
    checksum = hashlib.sha256(data).hexdigest()
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, stage = tempfile.mkstemp(dir=path.parent, prefix=".eml-")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stage, path)
            if os.name != "nt":
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            Path(stage).unlink(missing_ok=True)
    read_archive(path, checksum, len(data))
    return checksum
