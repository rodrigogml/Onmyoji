"""Publicação de mensagens compostas na conversa Web ativa."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

from ..mcp.artifacts import authorized_file, reject_links, transfer_roots
from ..execution_gateway.response import MAX_BLOCKS, MEDIA, UNAVAILABLE, response_text
from ..execution_gateway.media_policy import MediaPolicyError, channel_audio, channel_files
from ..execution_gateway.web_attachments import WebAttachmentPreparationError, stage_web_attachment, web_execution_staging
from .attachments import MAX_RETAINED_ATTACHMENTS, RASTER_FORMATS, WebAttachmentFiles, migrate_web_attachments
from .repository import MAX_ACTIVITY, MAX_PAGE, WebConversationError, _search_key, _validate_text


MAX_MESSAGE_BYTES = 64 * 1024
MAX_DELIVERIES = 50
FILE_KINDS = ("file", "image", "audio", "voice")
REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _record_text_update(db, inbox, identifier, text, at):
    text = text.strip()
    if not text:
        return
    db.execute("""INSERT INTO web_activity(inbox_id,sequence,item_id,text,updated_at,kind)
        SELECT ?,COALESCE(MAX(sequence),0)+1,?,?,?,'commentary' FROM web_activity WHERE inbox_id=?
        ON CONFLICT(inbox_id,item_id) DO NOTHING""", (inbox, "outbound:" + identifier, text[:MAX_ACTIVITY], at, inbox))


def migrate_web_work_log(db):
    """Move atualizações textuais intermediárias ao log, preservando recibos e finais."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(web_messages)")}
    if "log_only" not in columns:
        db.execute("ALTER TABLE web_messages ADD COLUMN log_only INTEGER NOT NULL DEFAULT 0 CHECK(log_only IN (0,1))")
    rows = db.execute("""SELECT id,inbox_id,blocks,created_at FROM web_messages
        WHERE role='assistant' AND intermediate=1 AND blocks IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM json_each(blocks) WHERE json_extract(value,'$.type')!='text')
        ORDER BY sequence""").fetchall()
    for identifier, inbox, blocks, at in rows:
        text = "\n\n".join(block["text"] for block in json.loads(blocks)).strip()
        db.execute("UPDATE web_messages SET log_only=1 WHERE id=?", (identifier,))
        _record_text_update(db, inbox, identifier, text, at)


def migrate_web_outbound(db):
    db.execute("""CREATE TABLE IF NOT EXISTS web_tool_predecessors(
        gateway_id TEXT NOT NULL REFERENCES conversations(chat_id),
        thread_id TEXT NOT NULL, PRIMARY KEY(gateway_id,thread_id))""")
    if "blocks" in {row[1] for row in db.execute("PRAGMA table_info(web_messages)")}:
        return
    # Recria a tabela dependente antes de remover a antiga, com FKs habilitadas.
    db.execute("""CREATE TABLE web_messages_v19(
        conversation_id TEXT NOT NULL REFERENCES web_conversations(id),
        sequence INTEGER NOT NULL, id TEXT NOT NULL UNIQUE,
        inbox_id TEXT NOT NULL REFERENCES inbox_items(id),
        role TEXT NOT NULL CHECK(role IN ('user','assistant')),
        client_message_id TEXT, payload_hash TEXT, text TEXT NOT NULL,
        state TEXT NOT NULL, failure_code TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        text_search TEXT NOT NULL DEFAULT '', voice_state TEXT CHECK(
            voice_state IS NULL OR (role='user' AND voice_state='requested') OR
            (role='assistant' AND voice_state IN ('pending','ready','unavailable'))),
        inherited_thread_id TEXT, inherited_turn_id TEXT,
        blocks TEXT, delivery_key TEXT, delivery_hash TEXT,
        intermediate INTEGER NOT NULL DEFAULT 0 CHECK(intermediate IN (0,1)),
        PRIMARY KEY(conversation_id,sequence), UNIQUE(conversation_id,client_message_id),
        UNIQUE(inbox_id,delivery_key),
        CHECK((role='user' AND client_message_id IS NOT NULL AND payload_hash IS NOT NULL AND intermediate=0)
           OR (role='assistant' AND client_message_id IS NULL AND payload_hash IS NULL))
    )""")
    columns = ("conversation_id,sequence,id,inbox_id,role,client_message_id,payload_hash,text,state,"
               "failure_code,created_at,updated_at,text_search,voice_state,inherited_thread_id,inherited_turn_id")
    db.execute(f"INSERT INTO web_messages_v19({columns}) SELECT {columns} FROM web_messages")
    # O backup do Gateway cobre os dois históricos. Esta cópia é só de metadados, sem tocar nos blobs.
    db.execute("CREATE TEMP TABLE web_attachments_v19 AS SELECT * FROM web_attachments")
    db.execute("DROP TABLE web_attachments")
    db.execute("DROP TABLE web_messages")
    db.execute("ALTER TABLE web_messages_v19 RENAME TO web_messages")
    migrate_web_attachments(db)
    db.execute("INSERT INTO web_attachments SELECT * FROM web_attachments_v19")
    db.execute("DROP TABLE web_attachments_v19")
    db.execute("CREATE UNIQUE INDEX web_single_terminal_message ON web_messages(inbox_id,role) WHERE intermediate=0")
    db.execute("CREATE INDEX web_voice_pending ON web_messages(created_at,id) WHERE voice_state='pending'")


