"""Projeção ordenada da resposta por blocos para as mensagens do Telegram."""
from __future__ import annotations

from html import escape
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

from ..mcp.artifacts import authorized_file, reject_links, transfer_roots
from ..telegram_formatting import render_html, split_html
from .media_policy import channel_files, validate_telegram_media
from .response import MEDIA, UNAVAILABLE, block_text, interaction_text


_METHODS = {"file": ("sendDocument", "document"), "image": ("sendPhoto", "photo"),
            "audio": ("sendAudio", "audio"), "voice": ("sendVoice", "voice"), "sticker": ("sendSticker", "sticker")}
_QUESTION_CALLBACK = re.compile(r"rb:([A-Za-z0-9_-]{16,64}):([0-9]{1,2}):([0-9]{1,2})")
_QUESTION_SECONDS = 24 * 60 * 60


def _media_source(gateway, active, block, maximum):
    reference = block.get("reference")
    if block["type"] == "sticker":
        sticker = next((item for item in gateway._stickers().stickers if item.identifier == block["sticker_id"]), None)
        if sticker is None:
            raise ValueError("Figurinha indisponível.")
        return sticker.path
    if block["source"] == "outbox":
        if Path(reference).name != reference or reference in {".", ".."} or any(char in reference for char in "/\\:"):
            raise ValueError("Nome do arquivo inválido.")
        root = gateway._outbox(active.conversation_id, active.execution_id)
        return authorized_file(str(root / reference), [str(root)], maximum)
    if block["source"] == "workspace":
        return authorized_file(reference, transfer_roots(gateway.settings.root), maximum)
    match = next((value for value in gateway._attachment_rows(active.conversation_id) if value["id"] == reference), None)
    if match is None or match["size"] > maximum:
        raise ValueError("Anexo indisponível.")
    return gateway._stage_attachment(active.conversation_id, match, active)


def _snapshot(source: Path, outbox: Path, maximum: int) -> tuple[Path, int]:
    """Copia mídia por uma referência local estável para entrega e retomada."""
    reject_links(source)
    reject_links(outbox)
    initial = source.lstat()
    if not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1 or not 0 < initial.st_size <= maximum:
        raise ValueError("Arquivo incompatível com o limite de envio.")
    target = outbox / secrets.token_urlsafe(12)
    target.mkdir(mode=0o700)
    destination = target / source.name
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(source, flags), "rb") as incoming, destination.open("xb") as outgoing:
            def version(info):
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink, info.st_mode

            if version(os.fstat(incoming.fileno())) != version(initial):
                raise ValueError("Arquivo substituído antes da leitura.")
            remaining = initial.st_size
            while remaining:
                chunk = incoming.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Arquivo incompleto.")
                outgoing.write(chunk)
                remaining -= len(chunk)
            reject_links(source)
            if incoming.read(1) or version(os.fstat(incoming.fileno())) != version(initial) or version(source.lstat()) != version(initial):
                raise ValueError("Arquivo mudou durante a leitura.")
        return destination, initial.st_size
    except BaseException:
        destination.unlink(missing_ok=True)
        target.rmdir()
        raise


def telegram_parts(gateway, active, blocks):
    """Prepara mídia permitida e representa os demais blocos em texto."""
    parts = []
    policy = channel_files(gateway.settings, "telegram")
    remaining, count = policy.max_outbound_batch_bytes, 0
    for block in blocks:
        kind = block["type"]
        if kind not in (*MEDIA, "sticker"):
            text = block_text(block)
            if text:
                projected = {"text": text, "plain": kind != "markdown"}
                if (kind == "question" and block["options"] and not block["multiple"]
                        and active.source_trust == "OWNER" and gateway._conversation_kind(active.conversation_id) == "private"):
                    projected["question"] = block
                parts.append(projected)
            continue
        caption = block.get("caption", "")
        try:
            if (kind not in _METHODS or count >= policy.max_outbound_media_per_turn or not gateway.settings.agent_outbound_media
                    or active.source_trust not in {"OWNER", "AUTHORIZED_USER"}):
                raise ValueError("Mídia indisponível neste turno.")
            target = _METHODS[kind][1]
            maximum = min(remaining, policy.outbound_limit(target))
            source = _media_source(gateway, active, block, maximum)
            validate_telegram_media(gateway.settings, source, target)
            active.outbox = active.outbox or gateway._outbox(active.conversation_id, active.execution_id)
            gateway.store.retain(str(active.outbox), active.execution_id)
            path, size = _snapshot(source, active.outbox, maximum)
            remaining -= size
            count += 1
            parts.append({"media": kind, "path": str(path), "size": size, "caption": caption})
        except (OSError, RuntimeError, ValueError):
            parts.append({"text": f"{caption} — {UNAVAILABLE}" if caption else UNAVAILABLE, "plain": True})
    return parts


