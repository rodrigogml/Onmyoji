"""Operações administrativas das políticas de mídia da instância."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sys

from ..agent_notification.configuration import NotificationConfiguration
from ..config_publication import write_instance_text
from ..mcp.configuration import McpConfiguration, McpConfigurationError
from ..setup_initial import InitialSetupError, initial_installation_lock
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
        "code": "c?digo", "mermaid": "diagramas Mermaid", "question": "perguntas e op??es",
        "html": "HTML", "svg": "SVG", "file": "arquivos", "audio": "áudios", "voice": "mensagens de voz",
        "miniapp": "MiniApps", "sticker": "figurinhas",
    }.items()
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


def _parse(block: str, fields: dict, previous: dict, profiles: list[str]) -> dict:
    schema = _fields(block)
    if fields.keys() - schema.keys():
        raise ValueError("O formulário contém campos desconhecidos.")
    result = {}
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
        result[key] = value
    if block.endswith("_files"):
        for single, batch in (("max_attachment_bytes", "max_batch_attachment_bytes"),
                              ("max_outbound_media_bytes", "max_outbound_batch_bytes")):
            if not result[single] <= result[batch] <= result["max_retained_attachment_bytes"]:
                raise ValueError("O tamanho por arquivo deve caber no total e o total deve caber na cota da conversa.")
    if block.endswith("_audio"):
        if result["voice_enabled"] and not result["voice_profile"]:
            raise ValueError("Selecione um perfil EccoVox para habilitar as respostas sintetizadas.")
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


def _form(settings: Settings, block: str, profiles: list[str]) -> dict:
    values = _values(settings, block)
    fields = []
    for key, (label, kind, *bounds) in _fields(block).items():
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


def execute(root: Path, action: str, body: dict) -> dict:
    page = body.get("page")
    pages = {"anexos": ("web_files",), "audio": ("web_audio",),
             "telegram": ("telegram_options", "telegram_files", "telegram_audio")}
    if page not in pages:
        raise ValueError("Página de configuração inválida.")
    profiles, ecco_max = [], None
    if page != "anexos":
        try:
            ecco = McpConfiguration(root).eccovox()
            profiles = sorted(name for name, item in ecco["profiles"].items() if item.get("enabled") is True)
            ecco_max = ecco["defaults"].get("max_audio_bytes")
        except McpConfigurationError:
            pass
    data_dir = root / "state" / "daemon"
    if action == "save":
        block = body.get("block")
        if block not in pages[page] or not isinstance(body.get("fields"), dict):
            raise ValueError("Formulário de configuração inválido.")
        with initial_installation_lock(root, filename="gateway-media.lock"):
            document = read_policy(root)
            current = Settings.load(root, data_dir, verify_vault=False, media_document=document)
            if body.get("revision") != _revision(current, block):
                raise MediaPolicyError("revision_conflict", "A configuração mudou. Reabra a página antes de salvar.")
            changes = _parse(block, body["fields"], _values(current, block), profiles)
            if block == "telegram_options" and changes["agent_outbound_media"] and current.sandbox == "read-only":
                raise ValueError("Use um sandbox com permissão de escrita para o agente enviar mídia no Telegram.")
            if changes == _values(current, block):
                return {"message": "As configurações já estão com esses valores."}
            document[block] = changes
            write_instance_text(root, policy_path(root), json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        return {"message": "Configurações salvas. Reinicie o daemon para aplicá-las."}

    settings = Settings.load(root, data_dir, verify_vault=False)
    result = {"forms": [_form(settings, block, profiles) for block in pages[page]]}
    if page != "anexos":
        voice = settings.web_audio if page == "audio" else settings.telegram_audio
        result["eccovox_mib"] = ecco_max / MIB if voice.voice_profile in profiles and type(ecco_max) is int else None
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
    except (InitialSetupError, MediaPolicyError) as error:
        response = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except (ValueError, OSError, TypeError) as error:
        message = str(error) if type(error) is ValueError else "Não foi possível ler ou gravar a configuração do canal."
        response = {"ok": False, "error": {"code": "invalid_config", "message": message}}
    print(json.dumps(response, ensure_ascii=False))


if __name__ == "__main__":
    main()
