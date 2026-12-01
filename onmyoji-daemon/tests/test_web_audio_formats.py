"""Tipos efetivos de áudio aceitos pelo canal Web e intervalos de reprodução."""
from io import BytesIO
import shutil
import subprocess
import wave

import pytest

from onmyoji_daemon.mcp.eccovox.service import EccoVoxService
from onmyoji_daemon.web_conversations.attachments import attachment_media_type
from onmyoji_daemon.web_conversations.service import _audio_range


def test_audio_detection_uses_content_and_ignores_incomplete_container_headers():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", ""))
        output.writeframes(bytes(256))
    data = buffer.getvalue()
    assert attachment_media_type(BytesIO(data), len(data)) == "audio/wav"
    for prefix in (b"", b"ID3", b"OggS", b"\x1aE\xdf\xa3", b"RIFF0000WAVE", b"\x00\x00\x00\x20ftyp"):
        assert attachment_media_type(BytesIO(prefix), len(prefix)) == "application/octet-stream"
    for prefix in (b"ID3", b"RIFF0000WAVE", b"\x1aE\xdf\xa3", b"\x00\x00\xff\xffftyp"):
        data = prefix + b"documento com nome de audio" * 10
        assert attachment_media_type(BytesIO(data), len(data)) == "application/octet-stream"


@pytest.mark.parametrize(("extension", "encoder", "expected"), [
    ("webm", "libopus", "audio/webm"), ("ogg", "libopus", "audio/ogg"), ("m4a", "aac", "audio/mp4"),
    ("aac", "aac", "audio/aac"), ("mp3", "libmp3lame", "audio/mpeg"), ("wav", "pcm_s16le", "audio/wav"),
    ("flac", "flac", "audio/flac"),
])
def test_audio_formats_from_encoder(tmp_path, extension, encoder, expected):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg não disponível para gerar amostras reais")
    path = tmp_path / f"amostra.{extension}"
    subprocess.run([ffmpeg, "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "sine=duration=0.1",
                    "-c:a", encoder, str(path)], check=True, timeout=15)
    with path.open("rb") as stream:
        assert attachment_media_type(stream, path.stat().st_size) == expected


@pytest.mark.parametrize(("extension", "video", "audio"), [("webm", "libvpx", "libopus"), ("mp4", "mpeg4", "aac")])
def test_multiplexed_video_stays_a_document(tmp_path, extension, video, audio):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg não disponível para gerar vídeo com trilha sonora")
    path = tmp_path / f"video.{extension}"
    subprocess.run([ffmpeg, "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "color=size=16x16:duration=0.1",
                    "-f", "lavfi", "-i", "sine=duration=0.1", "-c:v", video, "-c:a", audio, str(path)],
                   check=True, timeout=15)
    with path.open("rb") as stream:
        assert attachment_media_type(stream, path.stat().st_size) == "application/octet-stream"


def test_audio_ranges_and_suffixes():
    assert _audio_range(["bytes=0-1"], 5) == (0, 1)
    assert _audio_range(["bytes=1-"], 5) == (1, 4)
    assert _audio_range(["bytes=-2"], 5) == (3, 4)
    assert _audio_range(["bytes=0-20"], 5) == (0, 4)
    assert _audio_range(["bytes=-20"], 5) == (0, 4)
    for values in (["bytes=6-"], ["bytes=2-1"], ["bytes=-0"], ["bytes=-"], ["bytes=0-2,3-4"], ["bytes=0-", "bytes=0-"]):
        with pytest.raises(ValueError):
            _audio_range(values, 5)
    with pytest.raises(ValueError):
        _audio_range(["bytes=0-"], 0)


def test_recorded_webm_uses_audio_content_type_for_eccovox(tmp_path):
    path = tmp_path / "input.webm"
    path.write_bytes(b"sample")
    body, _ = EccoVoxService._multipart(path, {})
    assert b"Content-Type: audio/webm\r\n" in body
