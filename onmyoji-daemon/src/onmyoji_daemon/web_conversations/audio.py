"""Identifica áudio e vídeo WebM pelos cabeçalhos e trilhas, sem decodificar a mídia."""
from __future__ import annotations

from typing import BinaryIO, Iterator


AUDIO_SUFFIXES = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/aac": ".aac",
                  "audio/mpeg": ".mp3", "audio/wav": ".wav", "audio/flac": ".flac"}
_HEADER_LIMIT = 128 * 1024


def _mp4_audio(stream: BinaryIO, length: int) -> bool:
    """Localiza hdlr mesmo quando o moov vem depois de mdat, sem carregar os samples."""
    visited = 0
    handlers: list[bytes] = []

    path = (b"moov", b"trak", b"mdia", b"hdlr")

    def scan(start: int, end: int, depth: int) -> None:
        nonlocal visited
        while start + 8 <= end:
            visited += 1
            if visited > 4096:
                raise ValueError
            stream.seek(start)
            header = stream.read(16)
            size, kind = int.from_bytes(header[:4], "big"), header[4:8]
            extended = size == 1
            if extended:
                size = int.from_bytes(header[8:16], "big")
            elif size == 0:
                size = end - start
            content = start + (16 if extended else 8)
            finish = start + size
            if finish < content or finish > end:
                raise ValueError
            if kind == path[depth]:
                if kind == b"hdlr" and content + 12 <= finish:
                    stream.seek(content + 8)
                    handlers.append(stream.read(4))
                elif kind != b"hdlr":
                    scan(content, finish, depth + 1)
            if depth == 0 and kind == b"moov":
                return
            start = finish

    scan(0, length, 0)
    return b"soun" in handlers and b"vide" not in handlers


def _ebml_elements(data: bytes, start: int, end: int) -> Iterator[tuple[int, int, int]]:
    """Lê os VINTs do EBML inclusive segmentos de tamanho desconhecido de MediaRecorder."""
    while start < end:
        first = data[start]
        id_size = 9 - first.bit_length()
        length_at = start + id_size
        if id_size > 4 or length_at >= end or not data[length_at]:
            raise ValueError
        width = 9 - data[length_at].bit_length()
        content = length_at + width
        if content > end:
            raise ValueError
        identifier = int.from_bytes(data[start:length_at], "big")
        mask = (1 << (7 * width)) - 1
        count = int.from_bytes(data[length_at:content], "big") & mask
        finish = end if count == mask else min(content + count, end)
        yield identifier, content, finish
        start = finish


def webm_track_types(data: bytes) -> set[int]:
    elements = _ebml_elements(data, 0, len(data))
    header, start, end = next(elements)
    if header != 0x1A45DFA3 or not any(tag == 0x4282 and data[a:b] == b"webm" for tag, a, b in _ebml_elements(data, start, end)):
        return set()
    for tag, start, end in elements:
        if tag != 0x18538067:  # Segment
            continue
        for tag, a, b in _ebml_elements(data, start, end):
            if tag != 0x1654AE6B:  # Tracks
                continue
            tracks = []
            for child, x, y in _ebml_elements(data, a, b):
                if child == 0xAE:  # TrackEntry / TrackType
                    tracks.extend(data[i:j] for field, i, j in _ebml_elements(data, x, y) if field == 0x83 and j - i <= 8)
            return {int.from_bytes(track, "big") for track in tracks}
    return set()


def _ogg_audio(data: bytes) -> bool:
    offset, audio = 0, False
    while offset + 27 <= len(data) and data[offset:offset + 5] == b"OggS\x00":
        if not data[offset + 5] & 2:  # Cabeçalhos BOS precedem os pacotes de dados.
            break
        start = offset + 27 + data[offset + 26]
        if start > len(data) or not data.startswith((b"OpusHead", b"\x01vorbis", b"\x7fFLAC", b"Speex   "), start):
            return False
        audio = True
        offset = start + sum(data[offset + 27:start])
    return audio


def _wave_audio(stream: BinaryIO, size: int) -> bool:
    offset = 12
    for _ in range(256):
        if offset + 8 > size:
            break
        stream.seek(offset)
        chunk = stream.read(24)
        length = int.from_bytes(chunk[4:8], "little")
        if chunk[:4] == b"fmt ":
            return (length >= 16 and len(chunk) == 24 and int.from_bytes(chunk[8:10], "little") != 0
                    and int.from_bytes(chunk[10:12], "little") > 0 and int.from_bytes(chunk[12:16], "little") > 0)
        offset += 8 + length + (length % 2)
    return False


def playable_media_type(stream: BinaryIO, size: int, header: bytes) -> str | None:
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE" and _wave_audio(stream, size):
        return "audio/wav"
    if header.startswith(b"fLaC") and len(header) >= 8 and header[4] & 127 == 0 and header[5:8] == b"\x00\x00\x22":
        return "audio/flac"
    if header.startswith((b"OggS", b"\x1aE\xdf\xa3")):
        stream.seek(0)
        metadata = stream.read(min(size, _HEADER_LIMIT))
        try:
            if header.startswith(b"OggS") and _ogg_audio(metadata):
                return "audio/ogg"
            if header.startswith(b"\x1aE\xdf\xa3"):
                types = webm_track_types(metadata)
                if 2 in types and 1 not in types:
                    return "audio/webm"
                if types == {1}:
                    return "video/webm"
        except (ValueError, StopIteration):
            pass
    elif header[4:8] == b"ftyp":
        try:
            if _mp4_audio(stream, size):
                return "audio/mp4"
        except ValueError:
            pass
    else:
        if header.startswith(b"ID3") and len(header) >= 10 and header[3] in (2, 3, 4):
            tag_size = 0
            for byte in header[6:10]:
                if byte & 128:
                    return None
                tag_size = (tag_size << 7) | byte
            offset = 10 + tag_size
            if header[3] == 4 and header[5] & 16:
                offset += 10
            if offset >= size:
                return None
            stream.seek(offset)
            header = stream.read(7)
            size -= offset
        if len(header) >= 7 and header[0] == 255 and header[1] & 0xE0 == 0xE0:
            if header[1] & 0xF6 == 0xF0 and ((header[2] >> 2) & 15) < 13:
                frame_size = ((header[3] & 3) << 11) | (header[4] << 3) | (header[5] >> 5)
                if 7 <= frame_size <= size:
                    return "audio/aac"
            else:
                version, layer = (header[1] >> 3) & 3, (header[1] >> 1) & 3
                bitrate, sample_rate = header[2] >> 4, (header[2] >> 2) & 3
                if version != 1 and layer and bitrate not in (0, 15) and sample_rate != 3:
                    return "audio/mpeg"
    return None
