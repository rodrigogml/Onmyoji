"""Validação compartilhada de opções do runtime e permissões de áudio."""
from __future__ import annotations

from pathlib import Path

from ..artifacts import reject_links, workspace
from .service import EccoVoxError, EccoVoxService


CHOICE_LIMITS = {"voices": 120, "languages": 40}


def work_directory(root: Path) -> Path:
    work = workspace(root)
    if work.is_relative_to(root.resolve()):
        raise ValueError("O Work do EccoVox deve ficar fora da instância Onmyōji.")
    return work


def work_path(work: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("Informe um caminho absoluto dentro do Work.")
    reject_links(path)
    path = path.resolve()
    if not path.is_relative_to(work) or (path.exists() and not path.is_dir()):
        raise ValueError("Informe uma pasta dentro do Work.")
    return path


def staging_directory(project: Path, channel: str) -> Path:
    # Web sintetiza em memória. O Telegram grava o áudio de saída no staging.
    work = project.resolve()
    return work_path(work, str(work / ".onmyoji" / channel / "staging"))


def missing_staging_access(profile: dict, directory: Path, channel: str) -> list[str]:
    fields = ("readable_roots", "writable_roots") if channel == "telegram" else ("readable_roots",)
    missing = []
    for field in fields:
        if not any(directory.is_relative_to(Path(value).expanduser().resolve()) for value in profile[field]):
            missing.append(field)
    return missing


def capability_choices(payload: dict, key: str) -> list[dict[str, str]]:
    """Normaliza IDs públicos para seletores do setup e da WebUI."""
    tts = payload["capabilities"]["tts"]
    result = {}
    for item in tts[key]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        value = item["id"].strip()
        if not value or len(value) > CHOICE_LIMITS[key] or not value.isprintable():
            continue
        label = item.get("label")
        if not isinstance(label, str) or not label.strip() or not label.isprintable():
            label = value
        result.setdefault(value, {"value": value, "label": label.strip()[:160]})
    return list(result.values())


def load_capabilities(profile: dict, defaults: dict) -> dict:
    return EccoVoxService.capabilities_at(
        profile["base_url"], min(defaults["request_timeout_seconds"], 8),
        allow_private_network=profile.get("allow_private_network", False),
    )


def validate_choices(payload: dict, voice: str, language: str, *, require_synthesis: bool = False) -> None:
    if not (voice or language or require_synthesis):
        return
    if payload["capabilities"]["tts"]["status"] not in {"ready", "degraded"}:
        raise EccoVoxError("synthesis_unavailable", "A síntese de voz está indisponível nesse runtime.")
    for given, key in ((voice, "voices"), (language, "languages")):
        if given and given not in {item["value"] for item in capability_choices(payload, key)}:
            raise EccoVoxError("invalid_voice_option", "Escolha uma voz e um idioma disponíveis no runtime EccoVox.")
