"""Materialização confinada de anexos Web para um turno do App Server."""
from __future__ import annotations

from contextlib import nullcontext
import hashlib
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from typing import Any

from ..mcp.document_processing.paths import reject_links
from ..web_conversations.audio import AUDIO_SUFFIXES


_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{16,64}")
_IMAGE_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


class WebAttachmentPreparationError(RuntimeError):
    """Um anexo admitido não está disponível de forma íntegra para o turno."""


def web_execution_staging(workspace: Path, execution: str, *, goal: str | None = None) -> Path:
    if not _IDENTIFIER.fullmatch(execution):
        raise WebAttachmentPreparationError("O identificador do turno Web é inválido.")
    directory = workspace / ".onmyoji" / "web" / "staging"
    if goal is not None:
        if not _IDENTIFIER.fullmatch(goal):
            raise WebAttachmentPreparationError("O identificador da meta Web é inválido.")
        directory /= "goal-" + goal
    return directory / execution


def _attachment_suffix(name: str, mime: str) -> str:
    suffix = Path(name).suffix.lower()
    return _IMAGE_SUFFIX.get(mime) or AUDIO_SUFFIXES.get(mime) or (suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else "")


def stage_web_attachment(instance: Path, workspace: Path, execution: str, attachment: dict[str, Any], *,
                         goal: str | None = None, reopen: bool = False) -> tuple[Path, str, bool]:
    """Copia bytes exatos do blob admitido, sem seguir links nem interpretar o arquivo."""
    from ..web_conversations.attachments import WebAttachmentFiles, attachment_media_type

    identifier = attachment.get("id")
    size, digest = attachment.get("size"), attachment.get("sha256")
    if (not isinstance(identifier, str) or not _IDENTIFIER.fullmatch(identifier)
            or type(size) is not int or size < 0
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise WebAttachmentPreparationError("Os metadados do anexo Web são inválidos.")
    directory = web_execution_staging(workspace, execution, goal=goal)
    directory = (directory / "reopened" if reopen else directory) / identifier
    try:
        with WebAttachmentFiles(instance, workspace).open(attachment, verify_hash=False) as raw:
            mime = attachment_media_type(raw, size)
            stored = attachment.get("mime_type")
            if mime != stored and not (stored == "application/octet-stream" and mime in AUDIO_SUFFIXES):
                raise WebAttachmentPreparationError("O formato armazenado não confere com o arquivo admitido.")
            reject_links(directory)
            directory.parent.mkdir(parents=True, exist_ok=True)
            directory.mkdir(mode=0o700, exist_ok=reopen)
            destination = directory / ("input" + _attachment_suffix(attachment["name"], mime))
            location = TemporaryDirectory(dir=directory) if reopen else nullcontext(directory)
            with location as target:
                copy = Path(target) / destination.name
                raw.seek(0)
                digestor, remaining = hashlib.sha256(), size
                with copy.open("xb") as staged:
                    while remaining:
                        chunk = raw.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        staged.write(chunk)
                        digestor.update(chunk)
                        remaining -= len(chunk)
                    if remaining or raw.read(1) or digestor.hexdigest() != digest:
                        raise WebAttachmentPreparationError("O conteúdo do anexo mudou depois do aceite.")
                reject_links(destination)
                if reopen:
                    copy.replace(destination)
    except (OSError, TypeError, ValueError, KeyError) as error:
        raise WebAttachmentPreparationError("Não foi possível materializar um anexo Web admitido.") from error
    return destination, mime, mime in _IMAGE_SUFFIX


def remove_web_execution_staging(workspace: Path, execution: str, resource: str) -> bool:
    """Remove apenas a cópia transitória no diretório exato do turno."""
    try:
        directory = web_execution_staging(workspace, execution)
        candidate = Path(resource)
        if candidate != directory:
            parent = candidate.parent
            if parent.parent != directory.parent or not parent.name.startswith("goal-"):
                return False
            directory = web_execution_staging(workspace, execution, goal=parent.name.removeprefix("goal-"))
            if candidate != directory:
                return False
        reject_links(directory)
        shutil.rmtree(directory)
        if directory.parent.name.startswith("goal-"):
            try:
                directory.parent.rmdir()
            except OSError:
                pass
    except FileNotFoundError:
        return True
    except (OSError, ValueError, WebAttachmentPreparationError):
        return False
    return True
