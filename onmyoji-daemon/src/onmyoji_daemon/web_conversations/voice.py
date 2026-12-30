"""Entrega a síntese EccoVox ao histórico Web a partir das respostas finais persistidas."""
from __future__ import annotations

from dataclasses import replace
from io import BytesIO
import json
import secrets
import sqlite3
import threading
import time

from ..execution_gateway.media_policy import channel_audio, channel_files
from ..mcp.configuration import McpConfiguration
from ..mcp.eccovox.service import EccoVoxService
from .attachments import MAX_RETAINED_ATTACHMENTS, PreparedAttachment, WebAttachmentFiles
from .narration import prepare_narration
from .repository import WebConversationError
from .voice_segments import synthesize


class WebVoiceReplies:
    """Retoma a síntese pendente após reinício e publica no máximo um áudio por resposta."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.web = gateway.store.web
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._run, name="web-voice-replies", daemon=True)

    def close(self):
        self.closed.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=2)

    def _stopped(self):
        return self.closed.is_set() or self.gateway.stop_event.is_set()

    def _run(self):
        while not self._stopped():
            try:
                if self.process_next():
                    continue
            except sqlite3.Error:
                # A intenção já está gravada; o próximo ciclo poderá retomar.
                pass
            self.closed.wait(1)

    def request(self, owner: str, conversation: str, message: str) -> dict:
        with self.web._write():
            self.web._owned(owner, conversation)
            target = self.web.db.execute("""SELECT m.voice_state FROM web_messages m
                JOIN web_conversations w ON w.id=m.conversation_id
                JOIN inbox_items i ON i.id=m.inbox_id AND i.chat_id=w.gateway_id AND i.origin='web'
                WHERE m.conversation_id=? AND m.id=? AND m.role='assistant' AND m.state='completed'
                AND m.intermediate=0 AND m.log_only=0""", (conversation, message)).fetchone()
            if target is None:
                raise WebConversationError("not_found", "Resposta não encontrada.")
            if target[0] not in {"ready", "pending"}:
                if not channel_audio(self.gateway.settings, "web").voice_enabled:
                    raise WebConversationError("voice_unavailable", "Habilite a síntese em Áudio das conversas Web.")
                self.web.db.execute("UPDATE web_messages SET voice_state='pending',updated_at=? WHERE id=?",
                                    (time.time(), message))
            return self.web._message(conversation, message)

    def process_next(self) -> bool:
        with self.web.store.lock:
            task = self.web.db.execute("""SELECT id,text,blocks,radio_reply FROM web_messages WHERE voice_state='pending'
                ORDER BY created_at,id LIMIT 1""").fetchone()
        if not task:
            return False
        message, text, serialized, radio = task
        settings = self.gateway.settings
        policy, voice = channel_files(settings, "web"), channel_audio(settings, "web")
        files = WebAttachmentFiles(settings.root, settings.project)
        prepared = None
        try:
            if voice.voice_enabled:
                if radio:
                    defaults = McpConfiguration(settings.root).eccovox().get("defaults")
                    limit = defaults.get("max_text_characters") if isinstance(defaults, dict) else None
                    if type(limit) is int and 0 < limit < voice.voice_max_text:
                        voice = replace(voice, voice_max_text=limit)
                blocks = json.loads(serialized) if serialized else None
                speech = prepare_narration(self.gateway, voice, text, blocks, radio=radio)
                if not speech or self._stopped():
                    if not self._stopped():
                        self._finish(message, None)
                    return True
                maximum = min(policy.max_outbound_media_bytes, policy.max_outbound_batch_bytes)
                if voice.audio_out_bytes:
                    maximum = min(maximum, voice.audio_out_bytes)
                audio, excerpt = synthesize(EccoVoxService(settings.root), voice, speech,
                                            radio=radio, maximum=maximum, stopped=self._stopped)
                if not self._stopped() and 0 < len(audio) <= maximum:
                    name = ("Trecho da resposta" if excerpt else "Resposta") + "." + voice.voice_format
                    candidate = files.prepare(BytesIO(audio), len(audio), name)
                    try:
                        voice.validate_file(candidate.path, name=candidate.name, outbound=True)
                    except (OSError, ValueError):
                        files.remove(candidate.id, str(candidate.path))
                    else:
                        prepared = candidate
        except (OSError, ValueError, RuntimeError):
            pass  # O texto final continua disponível quando a síntese falha.
        try:
            if not self._stopped():
                if self._finish(message, prepared):
                    prepared = None  # A conversa agora é proprietária dos bytes.
        finally:
            if prepared is not None:
                files.remove(prepared.id, str(prepared.path))
        return True

    def _finish(self, message: str, audio: PreparedAttachment | None) -> bool:
        """Valida a resposta ainda existente, as cotas e o vínculo da execução na mesma transação."""
        with self.web._write():
            target = self.web.db.execute("""SELECT m.conversation_id,i.generation,m.blocks FROM web_messages m
                JOIN inbox_items i ON i.id=m.inbox_id JOIN web_conversations w ON w.id=m.conversation_id
                WHERE m.id=? AND m.voice_state='pending' AND m.role='assistant' AND i.origin='web'
                AND i.chat_id=w.gateway_id""", (message,)).fetchone()
            if target is None:
                return False
            conversation, generation, serialized = target
            attached = False
            now = time.time()
            if audio is not None and audio.media_type.startswith("audio/"):
                policy = channel_files(self.gateway.settings, "web")
                count, used = self.web.db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0) FROM web_attachments
                    WHERE conversation_id=?""", (conversation,)).fetchone()
                position, sent = self.web.db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0) FROM web_attachments
                    WHERE message_id=?""", (message,)).fetchone()
                if (count < MAX_RETAINED_ATTACHMENTS and used + audio.size <= policy.max_retained_attachment_bytes
                        and position < policy.max_outbound_media_per_turn and sent + audio.size <= policy.max_outbound_batch_bytes):
                    from .outbound import add_attachment

                    blocks = json.loads(serialized) if serialized is not None else None
                    add_attachment(self.web.db, conversation, generation, message, position, audio, now)
                    if blocks is not None:
                        blocks.append({"type": "voice", "id": secrets.token_urlsafe(18), "attachment_id": audio.id,
                                       "caption": "", "name": audio.name})
                        self.web.db.execute("UPDATE web_messages SET blocks=? WHERE id=?",
                                            (json.dumps(blocks, ensure_ascii=False), message))
                    attached = True
            self.web.db.execute("UPDATE web_messages SET voice_state=?,updated_at=? WHERE id=?",
                                ("ready" if attached else "unavailable", now, message))
            return attached
