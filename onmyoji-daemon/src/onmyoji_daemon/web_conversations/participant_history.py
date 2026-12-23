"""Histórico público que pode atravessar uma troca de participante na Web."""
from __future__ import annotations

import json

from .repository import WebConversationError

MAX_BYTES = 60000
MAX_ROWS = 40
MAX_CHARS = 8000


def scope(db, gateway_id):
    row = db.execute("""SELECT COALESCE(s.context_floor,0), COALESCE(MAX(m.sequence),0)
        FROM web_conversations w LEFT JOIN web_specialist_sessions s ON s.gateway_id=w.gateway_id
        LEFT JOIN web_messages m ON m.conversation_id=w.id WHERE w.gateway_id=? GROUP BY w.id""",
        (gateway_id,)).fetchone()
    if not row:
        raise WebConversationError("not_found", "A conversa não existe.")
    return row


def _messages(db, chat, floor, before, limit, *, origin=None, offset=0, sequence=None, after=0, queued=()):
    # A sequência do pedido pode ser anterior à resposta do turno que o precedeu na fila.
    rows = db.execute("""SELECT m.sequence,m.id,m.role,m.text,m.blocks,r.author,i.turn_context,m.inbox_id,
            (SELECT group_concat(a.id) FROM web_attachments a WHERE a.message_id=m.id)
        FROM web_conversations w JOIN web_messages m ON m.conversation_id=w.id
        JOIN conversations c ON c.chat_id=w.gateway_id
        JOIN inbox_items i ON i.id=m.inbox_id AND i.generation=c.generation
        LEFT JOIN web_specialist_replies r ON r.message_id=m.id
        WHERE w.gateway_id=:chat AND m.state='completed' AND m.log_only=0
        AND m.sequence>:floor AND m.sequence<:before AND (:seq IS NULL OR m.sequence=:seq)
        AND (m.sequence>:after OR m.sequence IN (SELECT value FROM json_each(:queued)))
        ORDER BY CASE WHEN :origin IS NOT NULL AND m.inbox_id=(
            SELECT inbox_id FROM web_messages WHERE id=:origin AND conversation_id=w.id
            AND sequence>:floor AND sequence<:before) THEN 0 ELSE 1 END,m.sequence DESC LIMIT :limit""",
        dict(chat=chat, floor=floor, before=before, origin=origin, seq=sequence, limit=limit + 1,
             after=after, queued=json.dumps(list(queued)))).fetchall()
    messages = []
    remaining = MAX_BYTES
    for seq, identifier, role, text, blocks, author, context, inbox, files in rows[:limit]:
        participant = json.loads(author) if author else json.loads(context or "{}").get("specialist")
        item = {"sequence": seq, "id": identifier, "role": role}
        if participant:
            item["author" if role == "assistant" else "to"] = {
                key: participant[key] for key in ("specialist_id", "work_id", "name", "specialist_project_id")
                if key in participant}
        elif role == "assistant":
            item["author"] = "Shikigami"
        if files:
            item["attachment_ids"] = files.split(",")
        if blocks:
            # Só a projeção de entrega. Metadados operacionais e caminhos ficam na execução.
            for block in json.loads(blocks):
                if isinstance(block, dict) and block.get("type") != "text":
                    text += "\n" + json.dumps({key: block[key] for key in (
                        "type", "caption", "columns", "rows", "attachment_id", "question", "options")
                        if key in block}, ensure_ascii=False)
        item["text"] = text[offset:offset + MAX_CHARS]
        if offset + MAX_CHARS < len(text):
            item["next_offset"] = offset + MAX_CHARS
        size = len(json.dumps(item, ensure_ascii=False).encode()) + 128
        if size > remaining:
            if messages:
                break
            # Escapes JSON podem exceder o orçamento mesmo no primeiro registro.
            item["text"] = item["text"][:2000]
            item["next_offset"] = offset + len(item["text"])
        remaining -= size
        messages.append(item)
    messages.sort(key=lambda x: x["sequence"])
    return messages, len(rows) > len(messages)


def transfer(web, chat, *, origin=None, after=0, queued=()):
    """Monta o recorte da nova sessão. O pedido em execução ainda não está concluído."""
    with web.store.lock:
        floor, last = scope(web.db, chat)
        messages, more = _messages(web.db, chat, floor, last + 1, MAX_ROWS, origin=origin,
                                   after=after, queued=queued)
    result = []
    for item in messages:
        role = item["role"]
        if more and not result:
            item["history_notice"] = "Histórico parcial. Consulte web_gateway.read_history para recuperar os originais."
        result.append({"type": "message", "role": role, "content": [{
            "type": "input_text" if role == "user" else "output_text",
            "text": json.dumps(item, ensure_ascii=False)}]})
    return result


def read_history(web, active, args):
    """Consulta restrita ao intervalo público anterior ao início desta execução."""
    message_id = args.get("message_id")
    if (args.keys() - {"before", "limit", "sequence", "offset", "message_id"}
            or "message_id" in args and (not isinstance(message_id, str) or not 16 <= len(message_id) <= 64
                                         or "sequence" in args or "before" in args)
            or any(type(value) is not int or not 0 <= value < 2**53 for key, value in args.items() if key != "message_id")
            or not 1 <= args.get("limit", 10) <= MAX_ROWS
            or "offset" in args and "sequence" not in args and not message_id):
        raise WebConversationError("invalid_request", "Intervalo de histórico inválido.")
    chat = active.conversation_id
    floor, last = scope(web.db, chat)
    cutoff = active.web_context.get("history_ceiling")
    if cutoff is None:
        raise WebConversationError("turn_closed", "Histórico indisponível para esta execução.")
    before = min(cutoff, last) + 1
    sequence = args.get("sequence")
    if message_id:
        row = web.db.execute("""SELECT m.sequence FROM web_messages m JOIN web_conversations w ON w.id=m.conversation_id
            WHERE w.gateway_id=? AND m.id=?""", (chat, message_id)).fetchone()
        sequence = row[0] if row else 0
    messages, more = _messages(web.db, chat, floor, min(before, args.get("before", before)),
                               args.get("limit", 10), offset=args.get("offset", 0), sequence=sequence)
    return {"messages": messages, "next_before": messages[0]["sequence"] if more and messages else None}
