"""Entrega a síntese EccoVox ao histórico Web a partir das respostas finais persistidas."""
from __future__ import annotations

from io import BytesIO
import json
import secrets
import sqlite3
import threading
import time

from ..mcp.eccovox.service import EccoVoxService
from ..telegram_formatting import plain_text
from .attachments import MAX_RETAINED_ATTACHMENTS, PreparedAttachment, WebAttachmentFiles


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

    def _run(self):
        while not self.closed.is_set() and not self.gateway.stop_event.is_set():
            try:
                if self.process_next():
                    continue
            except sqlite3.Error:
                # A intenção já está gravada; o próximo ciclo poderá retomar.
                pass
            self.closed.wait(1)

    def process_next(self) -> bool:
        with self.web.store.lock:
            task = self.web.db.execute("""SELECT id,text FROM web_messages WHERE voice_state='pending'
                ORDER BY created_at,id LIMIT 1""").fetchone()
        if not task:
            return False
        message, text = task
        settings = self.gateway.settings
        files = WebAttachmentFiles(settings.root, settings.project)
        prepared = None
        try:
            if settings.voice_enabled:
                speech = plain_text(text).strip()
                excerpt = len(speech) > settings.voice_max_text
                audio = EccoVoxService(settings.root).speech_bytes(
                    settings.voice_profile, speech[:settings.voice_max_text], settings.voice_format,
                    voice=settings.voice_name or None, language=settings.voice_language or None, speed=settings.voice_speed)
                if 0 < len(audio) <= min(settings.max_attachment_bytes, settings.max_outbound_media_bytes):
                    name = ("Trecho da resposta" if excerpt else "Resposta") + "." + settings.voice_format
                    prepared = files.prepare(BytesIO(audio), len(audio), name)
        except (OSError, ValueError, RuntimeError):
            pass  # O texto final continua disponível quando a síntese falha.
        try:
            if not self.closed.is_set() and not self.gateway.stop_event.is_set():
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
                count, used = self.web.db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0) FROM web_attachments
                    WHERE conversation_id=?""", (conversation,)).fetchone()
                if count < MAX_RETAINED_ATTACHMENTS and used + audio.size <= self.gateway.settings.max_retained_attachment_bytes:
                    from .outbound import add_attachment

                    blocks = json.loads(serialized) if serialized is not None else None
                    position = sum("attachment_id" in block for block in blocks or [])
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
