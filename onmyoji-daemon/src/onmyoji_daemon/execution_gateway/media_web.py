"""Operações administrativas das políticas de mídia da instância."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tomllib

from ..agent_notification.configuration import NotificationConfiguration
from ..config_publication import write_instance_bytes, write_instance_text
from ..instance import telegram_configuration_path
from ..mcp.configuration import McpConfiguration, McpConfigurationError, ProfileCatalogConflict, profile_catalog_revision
from ..mcp.eccovox.service import EccoVoxError
from ..mcp.eccovox.settings import load_capabilities, missing_staging_access, staging_directory, validate_choices, work_directory
from ..setup_initial import InitialSetupError, initial_installation_lock
from ..state_layout import state_path
from ..telegram import Settings
from .media_policy import (MAX_ATTACHMENTS_PER_MESSAGE, MIB, TELEGRAM_DOWNLOAD_BYTES, TELEGRAM_UPLOAD_BYTES,
                           MediaPolicyError, normalized_extensions, policy_path, read_policy)


FILES = {
    "max_attachment_bytes": ("Tamanho por arquivo recebido (MiB)", "size", 1, 2048),
    "max_batch_attachment_bytes": ("Total recebido por mensagem (MiB)", "size", 1, 8192),
    "max_inbound_count": ("Quantidade recebida por mensagem", "number", 1, MAX_ATTACHMENTS_PER_MESSAGE),
    "max_outbound_media_bytes": ("Tamanho por arquivo enviado (MiB)", "size", 1, 2048),
    "max_outbound_batch_bytes": ("Total enviado por resposta (MiB)", "size", 1, 8192),
    "max_outbound_media_per_turn": ("Quantidade enviada por resposta", "number", 1, MAX_ATTACHMENTS_PER_MESSAGE),
    "max_retained_attachment_bytes": ("Cota de armazenamento por conversa (MiB)", "size", 1, 32768),
    "extensions": ("Extensões aceitas na entrada (vazio = formatos do canal)", "extensions"),
}

AUDIO = {
    "audio_in_bytes": ("Tamanho adicional por áudio recebido (MiB, 0 = limite de anexos)", "size", 0, 2048),
    "audio_in_seconds": ("Duração máxima de áudio recebido (segundos, 0 = sem teto adicional)", "number", 0, 86400),
    "audio_in_extensions": ("Extensões de áudio recebidas (vazio = formatos do canal)", "extensions"),
    "transcribe_voice": ("Transcrever mensagens de voz automaticamente", "switch"),
    "transcribe_audio": ("Transcrever arquivos de áudio automaticamente", "switch"),
    "audio_out_bytes": ("Tamanho adicional por áudio enviado (MiB, 0 = limite de anexos)", "size", 0, 2048),
    "audio_out_seconds": ("Duração máxima de áudio enviado (segundos, 0 = sem teto adicional)", "number", 0, 86400),
    "audio_out_extensions": ("Extensões de áudio enviadas (vazio = formatos do canal)", "extensions"),
    "voice_profile": ("Perfil EccoVox para transcrição e síntese", "profile"),
    "voice_enabled": ("Permitir respostas sintetizadas", "switch"),
    "voice_format": ("Formato da resposta sintetizada", "format"),
    "voice_name": ("Voz (vazio = padrão do perfil)", "text"),
    "voice_language": ("Idioma (vazio = padrão do perfil)", "text"),
    "voice_speed": ("Velocidade da fala", "decimal", 0.25, 4),
    "voice_max_text": ("Máximo de caracteres para síntese", "number", 1, 4000),
    "voice_fallback_to_text": ("Entregar o texto quando a síntese falhar", "switch"),
}

NARRATION_LEVELS = {"omit": "Omitir", "mention": "Mencionar", "summary": "Resumir", "detail": "Detalhar"}
NARRATION_FIELDS = {
    f"narration_{kind}": (f"Leitura de {label}", "narration")
    for kind, label in {
        "table": "tabelas", "grid": "grades", "chart": "gráficos", "image": "imagens",
        "code": "código", "mermaid": "diagramas Mermaid", "question": "perguntas e opções",
        "html": "HTML", "svg": "SVG", "file": "arquivos", "audio": "áudios", "voice": "mensagens de voz",
        "miniapp": "MiniApps", "sticker": "figurinhas",
    }.items()
}

PAGES = {
    "anexos": ("web_files",),
    "audio": ("web_audio",),
    "telegram": ("telegram_options", "telegram_files", "telegram_audio"),
    "eccovox": ("web_audio", "telegram_audio"),
}

TELEGRAM_OPTIONS = {
    "poll_timeout": ("Espera por novas mensagens (segundos)", "number", 1, 55),
    "agent_outbound_media": ("Permitir que o agente envie mídia", "switch"),
    "default_share_thoughts": ("Compartilhar o andamento por padrão", "switch"),
    "default_delete_thoughts": ("Limpar as mensagens de andamento por padrão", "switch"),
}


def _fields(block: str) -> dict:
    if block == "telegram_options":
        return TELEGRAM_OPTIONS
    if block.endswith("_files"):
        return FILES
    if block == "telegram_audio":
        return {**AUDIO, "voice_auto_off_minutes": ("Voltar ao texto após (minutos)", "number", 1, 1440)}
    return {**{key: value for key, value in AUDIO.items() if key != "voice_fallback_to_text"}, **NARRATION_FIELDS}


def _formats(block: str, value: str) -> list[str]:
    supported = ["mp3", "wav", "flac"] if block == "web_audio" else ["mp3"]
    return list(dict.fromkeys([*supported, value]))


def _page_fields(page: str, block: str) -> dict:
    fields = _fields(block)
    if not block.endswith("_audio"):
        return fields
    return {key: field for key, field in fields.items()
            if key.startswith("audio_") == (page != "eccovox")}


def _parse(block: str, fields: dict, previous: dict, profiles: list[str], schema: dict) -> dict:
    if fields.keys() - schema.keys():
        raise ValueError("O formulário contém campos desconhecidos.")
    result = previous.copy()
    for key, (label, kind, *bounds) in schema.items():
        raw = fields.get(key, "")
        if not isinstance(raw, str) or len(raw) > 500 or any(ord(char) < 32 for char in raw):
            raise ValueError(f"Valor inválido em {label}.")
        raw = raw.strip()
        if kind == "switch":
            if raw not in {"", "1"}:
                raise ValueError(f"Valor inválido em {label}.")
            value = raw == "1"
        elif kind in {"size", "number", "decimal"}:
            low, high = bounds
            try:
                value = int(raw) if kind == "number" else float(raw.replace(",", "."))
                if not low <= value <= high:
                    raise ValueError()
            except ValueError:
                raise ValueError(f"{label} deve estar entre {low} e {high}.") from None
            if kind == "size":
                value = previous[key] if raw == str(previous[key] / MIB) else round(value * MIB)
        elif kind == "extensions":
            value = normalized_extensions(raw)
        elif kind == "format":
            if raw not in _formats(block, previous[key]):
                raise ValueError("Formato de síntese inválido para este canal.")
            value = raw
        elif kind == "narration":
            value = raw if key in fields else previous[key]
            if value not in NARRATION_LEVELS:
                raise ValueError(f"Nível de narração inválido em {label}.")
        elif kind == "profile":
            if raw and raw not in {*profiles, previous[key]}:
                raise ValueError("Escolha um perfil EccoVox disponível.")
            value = raw
        else:
            value = raw
            if (key == "voice_name" and len(value) > 120) or (key == "voice_language" and len(value) > 40):
                raise ValueError(f"Valor inválido em {label}.")
        result[key] = value
    if block.endswith("_files"):
        for single, batch in (("max_attachment_bytes", "max_batch_attachment_bytes"),
                              ("max_outbound_media_bytes", "max_outbound_batch_bytes")):
            if not result[single] <= result[batch] <= result["max_retained_attachment_bytes"]:
                raise ValueError("O tamanho por arquivo deve caber no total e o total deve caber na cota da conversa.")
    if block.endswith("_audio") and "voice_profile" in schema:
        if result["voice_enabled"] and not result["voice_profile"]:
            raise ValueError("Selecione um perfil EccoVox para habilitar as respostas sintetizadas.")
    if "audio_in_seconds" in schema:
        if (result["audio_in_seconds"] or result["audio_out_seconds"]) and not all(
            shutil.which(program) for program in ("ffprobe", "ffmpeg")
        ):
            raise ValueError("O ffprobe e o ffmpeg devem estar no PATH da instância para limitar a duração.")
    return result


def _revision(settings: Settings, block: str) -> str:
    return hashlib.sha256(json.dumps(_values(settings, block), sort_keys=True).encode()).hexdigest()


def _values(settings: Settings, block: str) -> dict:
    source = asdict(getattr(settings, block)) if block != "telegram_options" else {
        key: getattr(settings, key) for key in TELEGRAM_OPTIONS
    }
    return {key: source[key] for key in _fields(block)}


def _write_policy_block(root: Path, document: dict, block: str, updates: dict) -> None:
    document[block] = document.get(block, {}) | updates
    write_instance_text(root, policy_path(root), json.dumps(document, ensure_ascii=False, indent=2) + "\n")


def _form(settings: Settings, page: str, block: str, profiles: list[str]) -> dict:
    values = _values(settings, block)
    fields = []
    for key, (label, kind, *bounds) in _page_fields(page, block).items():
        value = values[key]
        options = []
        if kind == "profile":
            options = list(dict.fromkeys(["", *profiles, value]))
        if kind == "format":
            options = _formats(block, value)
        if kind == "narration":
            options = [{"value": option, "label": label} for option, label in NARRATION_LEVELS.items()]
        fields.append({"name": key, "label": label, "kind": kind, "value": value / MIB if kind == "size" else value,
                       "bounds": bounds, "options": options})
    return {"id": block, "revision": _revision(settings, block), "fields": fields}


def saved_voice_profiles(root: Path, document: dict | None = None) -> dict[str, str]:
    """Resolve vínculos mesmo quando outros parâmetros do daemon impedem a inicialização."""
    try:
        legacy = tomllib.loads(telegram_configuration_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        legacy = {}
    legacy_profile = str(legacy.get("voice_reply", {}).get("eccovox_profile") or "")
    policy = read_policy(root) if document is None else document
    return {channel: policy.get(channel + "_audio", {}).get("voice_profile", legacy_profile)
            for channel in ("web", "telegram")}


def protect_voice_links(root: Path, previous: dict, candidate: dict) -> None:
    """Mantém os perfis e o acesso às pastas de canais já vinculados."""
    profiles_changed = any(
        name not in candidate["profiles"]
        or (profile["enabled"] and not candidate["profiles"][name]["enabled"])
        or any(profile[key] != candidate["profiles"][name][key] for key in ("readable_roots", "writable_roots"))
        for name, profile in previous["profiles"].items()
    )
    if not profiles_changed:
        return
    for channel, name in saved_voice_profiles(root).items():
        before = previous["profiles"].get(name)
        after = candidate["profiles"].get(name)
        if not before:
            continue
        label = "Web" if channel == "web" else "Telegram"
        if not after or (before["enabled"] and not after["enabled"]):
            raise MediaPolicyError("profile_in_use", f"Troque ou remova o vínculo do perfil na aba Gateway ({label}).")
        if any(before[key] != after[key] for key in ("readable_roots", "writable_roots")):
            directory = staging_directory(work_directory(root), channel)
            missing = set(missing_staging_access(after, directory, channel))
            missing_before = set(missing_staging_access(before, directory, channel))
            if missing - missing_before:
                raise MediaPolicyError("profile_in_use", f"Preserve o acesso à pasta temporária do canal {label}.")


def save_eccovox_catalog(config: McpConfiguration, document: dict, revision: str, directories=()) -> None:
    """Serializa as alterações de catálogo com a seleção de perfis do Gateway."""
    with initial_installation_lock(config.root, filename="gateway-media.lock"):
        current = config.eccovox()
        if profile_catalog_revision(current) != revision:
            raise ProfileCatalogConflict("A configuração EccoVox mudou. Revise os valores antes de salvar.")
        protect_voice_links(config.root, current, document)
        config.validate_eccovox(document)
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
        config.save_eccovox(document, expected_revision=revision)


def _save_voice_policy(
    root: Path, document: dict, settings: Settings, block: str, changes: dict,
    *, confirmed: bool, check_runtime: bool, fields: dict, staging_path: str | None = None,
) -> Path | None:
    """Publica o vínculo sob o lock de mídia e reverte concessões se a política falhar."""
    previous = _values(settings, block)
    channel = block.removesuffix("_audio")
    name = changes["voice_profile"]
    config = McpConfiguration(root)
    catalog = config.eccovox()
    profile = catalog["profiles"].get(name)
    available = profile is not None and profile.get("enabled") is True
    voice_changed = any(changes[key] != previous[key] for key in ("voice_name", "voice_language"))
    new_use = changes["voice_enabled"] and not previous["voice_enabled"]
    new_use |= any(changes[key] and not previous[key] for key in ("transcribe_voice", "transcribe_audio"))
    new_link = name != previous["voice_profile"]
    if name and not available and (new_link or new_use or voice_changed):
        raise MediaPolicyError("profile_unavailable", "Selecione um perfil EccoVox ativo para este canal.")
    if changes["voice_enabled"] and not name:
        raise ValueError("Selecione um perfil EccoVox para habilitar as respostas sintetizadas.")
    if voice_changed and not name and (changes["voice_name"] or changes["voice_language"]):
        raise ValueError("Selecione um perfil EccoVox para escolher voz ou idioma.")
    explicit_choices = changes["voice_name"] or changes["voice_language"]
    if check_runtime and available and ((explicit_choices and (voice_changed or new_link))
                                        or (changes["voice_enabled"] and (new_link or new_use))):
        validate_choices(
            load_capabilities(profile, catalog["defaults"]),
            changes["voice_name"] or profile.get("voice", ""),
            changes["voice_language"] or profile.get("language", ""),
            require_synthesis=changes["voice_enabled"],
        )

    directory = staging_directory(settings.project, channel) if available else None
    missing = missing_staging_access(profile, directory, channel) if directory is not None else []
    if missing and not confirmed:
        raise MediaPolicyError("staging_confirmation_required", "Confirme a autorização da pasta temporária deste canal.")
    if missing and check_runtime and staging_path != str(directory):
        raise MediaPolicyError("revision_conflict", "A pasta temporária mudou. Revise a autorização antes de salvar.")
    snapshot = None
    if missing:
        snapshot = config.eccovox_path.read_bytes()
        candidate = deepcopy(catalog)
        for field in missing:
            candidate["profiles"][name][field].append(str(directory))
        directory.mkdir(parents=True, exist_ok=True)
        config.save_eccovox(candidate, expected_revision=profile_catalog_revision(catalog))
    try:
        if changes != previous:
            _write_policy_block(root, document, block, {key: changes[key] for key in fields})
    except (OSError, ValueError):
        if snapshot is not None:
            write_instance_bytes(root, config.eccovox_path, snapshot)
        raise
    return directory


def read_setup_voice_reply(root: Path) -> tuple[dict, str]:
    settings = Settings.load(root, state_path(root, "daemon"), verify_vault=False, allow_uninstalled=True)
    block = "telegram_audio"
    return _values(settings, block), _revision(settings, block)


def save_setup_voice_reply(root: Path, changes: dict, expected_revision: str | None = None) -> Path | None:
    """Grava a seleção feita no setup usando a política efetiva do Telegram."""
    with initial_installation_lock(root, filename="gateway-media.lock"):
        document = read_policy(root)
        settings = Settings.load(root, state_path(root, "daemon"), verify_vault=False,
                                 media_document=document, allow_uninstalled=True)
        block = "telegram_audio"
        if expected_revision is not None and expected_revision != _revision(settings, block):
            raise MediaPolicyError("revision_conflict", "A configuração mudou. Reabra o ajuste de voz do Telegram.")
        return _save_voice_policy(
            root, document, settings, block, _values(settings, block) | changes,
            confirmed=True, check_runtime=False, fields=changes,
        )


def execute(root: Path, action: str, body: dict) -> dict:
    page = body.get("page")
    if not isinstance(page, str) or page not in PAGES:
        raise ValueError("Página de configuração inválida.")
    data_dir = state_path(root, "daemon")
    if action == "save":
        block = body.get("block")
        if block not in PAGES[page] or not isinstance(body.get("fields"), dict):
            raise ValueError("Formulário de configuração inválido.")
        with initial_installation_lock(root, filename="gateway-media.lock"):
            document = read_policy(root)
            current = Settings.load(root, data_dir, verify_vault=False, media_document=document)
            if body.get("revision") != _revision(current, block):
                raise MediaPolicyError("revision_conflict", "A configuração mudou. Reabra a página antes de salvar.")
            profiles = []
            if page == "eccovox":
                config = McpConfiguration(root)
                catalog = config.eccovox()
                if body.get("catalog_revision") != profile_catalog_revision(catalog):
                    raise MediaPolicyError("revision_conflict", "Os perfis EccoVox mudaram. Revise a seleção antes de salvar.")
                profiles = sorted(name for name, profile in catalog["profiles"].items() if profile.get("enabled") is True)
            schema = _page_fields(page, block)
            changes = _parse(block, body["fields"], _values(current, block), profiles, schema)
            if block == "telegram_options" and changes["agent_outbound_media"] and current.sandbox == "read-only":
                raise ValueError("Use um sandbox com permissão de escrita para o agente enviar mídia no Telegram.")
            if page == "eccovox":
                _save_voice_policy(root, document, current, block, changes,
                                   confirmed=body.get("confirm_staging") == "1", check_runtime=True,
                                   fields=schema, staging_path=body.get("staging_path"))
            elif changes == _values(current, block):
                return {"message": "As configurações já estão com esses valores."}
            else:
                _write_policy_block(root, document, block, {key: changes[key] for key in schema})
        return {"message": "Configurações salvas. Reinicie o daemon para aplicá-las."}

    settings = Settings.load(root, data_dir, verify_vault=False)
    profiles = []
    result = {}
    if page == "eccovox":
        config = McpConfiguration(root)
        catalog = config.eccovox()
        config.validate_eccovox(catalog)
        profiles = sorted(name for name, profile in catalog["profiles"].items() if profile["enabled"])
        result["catalog_revision"] = profile_catalog_revision(catalog)
        result["profiles"] = profiles
        result["staging"] = {}
        for channel in ("web", "telegram"):
            try:
                directory = staging_directory(settings.project, channel)
                result["staging"][channel] = {"path": str(directory), "profiles": [
                    name for name in profiles if missing_staging_access(catalog["profiles"][name], directory, channel)
                ]}
            except (ValueError, OSError, RuntimeError):
                result["staging"][channel] = {"error": "A pasta temporária do canal está indisponível."}
    result["forms"] = [_form(settings, page, block, profiles) for block in PAGES[page]]
    if page == "telegram":
        files = settings.telegram_files
        result["telegram"] = {
            "receiver_enabled": NotificationConfiguration(root).load()["telegram_receiver_enabled"],
            "vault_profile": settings.vault_profile, "token_entry": settings.token_entry,
            "totp_enabled": settings.totp_enabled,
            "receive_mib": min(TELEGRAM_DOWNLOAD_BYTES, files.max_attachment_bytes) / MIB,
            "send_mib": min(TELEGRAM_UPLOAD_BYTES, files.max_outbound_media_bytes, files.max_outbound_batch_bytes) / MIB,
            "photo_mib": files.outbound_limit("photo") / MIB,
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=("read", "save"))
    args = parser.parse_args()
    try:
        body = json.load(sys.stdin)
        if not isinstance(body, dict):
            raise ValueError("Dados inválidos.")
        response = {"ok": True, "data": execute(args.home, args.action, body)}
    except (InitialSetupError, MediaPolicyError, EccoVoxError) as error:
        response = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except ProfileCatalogConflict as error:
        response = {"ok": False, "error": {"code": "revision_conflict", "message": str(error)}}
    except (ValueError, OSError, TypeError, RuntimeError) as error:
        message = str(error) if type(error) is ValueError else "Não foi possível ler ou gravar a configuração do canal."
        response = {"ok": False, "error": {"code": "invalid_config", "message": message}}
    print(json.dumps(response, ensure_ascii=False))


if __name__ == "__main__":
    main()
