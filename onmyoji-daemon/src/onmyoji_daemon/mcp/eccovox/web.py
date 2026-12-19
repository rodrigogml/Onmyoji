"""Operações administrativas do catálogo EccoVox e diagnóstico do runtime."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from ...execution_gateway.media_policy import MediaPolicyError
from ...execution_gateway.media_web import save_eccovox_catalog, saved_voice_profiles
from ...setup_initial import InitialSetupError
from ..artifacts import ArtifactPathError
from ..configuration import McpConfiguration, McpConfigurationError, ProfileCatalogConflict, profile_catalog_revision
from .service import EccoVoxError, EccoVoxService, valid_base_url
from .settings import capability_choices, load_capabilities, validate_choices, work_directory, work_path


DEFAULT_ENDPOINT = "http://127.0.0.1:8870"
OPERATIONS = ("status", "capabilities", "test", "defaults", "create", "edit", "enable", "disable", "remove")
PROFILE_FIELDS = ("description", "base_url", "allow_private_network", "voice", "language",
                  "default_output_directory", "readable_roots", "writable_roots")
PATH_FIELDS = ("default_output_directory", "readable_roots", "writable_roots")
LIMITS = {
    "request_timeout_seconds": ("Tempo limite por requisição (segundos)", 300),
    "max_audio_bytes": ("Tamanho máximo de áudio (bytes)", 104857600),
    "max_text_characters": ("Máximo de caracteres para síntese", 100000),
}
STATUS_LABELS = {
    "ready": "Disponível", "ok": "Disponível", "healthy": "Disponível", "available": "Disponível",
    "degraded": "Degradada", "disabled": "Desabilitada", "unavailable": "Indisponível",
    "error": "Indisponível", "failed": "Indisponível",
}


def _profile_paths(root: Path, profile: dict) -> tuple[dict, list[Path]]:
    work = work_directory(root)
    readable = [work_path(work, value) for value in profile["readable_roots"]]
    writable = [work_path(work, value) for value in profile["writable_roots"]]
    if not writable:
        raise ValueError("Informe ao menos uma pasta autorizada para escrita.")
    output = profile["default_output_directory"]
    if output:
        directory = work_path(work, output)
    else:
        directory = work_path(work, str(work / ".onmyoji" / "eccovox" / "output"))
        if not any(directory.is_relative_to(path) for path in writable):
            directory = work_path(work, str(writable[0] / ".onmyoji" / "eccovox" / "output"))
    if not any(directory.is_relative_to(path) for path in writable):
        raise ValueError("Selecione uma pasta de saída dentro de uma raiz autorizada para escrita.")
    return {**profile, "readable_roots": list(map(str, readable)), "writable_roots": list(map(str, writable)),
            "default_output_directory": str(directory) if output else ""}, [*readable, *writable]


def _endpoint(form: dict) -> dict:
    endpoint = form.get("base_url", "").strip()
    allow_private = form.get("allow_private_network", "") == "1"
    if not valid_base_url(endpoint, allow_private_network=allow_private):
        raise EccoVoxError("invalid_endpoint", "Use um endereço HTTP local ou um IP privado explicitamente autorizado.")
    return {"base_url": endpoint.rstrip("/"), "allow_private_network": allow_private}


def _candidate(form: dict, enabled: bool) -> dict:
    values = {field: form.get(field, "").strip() for field in PROFILE_FIELDS}
    for field in ("readable_roots", "writable_roots"):
        values[field] = [line.strip() for line in values[field].splitlines() if line.strip()]
    return {**values, **_endpoint(form), "enabled": enabled}


def _runtime_status(payload: dict, key: str) -> str:
    value = payload["capabilities"].get(key)
    status = value.get("status") if isinstance(value, dict) else None
    return STATUS_LABELS.get(status, "Não informada") if isinstance(status, str) else "Não informada"


def _capabilities(profile: dict, defaults: dict) -> dict:
    payload = load_capabilities(profile, defaults)
    ready = payload["capabilities"]["tts"]["status"] in {"ready", "degraded"}
    return {
        "voices": capability_choices(payload, "voices") if ready else [],
        "languages": capability_choices(payload, "languages") if ready else [],
        "tts": _runtime_status(payload, "tts"),
        "stt": _runtime_status(payload, "stt"),
    }


def _test(config: McpConfiguration, profile: dict, defaults: dict, *, check_choices: bool = False) -> str:
    health = EccoVoxService(config.root).health_at(
        profile["base_url"], min(defaults["request_timeout_seconds"], 8),
        allow_private_network=profile.get("allow_private_network", False),
    )
    status = health.get("status")
    if not isinstance(status, str) or not status.strip() or STATUS_LABELS.get(status) in {"Indisponível", "Desabilitada"}:
        raise EccoVoxError("runtime_unavailable", "O runtime EccoVox não informou um estado operacional.")
    payload = load_capabilities(profile, defaults)
    if check_choices:
        validate_choices(payload, profile.get("voice", ""), profile.get("language", ""))
    version = health.get("version")
    version_label = f" · versão {version}" if isinstance(version, str) and re.fullmatch(r"[\w.+-]{1,64}", version) else ""
    return f"EccoVox respondeu{version_label}. Síntese: {_runtime_status(payload, 'tts')}. Transcrição: {_runtime_status(payload, 'stt')}."


def _status(config: McpConfiguration, document: dict) -> dict:
    try:
        work = str(work_directory(config.root))
    except (ValueError, OSError, RuntimeError):
        work = ""
    try:
        links = saved_voice_profiles(config.root)
    except (OSError, ValueError, AttributeError):
        links = {}
    return {
        "revision": profile_catalog_revision(document),
        "limits": [{"name": key, "label": label, "max": maximum, "value": document["defaults"][key]}
                   for key, (label, maximum) in LIMITS.items()],
        "links": links, "work": work, "endpoint": DEFAULT_ENDPOINT,
        "profiles": [{"name": name, **profile} for name, profile in sorted(document["profiles"].items())],
    }


def execute(root: Path, operation: str, form: dict) -> dict:
    """Executa operações autenticadas pelo portal com revisão para cada mutação."""
    if operation not in OPERATIONS or not isinstance(form, dict) or any(not isinstance(value, str) for value in form.values()):
        raise ValueError("Operação EccoVox inválida.")
    config = McpConfiguration(root)
    document = config.eccovox()
    config.validate_eccovox(document)
    profiles, defaults = document["profiles"], document["defaults"]
    if operation == "status":
        return _status(config, document)
    name = form.get("name", "")
    previous = profiles.get(name)
    if operation == "capabilities":
        if form.get("source") == "gateway":
            if not previous or not previous["enabled"]:
                raise EccoVoxError("profile_unavailable", "Selecione um perfil EccoVox ativo.")
            return _capabilities(previous, defaults)
        return _capabilities(_endpoint(form), defaults)
    if operation == "test":
        if not previous:
            raise EccoVoxError("profile_unavailable", "O perfil EccoVox está indisponível.")
        return {"message": _test(config, previous, defaults)}

    revision = profile_catalog_revision(document)
    if form.get("revision") != revision:
        raise ProfileCatalogConflict("A configuração EccoVox mudou. Revise os valores antes de salvar.")
    directories = []
    if operation == "defaults":
        for key in LIMITS:
            if not re.fullmatch(r"[0-9]{1,9}", form.get(key, "")):
                raise ValueError("Informe os limites do EccoVox como números inteiros.")
            defaults[key] = int(form[key])
        message = "Limites do EccoVox salvos."
    elif operation in {"create", "edit"}:
        if operation == "create" and (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or previous):
            raise ValueError("Informe um nome de perfil válido e ainda disponível.")
        if operation == "edit" and not previous:
            raise EccoVoxError("profile_unavailable", "O perfil EccoVox está indisponível.")
        profile = _candidate(form, bool(previous and previous["enabled"]))
        if not previous or any(profile[key] != previous.get(key, "") for key in PATH_FIELDS):
            profile, directories = _profile_paths(root, profile)
        profiles[name] = profile
        config.validate_eccovox(document)
        endpoint_changed = bool(previous and any(profile[key] != previous.get(key, False)
                                                 for key in ("base_url", "allow_private_network")))
        choices_changed = any(profile[key] != (previous or {}).get(key, "") for key in ("voice", "language"))
        if profile["enabled"] and endpoint_changed:
            _test(config, profile, defaults, check_choices=True)
        elif (choices_changed or endpoint_changed) and (profile["voice"] or profile["language"]):
            validate_choices(load_capabilities(profile, defaults), profile["voice"], profile["language"])
        message = "Perfil EccoVox atualizado." if previous else "Perfil EccoVox cadastrado como inativo."
    elif not previous:
        raise EccoVoxError("profile_unavailable", "O perfil EccoVox está indisponível.")
    elif operation == "enable":
        profile, directories = _profile_paths(root, previous)
        _test(config, profile, defaults, check_choices=True)
        profiles[name] = profile | {"enabled": True}
        message = "Perfil EccoVox ativado."
    elif operation == "disable":
        profiles[name] = previous | {"enabled": False}
        message = "Perfil EccoVox inativado."
    else:
        if form.get("confirm") != "1":
            raise ValueError("Confirme a remoção do perfil EccoVox.")
        del profiles[name]
        message = "Perfil EccoVox removido."

    save_eccovox_catalog(config, document, revision, directories)
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("operation", choices=OPERATIONS)
    arguments = parser.parse_args()
    try:
        result = {"ok": True, "data": execute(arguments.home, arguments.operation, json.load(sys.stdin))}
    except (EccoVoxError, MediaPolicyError, InitialSetupError) as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except ProfileCatalogConflict as error:
        result = {"ok": False, "error": {"code": "stale_revision", "message": str(error)}}
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
        message = str(error) if type(error) is ValueError or isinstance(error, (McpConfigurationError, ArtifactPathError)) else "Não foi possível acessar ou gravar as configurações do EccoVox."
        result = {"ok": False, "error": {"code": "invalid_config", "message": message}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
