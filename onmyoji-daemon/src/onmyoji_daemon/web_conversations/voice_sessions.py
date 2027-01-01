"""Presença efêmera do cliente de voz. A autenticação continua sendo a do painel."""
from __future__ import annotations

import re
import secrets
from time import monotonic

from ..execution_gateway.media_policy import channel_audio, channel_files
from .audio import AUDIO_SUFFIXES
from .repository import WebConversationError


PATH = "/api/conversations/voice-session"
TTL_SECONDS = 90


class VoiceSessions:
    def __init__(self, gateway):
        self.gateway = gateway
        self._leases: dict[tuple[str, str], float] = {}

    def capabilities(self):
        settings = self.gateway.settings
        audio, files = channel_audio(settings, "web"), channel_files(settings, "web")
        extensions = audio.audio_in_extensions.split(",") if audio.audio_in_extensions else None
        formats = [mime for mime, suffix in AUDIO_SUFFIXES.items() if files.accepts("voz" + suffix)
                   and (extensions is None or suffix[1:] in extensions)]
        return {"ttl_seconds": TTL_SECONDS, "transcribe_voice": audio.transcribe_voice,
                "voice_replies": audio.voice_enabled, "audio_formats": formats}

    def _require_audio(self):
        options = self.capabilities()
        if not (options["voice_replies"] and options["transcribe_voice"] and options["audio_formats"]):
            raise WebConversationError("voice_unavailable", "Confira a transcrição e a síntese de voz do painel.")

    @staticmethod
    def _key(owner, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{24}", identifier):
            raise ValueError
        return owner, identifier

    def _require_active(self, key, now):
        if self._leases.get(key, 0) <= now:
            self._leases.pop(key, None)
            raise WebConversationError("voice_session_expired", "A sessão de voz não está ativa.")
        self._require_audio()

    def control(self, owner, fields):
        # Compartilha a trava da admissão. Depois de fechar, outra nota não entra na fila.
        with self.gateway.store.lock:
            now = monotonic()
            if fields == {"action": "open"}:
                self._require_audio()
                self._leases = {key: deadline for key, deadline in self._leases.items() if deadline > now}
                if sum(key[0] == owner for key in self._leases) >= 32:
                    raise WebConversationError("capacity_exceeded", "Há muitas sessões de voz abertas.")
                key = owner, secrets.token_urlsafe(18)
            elif fields.keys() == {"action", "voice_session"} and fields["action"] in ("heartbeat", "close"):
                key = self._key(owner, fields["voice_session"])
                if fields["action"] == "close":
                    self._leases.pop(key, None)
                    return {"closed": True}
                self._require_active(key, now)
            else:
                raise ValueError
            self._leases[key] = now + TTL_SECONDS
            return {"voice_session": key[1], "ttl_seconds": TTL_SECONDS}

    def admission(self, owner, identifier):
        key = self._key(owner, identifier)

        def check():
            with self.gateway.store.lock:
                self._require_active(key, monotonic())

        check()
        return check
