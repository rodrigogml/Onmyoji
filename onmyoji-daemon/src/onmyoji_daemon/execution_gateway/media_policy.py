"""Políticas de transferência e processamento de mídia por canal."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import shutil
import subprocess


MIB = 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 50
TELEGRAM_DOWNLOAD_BYTES = 20 * MIB
TELEGRAM_UPLOAD_BYTES = 50 * MIB
TELEGRAM_PHOTO_BYTES = 10 * MIB
_AUDIO_DEMUXERS = "aac,flac,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,mp3,ogg,wav"
_TELEGRAM_OPTIONS = {"poll_timeout", "agent_outbound_media", "default_share_thoughts", "default_delete_thoughts"}


@dataclass(frozen=True)
class AttachmentPolicy:
    max_attachment_bytes: int = 20 * MIB
    max_batch_attachment_bytes: int = 50 * MIB
    max_retained_attachment_bytes: int = 250 * MIB
    max_outbound_media_bytes: int = 20 * MIB
    max_outbound_batch_bytes: int = 50 * MIB
    max_outbound_media_per_turn: int = 3
    max_inbound_count: int = 10
    extensions: str = ""

    def accepts(self, name: str) -> bool:
        return not self.extensions or Path(name).suffix.casefold().lstrip(".") in self.extensions.split(",")

    def outbound_limit(self, kind: str) -> int:
        return min(self.max_outbound_media_bytes, self.max_outbound_batch_bytes,
                   TELEGRAM_PHOTO_BYTES if kind == "photo" else TELEGRAM_UPLOAD_BYTES)


@dataclass(frozen=True)
class AudioPolicy:
    voice_enabled: bool = False
    voice_profile: str = ""
    voice_language: str = ""
    voice_name: str = ""
    voice_speed: float = 1.0
    voice_format: str = "mp3"
    voice_max_text: int = 3500
    narration_table: str = "summary"
    narration_grid: str = "summary"
    narration_chart: str = "summary"
    narration_image: str = "mention"
    narration_code: str = "mention"
    narration_mermaid: str = "summary"
    narration_question: str = "detail"
    narration_html: str = "mention"
    narration_svg: str = "mention"
    narration_file: str = "mention"
    narration_audio: str = "mention"
    narration_voice: str = "mention"
    narration_miniapp: str = "mention"
    narration_sticker: str = "omit"
    voice_auto_off_minutes: int = 15
    voice_fallback_to_text: bool = True
    transcribe_voice: bool = True
    transcribe_audio: bool = True
    audio_in_bytes: int = 0
    audio_out_bytes: int = 0
    audio_in_seconds: int = 0
    audio_out_seconds: int = 0
    audio_in_extensions: str = ""
    audio_out_extensions: str = ""

    def validate_file(self, path: Path, *, name: str | None = None, outbound: bool = False) -> None:
        """Aplica a cota de áudio e, quando habilitada, mede a duração localmente."""
        maximum = self.audio_out_bytes if outbound else self.audio_in_bytes
        seconds = self.audio_out_seconds if outbound else self.audio_in_seconds
        extensions = self.audio_out_extensions if outbound else self.audio_in_extensions
        if extensions and Path(name or path.name).suffix.casefold().lstrip(".") not in extensions.split(","):
            raise MediaPolicyError("audio_format", "A extensão do áudio não é aceita neste canal.")
        if maximum and path.stat().st_size > maximum:
            raise MediaPolicyError("audio_too_large", "O áudio ultrapassa o limite de tamanho do canal.")
        if seconds and not _duration_allowed(path, seconds):
            raise MediaPolicyError("audio_duration", "O áudio ultrapassa o limite de duração ou não pôde ser medido.")


class MediaPolicyError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _duration_allowed(path: Path, maximum: int) -> bool:
    probe = shutil.which("ffprobe")
    if probe is None:
        return False
    try:
        source = ["-protocol_whitelist", "file", "-format_whitelist", _AUDIO_DEMUXERS, "-i", str(path.resolve())]
        result = subprocess.run(
            [probe, "-v", "error", *source, "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1"],
            capture_output=True, check=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.stdout.strip() not in {b"N/A", b""}:
            return 0 < float(result.stdout.strip()) <= maximum
        # MediaRecorder pode gravar WebM sem a duração no cabeçalho.
        converter = shutil.which("ffmpeg")
        if converter is None:
            return False
        result = subprocess.run(
            [converter, "-nostdin", "-v", "error", *source, "-map", "0:a:0", "-t", str(maximum + 1),
             "-c:a", "copy", "-f", "null", "-", "-progress", "pipe:1"],
            capture_output=True, check=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        measured = re.findall(rb"(?m)^out_time_us=(\d+)\s*$", result.stdout)
        return bool(measured and 0 < int(measured[-1]) <= maximum * 1_000_000)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def channel_files(settings, channel: str) -> AttachmentPolicy:
    configured = getattr(settings, f"{channel}_files", None)
    if configured is not None:
        return configured
    base = AttachmentPolicy()
    fields = {key: getattr(settings, key, getattr(base, key)) for key in
              ("max_attachment_bytes", "max_batch_attachment_bytes", "max_retained_attachment_bytes",
               "max_outbound_media_bytes", "max_outbound_media_per_turn")}
    outbound = fields["max_outbound_media_bytes"]
    if channel == "web":
        fields["max_outbound_media_bytes"] = min(fields["max_attachment_bytes"], outbound)
        fields["max_outbound_batch_bytes"] = fields["max_batch_attachment_bytes"]
        fields["max_outbound_media_per_turn"] = 20
    else:
        fields["max_outbound_batch_bytes"] = outbound
    return replace(base, **fields)


def channel_audio(settings, channel: str) -> AudioPolicy:
    configured = getattr(settings, f"{channel}_audio", None)
    if configured is not None:
        return configured
    base = AudioPolicy(transcribe_audio=channel == "web")
    return replace(base, **{key: getattr(settings, key, getattr(base, key)) for key in AudioPolicy.__dataclass_fields__
                            if key.startswith("voice_")})


def policy_path(root: Path) -> Path:
    return root / "configs" / "daemon" / "services" / "gateway" / "media.json"


def read_policy(root: Path) -> dict:
    try:
        value = json.loads(policy_path(root).read_bytes())
    except FileNotFoundError:
        return {}
    schemas = {"web_files": AttachmentPolicy().__dict__, "telegram_files": AttachmentPolicy().__dict__,
               "web_audio": AudioPolicy().__dict__, "telegram_audio": AudioPolicy().__dict__,
               "telegram_options": dict.fromkeys(_TELEGRAM_OPTIONS, False) | {"poll_timeout": 30}}
    if not isinstance(value, dict) or value.keys() - schemas.keys():
        raise ValueError("Configuração de anexos e áudio inválida.")
    for block, fields in value.items():
        if (not isinstance(fields, dict) or fields.keys() - schemas[block].keys()
                or any(type(item) is not type(schemas[block][key]) for key, item in fields.items())):
            raise ValueError("Configuração de anexos e áudio inválida.")
    return value


def with_channel_policies(settings, document: dict):
    """Estende os valores legados sem modificar o TOML de credenciais."""
    blocks = {}
    for channel in ("web", "telegram"):
        files = channel_files(settings, channel)
        audio = channel_audio(settings, channel)
        blocks[f"{channel}_files"] = replace(files, **document.get(f"{channel}_files", {}))
        blocks[f"{channel}_audio"] = replace(audio, **document.get(f"{channel}_audio", {}))
    telegram = blocks["telegram_files"]
    voice = blocks["telegram_audio"]
    return replace(settings, **blocks, **document.get("telegram_options", {}),
                   **{key: getattr(telegram, key) for key in ("max_attachment_bytes", "max_batch_attachment_bytes",
                       "max_retained_attachment_bytes", "max_outbound_media_bytes", "max_outbound_media_per_turn")},
                   **{key: getattr(voice, key) for key in AudioPolicy.__dataclass_fields__ if key.startswith("voice_")})


def normalized_extensions(value: str) -> str:
    entries = [item.strip().casefold().lstrip(".") for item in value.split(",")]
    if value and any(not re.fullmatch(r"[a-z0-9]{1,16}", item) for item in entries):
        raise ValueError("Informe extensões separadas por vírgula, como pdf, xml, zip.")
    return ",".join(dict.fromkeys(entries))


def validate_telegram_media(settings, path: Path, kind: str) -> None:
    """Valida o arquivo antes de registrar o efeito de envio ao Telegram."""
    if path.stat().st_size > channel_files(settings, "telegram").outbound_limit(kind):
        raise MediaPolicyError("media_too_large", "O arquivo ultrapassa o limite de envio do Telegram.")
    if kind in {"audio", "voice"}:
        channel_audio(settings, "telegram").validate_file(path, outbound=True)