def deliver_telegram_parts(gateway, active, parts):
    """Confirma partes em ordem com as mesmas chaves durante a recuperação."""
    owner = gateway._owner(active)
    address, topic = active.chat_id, active.telegram_topic_values
    for index, part in enumerate(parts):
        key = f"{active.execution_id}:final:{active.final_item_id}:block:{index}"
        sent = []
        if "media" in part:
            path = Path(part["path"])
            kind = part["media"]
            method, field = _METHODS[kind]
            caption = escape(part["caption"], quote=False) if kind != "sticker" else ""

            def send():
                try:
                    reject_links(path)
                    info = path.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size != part["size"]:
                        raise ValueError("Mídia alterada.")
                except (OSError, ValueError):
                    return gateway.api.send(address, caption or UNAVAILABLE, parse_mode="HTML", **topic)
                return gateway.api.send_file(method, address, path, field, caption=caption, parse_mode="HTML", **topic)

            sent.append(gateway.deliveries.effect(owner, key, "final", active.final_item_id, part, send, part=index))
        else:
            formatted = escape(part["text"], quote=False) if part["plain"] else render_html(part["text"])
            chunks = split_html(formatted)
            for number, chunk in enumerate(chunks):
                values = {**topic, "parse_mode": "HTML"}
                if part.get("question") and number == len(chunks) - 1:
                    values["reply_markup"] = {"inline_keyboard": [[{"text": option["label"][:64],
                        "callback_data": f"rb:{active.execution_id}:{index}:{choice}"}]
                        for choice, option in enumerate(part["question"]["options"])]}
                fields = {"chat_id": address, "text": chunk, "values": values}
                sent.append(gateway.deliveries.effect(owner, f"{key}:{number}", "final", active.final_item_id, fields,
                    lambda chunk=chunk, values=values: gateway.api.send(address, chunk, **values), part=number))
        with gateway.database_lock, gateway.database:
            gateway.database.executemany("INSERT OR IGNORE INTO bot_messages VALUES (?,?,?,?)",
                ((active.conversation_id, active.generation, item["message_id"], time.time()) for item in sent))


def submit_telegram_choice(gateway, conversation: str, message_id, data: str) -> bool:
    """Vincula um botão de DM do owner à entrega original e enfileira a escolha uma vez."""
    match = _QUESTION_CALLBACK.fullmatch(data)
    if match is None or type(message_id) is not int:
        return False
    execution, block, choice = match[1], int(match[2]), int(match[3])
    with gateway.database_lock, gateway.database:
        generation = gateway._generation(conversation)
        row = gateway.database.execute("""SELECT e.terminal_parts,e.final_item_id,d.delivery_key,d.payload
            FROM execution_turns e JOIN gateway_deliveries d ON d.execution_id=e.execution_id
            WHERE e.execution_id=? AND e.conversation_id=? AND e.generation=? AND e.result='completed'
            AND e.completed_at>=? AND d.kind='final' AND d.state='sent' AND d.telegram_message_id=?""",
            (execution, conversation, generation, time.time() - _QUESTION_SECONDS, message_id)).fetchone()
        if row is None or not row[0] or not row[2].startswith(f"{execution}:final:{row[1]}:block:{block}:"):
            return False
        buttons = json.loads(row[3] or "{}").get("values", {}).get("reply_markup", {}).get("inline_keyboard", [])
        if not any(button.get("callback_data") == data for line in buttons for button in line):
            return False
        parts = json.loads(row[0])
        question = parts[block].get("question") if block < len(parts) else None
        if question is None or choice >= len(question["options"]):
            return False
        text = interaction_text(question, {"selected": [question["options"][choice]["id"]], "text": ""}, 0)
        queued = gateway.store._enqueue(conversation, generation, text, [],
            {"source_trust": "OWNER", "conversation_kind": "private", "has_text": True},
            source=f"telegram-response:{execution}:{block}", route="queue", limit=gateway.settings.max_pending_items)
    if queued is not None:
        gateway._wake_worker(conversation)
    return True
