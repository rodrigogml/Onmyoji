"""Reúne trechos de fala do rádio em um único anexo, com um único player."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from io import BytesIO
from itertools import islice
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import wave

from ..execution_gateway.media_policy import AudioPolicy
from ..mcp.eccovox.service import EccoVoxService
from .attachments import _directory


# Um limite de caracteres muito pequeno não deve monopolizar a fila de voz.
_MAX_SEGMENTS = 8


def _segments(speech: str, limit: int) -> Iterator[str]:
    """Prefere fim de frase, depois espaços e só divide uma palavra maior que o limite."""
    while len(speech) > limit:
        end = max(speech.rfind(mark, limit // 2, limit + 1) for mark in (". ", "! ", "? ", "\n"))
        if end >= 0:
            stop = end + 1
        else:
            space = speech.rfind(" ", 1, limit + 1)
            stop = space if space > 0 else limit
        yield speech[:stop].strip()
        speech = speech[stop:].lstrip()
    yield speech


def _join_wave(chunks: list[bytes]) -> bytes:
    output = BytesIO()
    with wave.open(output, "wb") as target:
        for index, chunk in enumerate(chunks):
            with wave.open(BytesIO(chunk), "rb") as source:
                params = source.getparams()
                if index == 0:
                    target.setparams(params)
                elif params[:3] != target.getparams()[:3]:
                    raise ValueError("Parâmetros de áudio incompatíveis.")
                frames = source.readframes(params.nframes)
                if not frames or len(frames) != params.nframes * params.sampwidth * params.nchannels:
                    raise ValueError("Trecho de áudio incompleto.")
                target.writeframesraw(frames)
    return output.getvalue()


def _join_compressed(root: Path, converter: str, media_format: str, chunks: list[bytes], maximum: int) -> bytes:
    """Gera um cabeçalho com duração e índice únicos para permitir avanço no player."""
    staging = _directory(root.resolve() / "tmp" / "web-ui")
    with TemporaryDirectory(prefix="voice-", dir=staging) as directory:
        work = Path(directory)
        command = [converter, "-nostdin", "-v", "error", "-xerror"]
        for index, chunk in enumerate(chunks):
            source = work / f"{index}.{media_format}"
            source.write_bytes(chunk)
            command.extend(("-protocol_whitelist", "file", "-f", media_format, "-i", source.name))
        result = work / f"output.{media_format}"
        inputs = "".join(f"[{index}:a:0]" for index in range(len(chunks)))
        command.extend(("-filter_complex", f"{inputs}concat=n={len(chunks)}:v=0:a=1",
                        "-map_metadata", "-1", "-fs", str(maximum + 1), result.name))
        subprocess.run(command, cwd=work, check=True, timeout=30, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not 0 < result.stat().st_size <= maximum:
            raise ValueError("A narração excedeu o limite de áudio.")
        return result.read_bytes()


def synthesize(service: EccoVoxService, voice: AudioPolicy, speech: str, *, radio: bool,
               maximum: int, stopped: Callable[[], bool]) -> tuple[bytes, bool]:
    """Retorna áudio e indicador de trecho. Propaga falhas de síntese do primeiro segmento."""
    def render(text: str) -> bytes:
        return service.speech_bytes(
            voice.voice_profile, text, voice.voice_format,
            voice=voice.voice_name or None, language=voice.voice_language or None, speed=voice.voice_speed)

    if voice.voice_max_text < 1 or not speech or not speech.strip():
        raise ValueError("Texto ou limite de caracteres inválido.")
    parts = list(islice(_segments(speech.strip(), voice.voice_max_text), _MAX_SEGMENTS + 1 if radio else 2))
    first = render(parts[0])
    if len(parts) == 1 or not radio or len(parts) > _MAX_SEGMENTS or not 0 < len(first) < maximum:
        return first, len(parts) > 1
    converter = shutil.which("ffmpeg") if voice.voice_format in {"mp3", "flac"} else None
    if voice.voice_format != "wav" and not converter:
        return first, True
    chunks, used = [first], len(first)
    try:
        for part in parts[1:]:
            if stopped():
                return first, True
            chunk = render(part)
            used += len(chunk)
            if not chunk or used > maximum:
                return first, True
            chunks.append(chunk)
        if converter:
            return _join_compressed(service.root, converter, voice.voice_format, chunks, maximum), False
        return _join_wave(chunks), False
    except (OSError, ValueError, RuntimeError, EOFError, wave.Error, subprocess.SubprocessError):
        return first, True