def recent_conversation_items(web, gateway_id):
    """Leva contexto visível e limitado à thread que passa a oferecer publicação Web."""
    with web.store.lock:
        rows = web.db.execute("""SELECT m.role,substr(m.text,1,8000) FROM web_messages m
            JOIN web_conversations w ON w.id=m.conversation_id
            LEFT JOIN web_specialist_sessions s ON s.gateway_id=w.gateway_id
            WHERE w.gateway_id=? AND m.sequence>COALESCE(s.context_floor,0) AND m.log_only=0
            AND m.state IN ('completed','failed') AND m.text<>''
            ORDER BY m.sequence DESC LIMIT 40""", (gateway_id,)).fetchall()
    result, remaining = [], 60000
    for role, text in rows:
        remaining -= len(text.encode("utf-8"))
        if remaining < 0:
            break
        result.append({"type": "message", "role": role,
                       "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}]})
    return list(reversed(result))


def _object(properties, *required):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def web_outbound_tools(*, history=False):
    string = {"type": "string"}
    label = {"type": "string", "maxLength": 240}
    definition = {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,64}$"}
    sources = {key: string for key in ("file_name", "file_path", "attachment_id")}
    file_block = _object({"type": {"enum": list(FILE_KINDS)}, **sources, "caption": label}, "type")
    file_block["oneOf"] = [{"required": [key]} for key in sources]
    table = _object({"type": {"const": "table"}, "caption": label,
                     "columns": {"type": "array", "items": label, "minItems": 1, "maxItems": 20},
                     "rows": {"type": "array", "maxItems": 100, "items": {
                         "type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 1000}}}},
                    "type", "columns", "rows")
    blocks = {"type": "array", "minItems": 1, "maxItems": MAX_BLOCKS, "items": {"oneOf": [
        _object({"type": {"const": "text"}, "text": {"type": "string", "maxLength": 16000}}, "type", "text"),
        file_block, table, _object({"type": {"const": "sticker"}, "sticker_id": label}, "type", "sticker_id"),
    ]}}
    operations = [
        ("list_attachments", "Lista os anexos retidos na conversa Web ativa, inclusive de turnos anteriores.",
         _object({"cursor": string, "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE}})),
        ("materialize_attachment", "Abre um anexo pelo ID da conversa Web ativa e devolve um caminho local válido no turno atual.",
         _object({"attachment_id": definition}, "attachment_id")),
        ("get_capabilities", "Consulta os formatos e limites de envio da conversa Web ativa.", _object({})),
        ("get_outbox", "Reserva a pasta deste turno para salvar arquivos a enviar.", _object({})),
        ("list_stickers", "Lista IDs e contextos das figurinhas disponíveis na Web.", _object({})),
        ("send", "Publica blocos na ordem dada. Envios somente de texto são atualizações no Log do Trabalho; use complete_with_delivery para confirmar o último como resposta final. Reutilize request_id somente para repetir o mesmo envio.",
         _object({"request_id": definition, "blocks": blocks}, "request_id", "blocks")),
        ("get_delivery", "Consulta a publicação anterior pela mesma request_id.", _object({"request_id": definition}, "request_id")),
        ("complete_with_delivery", "Conclui com o último envio confirmado como resposta final. Use no fim do trabalho.",
         _object({"request_id": definition}, "request_id")),
    ]
    if history:
        number = {"type": "integer", "minimum": 0}
        operations.append(("read_history", "Recupera falas públicas anteriores, em ordem cronológica. "
                           "Use next_before como before para voltar no histórico. Leia um trecho com message_id ou "
                           "sequence, continuando com offset igual ao next_offset recebido.",
                           _object({"limit": {"type": "integer", "minimum": 1, "maximum": 40},
                                    "before": number, "sequence": number, "offset": number, "message_id": definition})))
    return [{"type": "namespace", "name": "web_gateway", "description": "Anexos e publicação na conversa Web ativa.",
             "tools": [{"type": "function", "name": name, "description": description, "inputSchema": schema}
                       for name, description, schema in operations]}]


def _error(code, message):
    return WebConversationError(code, message)


def _validate_blocks(blocks):
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_BLOCKS:
        raise _error("invalid_blocks", f"Informe entre 1 e {MAX_BLOCKS} blocos.")
    for block in blocks:
        if not isinstance(block, dict) or not isinstance(block.get("type"), str):
            raise _error("invalid_blocks", "Bloco inválido.")
        kind = block["type"]
        keys = block.keys() - {"type"}
        if kind == "text" and keys == {"text"}:
            _validate_text(block["text"], 16000, "Texto")
        elif kind == "table" and {"columns", "rows"} <= keys <= {"columns", "rows", "caption"}:
            columns, rows = block["columns"], block["rows"]
            if (not isinstance(columns, list) or not 1 <= len(columns) <= 20
                    or not isinstance(rows, list) or len(rows) > 100):
                raise _error("invalid_table", "Tabela fora dos limites de linhas ou colunas.")
            for title in columns:
                _validate_text(title, 240, "Coluna")
            for row in rows:
                if not isinstance(row, list) or len(row) != len(columns):
                    raise _error("invalid_table", "Cada linha deve ter uma célula por coluna.")
                for cell in row:
                    if cell != "":
                        _validate_text(cell, 1000, "Célula")
        elif kind in FILE_KINDS:
            sources = keys & {"file_name", "file_path", "attachment_id"}
            if len(sources) != 1 or keys - sources - {"caption"}:
                raise _error("invalid_source", "Informe exatamente uma origem para o arquivo.")
            _validate_text(block[next(iter(sources))], 4096, "Origem")
        elif kind == "sticker" and keys == {"sticker_id"}:
            _validate_text(block["sticker_id"], 64, "Figurinha")
        else:
            raise _error("invalid_blocks", "Tipo ou campos do bloco inválidos.")
        if "caption" in block and block["caption"] != "":
            _validate_text(block["caption"], 240, "Legenda")
    encoded = json.dumps(blocks, sort_keys=True, ensure_ascii=False).encode()
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise _error("message_too_large", "A composição ultrapassa o limite de texto.")
    return hashlib.sha256(encoded).hexdigest()


def _active_row(web, active):
    row = web.db.execute("""SELECT w.id,w.owner,e.silent_completion FROM execution_turns e
        JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web'
        JOIN web_conversations w ON w.gateway_id=e.conversation_id AND w.gateway_id=i.chat_id
        JOIN conversations c ON c.chat_id=w.gateway_id
        WHERE e.execution_id=? AND i.id=? AND e.conversation_id=?
          AND e.generation=? AND c.generation=e.generation AND i.generation=e.generation
          AND e.state='active' AND e.user_cancelled=0 AND w.archived=0
          AND e.process_epoch=? AND e.thread_id=? AND e.turn_id=?""",
        (active.execution_id, active.inbox_id, active.conversation_id, active.generation,
         active.process_epoch, active.thread_id, active.turn_id)).fetchone()
    if row is None or active.cancel_requested or active.suppressed or active.completed.is_set():
        raise _error("turn_closed", "A conversa ou o turno já foi encerrado.")
    return row


def _receipt(web, active, key, fingerprint=None):
    row = web.db.execute("""SELECT id,sequence,delivery_hash FROM web_messages
        WHERE inbox_id=? AND delivery_key=?""", (active.inbox_id, key)).fetchone()
    if row is None:
        return None
    if fingerprint is not None and row[2] != fingerprint:
        raise _error("delivery_conflict", "Esta chave já publicou um conteúdo diferente.")
    return {"status": "published", "message_id": row[0], "sequence": row[1]}


def _outbox(gateway, active):
    directory = web_execution_staging(gateway.settings.project, active.execution_id,
                                      goal=getattr(active, "staging_goal", None)) / "outbox"
    reject_links(directory)
    gateway.store.retain(str(directory.parent), active.execution_id)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    reject_links(directory)
    return directory


def _stickers(gateway):
    for sticker in gateway._stickers().stickers:
        if sticker.path.suffix.lower() in {".webp", ".webm"}:
            yield sticker, sticker.path
        elif sticker.path.suffix.lower() == ".tgs":
            preview = sticker.path.with_suffix(".webp")
            if preview.is_file() and not preview.is_symlink():
                yield sticker, preview


def _copy_file(files, path, maximum):
    reject_links(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > maximum:
        raise _error("invalid_source", "Arquivo inválido ou acima do limite.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        def signature(info):
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink, info.st_mode)

        reject_links(path)
        if signature(os.fstat(source.fileno())) != signature(before) or signature(path.lstat()) != signature(before):
            raise _error("invalid_source", "O arquivo mudou antes da leitura.")
        prepared = files.prepare(source, before.st_size, path.name)
        try:
            reject_links(path)
            if source.read(1) or signature(os.fstat(source.fileno())) != signature(before) or signature(path.lstat()) != signature(before):
                raise _error("invalid_source", "O arquivo mudou durante a leitura.")
        except BaseException:
            files.remove(prepared.id, str(prepared.path))
            raise
        return prepared


def _prepare(gateway, active, files, owner, conversation, block, maximum):
    kind = block["type"]
    if kind == "sticker":
        for sticker, path in _stickers(gateway):
            if sticker.identifier == block["sticker_id"]:
                return _copy_file(files, path, maximum), sticker.context
        raise _error("sticker_unavailable", "Figurinha sem representação Web disponível.")
    if "attachment_id" in block:
        metadata = gateway.store.web.attachments.get(owner, conversation, block["attachment_id"])
        if metadata["size"] > maximum:
            raise _error("message_too_large", "O anexo excede o limite de envio.")
        with files.open(metadata) as stream:
            return files.prepare(stream, metadata["size"], metadata["name"]), None
    if "file_name" in block:
        name = block["file_name"]
        if Path(name).name != name or name in {".", ".."} or any(char in name for char in "/\\:"):
            raise _error("invalid_source", "Informe apenas o nome do arquivo do outbox.")
        path = _outbox(gateway, active) / name
    else:
        roots = transfer_roots(gateway.settings.root)
        project_workspace = getattr(active, "workspace", None) if getattr(active, "web_context", {}).get("web_project") else None
        value = Path(block["file_path"])
        if project_workspace is not None:
            roots.append(str(project_workspace))
            if not value.is_absolute() and not value.drive:
                value = project_workspace / value
        path = authorized_file(str(value), roots, maximum)
        workspace = gateway.settings.project.resolve()
        project_file = project_workspace is not None and path.is_relative_to(project_workspace)
        if (path.is_relative_to(gateway.settings.root.resolve()) and not project_file) or any(
            path.is_relative_to(workspace / ".onmyoji" / channel) for channel in ("web", "telegram")
        ):
            raise _error("invalid_source", "Selecione um arquivo de trabalho ou utilize o ID de anexo da conversa.")
    return _copy_file(files, path, maximum), None


def _check_media(kind, mime):
    if kind == "image" and mime not in RASTER_FORMATS:
        raise _error("unsupported_media", "O arquivo não é uma imagem compatível.")
    if kind in {"audio", "voice"} and not mime.startswith("audio/"):
        raise _error("unsupported_media", "O arquivo não é um áudio compatível.")
    if kind == "sticker" and mime not in {"image/webp", "video/webm"}:
        raise _error("unsupported_media", "A representação da figurinha é inválida.")


def add_attachment(db, conversation, generation, message, position, attachment, now):
    db.execute("""INSERT INTO web_attachments(id,conversation_id,generation,name,size,media_type,
        storage_path,sha256,created_at,expires_at,message_id,position) VALUES (?,?,?,?,?,?,?,?,?,0,?,?)""",
        (attachment.id, conversation, generation, attachment.name, attachment.size, attachment.media_type,
         str(attachment.path), attachment.sha256, now, message, position))


@dataclass
class PreparedResponse:
    blocks: list[dict]
    files: dict
    quota: int

    def admit(self, db, conversation):
        count, size = db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0) FROM web_attachments
            WHERE conversation_id=?""", (conversation,)).fetchone()
        admitted = []
        for block in self.blocks:
            file = self.files.get(block.get("attachment_id"))
            if file is not None:
                if count >= MAX_RETAINED_ATTACHMENTS or size + file.size > self.quota:
                    admitted.append(_unavailable(block["id"], block.get("caption")))
                    continue
                count += 1
                size += file.size
            admitted.append(block)
        return admitted


def _unavailable(identifier, caption):
    return {"type": "notice", "id": identifier, "text": f"{caption} — {UNAVAILABLE}" if caption else UNAVAILABLE}


@contextmanager
def prepare_final_response(gateway, active, blocks):
    """Prepara cópias privadas e remove as que a transação final não adotar."""
    web, settings = gateway.store.web, gateway.settings
    policy, audio = channel_files(settings, "web"), channel_audio(settings, "web")
    files = WebAttachmentFiles(settings.root, settings.project)
    prepared = PreparedResponse([], {}, policy.max_retained_attachment_bytes)
    remaining = policy.max_outbound_batch_bytes
    with web.store.lock:
        destination = web.db.execute("""SELECT w.id,w.owner FROM web_conversations w
            JOIN conversations c ON c.chat_id=w.gateway_id
            WHERE w.gateway_id=? AND c.generation=? AND w.archived=0""",
            (active.conversation_id, active.generation)).fetchone()
    try:
        for block in blocks:
            kind = block["type"]
            identifier = secrets.token_urlsafe(18)
            if kind not in (*MEDIA, "sticker"):
                prepared.blocks.append({**block, "id": identifier})
                continue
            caption = block.get("caption")
            attachment = None
            try:
                if destination is None:
                    raise _error("turn_closed", "A conversa mudou durante a resposta.")
                if len(prepared.files) >= policy.max_outbound_media_per_turn:
                    raise _error("message_too_large", "A resposta excede a quantidade de anexos permitida.")
                if kind == "sticker":
                    source = block
                else:
                    key = {"outbox": "file_name", "workspace": "file_path", "attachment": "attachment_id"}[block["source"]]
                    source = {key: block["reference"], "type": kind}
                attachment, context = _prepare(gateway, active, files, destination[1], destination[0], source,
                                               min(remaining, policy.max_outbound_media_bytes))
                _check_media("image" if kind == "image_edit" else kind, attachment.media_type)
                if attachment.media_type.startswith("audio/"):
                    audio.validate_file(attachment.path, name=attachment.name, outbound=True)
                prepared.files[attachment.id] = attachment
                remaining -= attachment.size
            except (OSError, ValueError, WebConversationError):
                if attachment is not None:
                    files.remove(attachment.id, str(attachment.path))
                prepared.blocks.append(_unavailable(identifier, caption))
                continue
            prepared.blocks.append({"type": kind, "id": identifier, "attachment_id": attachment.id,
                                    "caption": caption or context or "", "name": attachment.name})
        yield prepared, response_text(prepared.blocks)
    finally:
        for attachment in prepared.files.values():
            with web.store.lock:
                attached = web.db.execute("SELECT 1 FROM web_attachments WHERE id=?", (attachment.id,)).fetchone()
            if not attached:
                files.remove(attachment.id, str(attachment.path))


def copy_composition(web, files, cleanup, owner, source, target, message, serialized, now):
    blocks = json.loads(serialized)
    position = 0
    for block in blocks:
        block.pop("answered", None)
        block.pop("accepted_changes", None)
        if "attachment_id" not in block:
            continue
        if files is None:
            raise _error("fork_unavailable", "Armazenamento de mídia indisponível para a ramificação.")
        metadata = web.attachments.get(owner, source, block["attachment_id"])
        try:
            with files.open(metadata) as stream:
                attachment = files.prepare(stream, metadata["size"], metadata["name"])
        except OSError as error:
            raise _error("fork_unavailable", "Não foi possível copiar um anexo da resposta.") from error
        cleanup.callback(files.remove, attachment.id, str(attachment.path))
        add_attachment(web.db, target, 0, message, position, attachment, now)
        block["attachment_id"] = attachment.id
        position += 1
    if blocks:
        web.db.execute("UPDATE web_messages SET blocks=? WHERE id=?", (json.dumps(blocks, ensure_ascii=False), message))


def _publish(gateway, active, key, blocks):
    web, settings = gateway.store.web, gateway.settings
    policy, audio = channel_files(settings, "web"), channel_audio(settings, "web")
    fingerprint = _validate_blocks(blocks)
    with web.store.lock:
        conversation, owner, closed = _active_row(web, active)
        existing = _receipt(web, active, key, fingerprint)
    if existing:
        return existing
    if closed:
        raise _error("turn_closed", "O turno já solicitou conclusão com mídia.")
    files = WebAttachmentFiles(settings.root, settings.project)
    prepared, public, searchable = [], [], []
    remaining = policy.max_outbound_batch_bytes
    try:
        for block in blocks:
            kind = block["type"]
            if kind == "text":
                searchable.append(block["text"])
            elif kind == "table":
                searchable.extend([*block["columns"], *(cell for row in block["rows"] for cell in row)])
            if kind in {"text", "table"}:
                public.append(block)
                continue
            if len(prepared) >= policy.max_outbound_media_per_turn:
                raise _error("message_too_large", "A resposta excede a quantidade de anexos permitida.")
            attachment, context = _prepare(gateway, active, files, owner, conversation, block,
                                           min(remaining, policy.max_outbound_media_bytes))
            prepared.append(attachment)
            _check_media(kind, attachment.media_type)
            if attachment.media_type.startswith("audio/"):
                audio.validate_file(attachment.path, name=attachment.name, outbound=True)
            remaining -= attachment.size
            searchable.append(block.get("caption") or context or attachment.name)
            public.append({"type": kind, "attachment_id": attachment.id,
                           "caption": block.get("caption") or context or ""})
        with web._write():
            conversation, _, closed = _active_row(web, active)
            existing = _receipt(web, active, key, fingerprint)
            if existing:
                return existing
            if closed:
                raise _error("turn_closed", "O turno já solicitou conclusão com mídia.")
            count = web.db.execute("SELECT COUNT(*) FROM web_messages WHERE inbox_id=? AND delivery_key IS NOT NULL",
                                   (active.inbox_id,)).fetchone()[0]
            if count >= MAX_DELIVERIES:
                raise _error("delivery_quota", "Limite de entregas do turno atingido.")
            used_count, used_bytes = web.db.execute("""SELECT COUNT(*),COALESCE(SUM(size),0)
                FROM web_attachments WHERE conversation_id=?""", (conversation,)).fetchone()
            if (used_count + len(prepared) > MAX_RETAINED_ATTACHMENTS or
                    used_bytes + sum(file.size for file in prepared) > policy.max_retained_attachment_bytes):
                raise _error("attachment_quota_exceeded", "Limite de arquivos da conversa atingido.")
            identifier, sequence, now = secrets.token_urlsafe(18), web._sequence(conversation), time.time()
            preview = "\n".join(searchable)
            web.db.execute("""INSERT INTO web_messages(conversation_id,sequence,id,inbox_id,role,text,text_search,state,
                created_at,updated_at,blocks,intermediate,delivery_key,delivery_hash,log_only)
                VALUES (?,?,?,?,'assistant',?,?,'completed',?,?,?,1,?,?,?)""",
                (conversation, sequence, identifier, active.inbox_id, preview[:512], _search_key(preview), now,
                 now, json.dumps(public, ensure_ascii=False), key, fingerprint, all(block["type"] == "text" for block in public)))
            for position, attachment in enumerate(prepared):
                add_attachment(web.db, conversation, active.generation, identifier, position, attachment, now)
            web.db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
            if all(block["type"] == "text" for block in public):
                _record_text_update(web.db, active.inbox_id, identifier, "\n\n".join(searchable), now)
        prepared.clear()
        return {"status": "published", "message_id": identifier, "sequence": sequence}
    finally:
        for attachment in prepared:
            files.remove(attachment.id, str(attachment.path))


def handle_web_outbound(gateway, active, tool, arguments):
    try:
        if not isinstance(arguments, dict):
            raise _error("invalid_request", "Argumentos inválidos.")
        expected = {"send": {"request_id", "blocks"}, "get_delivery": {"request_id"},
                    "complete_with_delivery": {"request_id"}, "get_capabilities": set(),
                    "get_outbox": set(), "list_stickers": set(), "materialize_attachment": {"attachment_id"},
                    "list_attachments": set()}
        keys = arguments.keys() - {"cursor", "limit"} if tool == "list_attachments" else arguments.keys()
        if tool == "read_history":
            from .participant_history import read_history

            web = gateway.store.web
            with web.store.lock:
                _active_row(web, active)
                history = read_history(web, active, arguments)
            return {"contentItems": [{"type": "inputText", "text": json.dumps(history, ensure_ascii=False)}],
                    "success": True}
        if not isinstance(tool, str) or tool not in expected or keys != expected[tool]:
            raise _error("invalid_request", "Ferramenta ou argumentos inválidos.")
        key = arguments.get("request_id")
        if "request_id" in arguments and (not isinstance(key, str) or not REQUEST_ID.fullmatch(key)):
            raise _error("invalid_request", "Chave de envio inválida.")
        web, settings = gateway.store.web, gateway.settings
        with web.store.lock:
            conversation, owner, _ = _active_row(web, active)
            if tool == "list_attachments":
                result = web.attachments.catalog(owner, conversation, cursor=arguments.get("cursor"),
                                                 limit=arguments.get("limit", 30), execution=active.execution_id)
            elif tool == "materialize_attachment":
                attachment = web.attachments.get(owner, conversation, arguments["attachment_id"], execution=active.execution_id)
                directory = web_execution_staging(settings.project, active.execution_id, goal=active.staging_goal)
                gateway.store.retain(str(directory), active.execution_id)
                path, mime, _ = stage_web_attachment(settings.root, settings.project, active.execution_id,
                                                     attachment, goal=active.staging_goal, reopen=True)
                result = {"id": attachment["id"], "name": attachment["name"], "size": attachment["size"],
                          "mime_type": mime, "local_path": str(path)}
        if tool == "send":
            result = _publish(gateway, active, key, arguments["blocks"])
        elif tool == "get_delivery":
            with web.store.lock:
                result = _receipt(web, active, key) or {"status": "not_found"}
        elif tool == "complete_with_delivery":
            with web._write():
                _active_row(web, active)
                result = _receipt(web, active, key)
                latest = web.db.execute("""SELECT id FROM web_messages WHERE inbox_id=? AND intermediate=1
                    ORDER BY sequence DESC LIMIT 1""", (active.inbox_id,)).fetchone()
                if result is None or latest is None or result["message_id"] != latest[0]:
                    raise _error("not_found", "Indique a chave do último envio confirmado.")
                web.db.execute("UPDATE execution_turns SET silent_completion=1 WHERE execution_id=?", (active.execution_id,))
            active.silent_completion = True
            result["completion_requested"] = True
        elif tool == "get_capabilities":
            policy = channel_files(settings, "web")
            result = {"block_types": ["text", "table", *FILE_KINDS, "sticker"],
                      "max_blocks": MAX_BLOCKS, "max_text_bytes": MAX_MESSAGE_BYTES, "max_deliveries": MAX_DELIVERIES,
                      "max_file_bytes": policy.max_outbound_media_bytes, "max_files": policy.max_outbound_media_per_turn,
                      "max_batch_bytes": policy.max_outbound_batch_bytes, "image_types": list(RASTER_FORMATS),
                      "sticker_types": ["image/webp", "video/webm"]}
        elif tool == "get_outbox":
            result = {"outbox": str(_outbox(gateway, active))}
        elif tool == "list_stickers":
            result = {"stickers": [{"id": sticker.identifier, "context": sticker.context}
                                   for sticker, _path in _stickers(gateway)]}
    except WebConversationError as error:
        result = {"status": "rejected", "code": error.code, "message": str(error)}
    except WebAttachmentPreparationError as error:
        result = {"status": "rejected", "code": "attachment_unavailable", "message": str(error)}
    except MediaPolicyError as error:
        result = {"status": "rejected", "code": error.code, "message": str(error)}
    except (OSError, ValueError):
        result = {"status": "rejected", "code": "invalid_source", "message": "Não foi possível preparar o conteúdo informado."}
    return {"contentItems": [{"type": "inputText", "text": json.dumps(result, ensure_ascii=False)}],
            "success": result.get("status") != "rejected"}
