"""Diálogo de memória privado. Somente respostas vinculadas e comandos entram no assistente."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
import threading
import time

from ...execution_gateway.media_policy import TELEGRAM_DOWNLOAD_BYTES, channel_audio, channel_files


HEADER = "🧠 Memória · "
PENDING = {"queued", "processing"}
MODES = {"ensinar": "teach", "consultar": "search", "corrigir": "chat", "esquecer": "chat",
         "analisar": "review", "revisar": "review", "testar": "simulate"}
LABELS = {"create": "Criar", "revise": "Atualizar", "merge": "Unificar", "revoke": "Desativar",
          "restore": "Restaurar", "split": "Dividir", "change_scope": "Alterar escopo"}
EXPLICIT = re.compile(r"^(?:(?:por favor[, ]+|quero que (?:você )?)\s*)?(?:aprenda|memorize|"
                      r"guarde (?:na |em sua )memória|corrija (?:esta |a )memória)\b", re.I)


def _relayed(message):
    return any(message.get(k) for k in ("forward_origin", "forward_date", "via_bot", "sender_chat",
                                        "is_automatic_forward", "external_reply"))


def _blocks(text):
    # Margem para o cabeçalho e caracteres representados por dois elementos UTF-16.
    while len(text.encode("utf-16-le")) > 7800:
        end = min(len(text), 3900)
        while len(text[:end].encode("utf-16-le")) > 7800:
            end -= 100
        end = text.rfind("\n", 1, end) if "\n" in text[1:end] else end
        yield text[:end]
        text = text[end:].lstrip("\n")
    yield text


def _rule(rule):
    words = " · ".join(rule["keywords"])
    state = " (desativada)" if rule.get("active") is False else ""
    return f"{rule['applies_when']}{state}\n{rule['instruction']}\n{words}"


def _scope(item, project):
    return f"Projeto {project}" if item.get("scope") else "Global"


def _proposal(changes, project=""):
    lines = []
    for index, item in enumerate(changes, 1):
        lines.append(f"{index}. {LABELS[item['action']]} · {_scope(item, project)}")
        before = ([item["current"]] if item.get("current") else []) + item.get("source_rules", [])
        for rule in before:
            lines.append(f"Atual · {_scope(rule, project)} · versão {rule['version']}\n" + _rule(rule))
        if item["action"] != "revoke":
            for rule in item.get("parts") or [item]:
                lines.append("Proposta\n" + _rule(rule))
    return "\n\n".join(lines)


@dataclass(frozen=True)
class _Address:
    chat: str
    owner: int
    generation: int


class _Notice(Exception):
    """Mensagem pública que pode ser exibida sem dados de diagnóstico."""


class TelegramMemory:
    """Mantém somente vínculos e avisos no Gateway. O serviço compartilhado detém o diálogo."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.db = gateway.database
        self.lock = gateway.database_lock
        self.wake = threading.Event()
        with self.lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS telegram_memory_cards (
                bot INTEGER NOT NULL, chat TEXT NOT NULL, owner INTEGER NOT NULL, generation INTEGER NOT NULL,
                message INTEGER NOT NULL, token TEXT NOT NULL, session TEXT, revision INTEGER,
                actions TEXT NOT NULL, notify INTEGER NOT NULL, created REAL NOT NULL,
                PRIMARY KEY(bot,chat,message))""")
            self.db.execute("""CREATE INDEX IF NOT EXISTS telegram_memory_notify
                ON telegram_memory_cards(bot,created) WHERE notify=1""")

    def _current(self, address):
        g = self.gateway
        if (g.stop_event.is_set() or address.owner not in g.contacts.owners()
                or not re.fullmatch(rf"(?:{address.owner}|private:{address.owner}:[0-9]+)", address.chat)
                or not g.settings.app_server_enabled or not g.bot_id):
            return False
        with self.lock:
            queue = g.store.learning
            link = queue.binding(address.chat)
            return (link and link["generation"] == address.generation and queue.epoch()
                    and queue.effective(address.chat, "")["mode"] != "isolated")

    def is_reply(self, chat, reply):
        """O cartão pode vir sem texto. Cabeçalhos expirados também ficam fora da conversa normal."""
        bot = self.gateway.bot_id
        if not bot or not isinstance(reply, dict):
            return False
        if (reply.get("from") or {}).get("id") == bot and str(reply.get("text", "")).startswith(HEADER):
            return True
        with self.lock:
            return self.db.execute("SELECT 1 FROM telegram_memory_cards WHERE bot=? AND chat=? AND message=?",
                                   (bot, chat, reply.get("message_id"))).fetchone() is not None

    def _call(self, address, action, **fields):
        if not self._current(address) or address.chat in self.gateway.totp_sessions:
            raise _Notice("O assistente de memória está indisponível nesta conversa.")
        topic = address.chat.split(":")[-1] if address.chat.startswith("private:") else ""
        try:
            return self.gateway.learning.assistant.control(str(address.owner), dict(fields, action=action),
                                                            telegram_chat=address.chat, telegram_topic=topic)
        except ValueError as error:
            raise _Notice(str(error)) from error

    def _card(self, address, body, actions, session=None, *, notify=False, reply=None):
        """Vincula cada botão ao cartão exibido, sem aceitar parâmetros de decisão do cliente."""
        g = self.gateway
        token = secrets.token_urlsafe(12)
        buttons = [[{"text": label, "callback_data": f"mem:{token}:{index}"}]
                   for index, (label, _) in enumerate(actions)]
        target, values = g._telegram_address(address.chat)
        if reply:
            values["reply_parameters"] = {"message_id": reply}
        pages = list(_blocks(body))
        for index, part in enumerate(pages, 1):
            if not self._current(address):
                return
            last = index == len(pages)
            scope = "Global" if not session or not session["project"] else "Projeto " + session["project_name"][:64]
            heading = HEADER + scope + (f" · {index}/{len(pages)}" if len(pages) > 1 else "")
            if last and buttons:
                values["reply_markup"] = {"inline_keyboard": buttons}
            sent = g.api.send(target, heading + "\n\n" + part, protect_content=True,
                              link_preview_options={"is_disabled": True}, **values)
        identifier = session["id"] if session else None
        revision = session["revision"] if session else None
        with self.lock, self.db:
            if identifier:
                self.db.execute("""UPDATE telegram_memory_cards SET notify=0
                    WHERE bot=? AND chat=? AND session=? AND revision<=? AND notify=1""",
                                (g.bot_id, address.chat, identifier, revision))
            self.db.execute("INSERT INTO telegram_memory_cards VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (g.bot_id, address.chat, address.owner, address.generation, sent["message_id"], token,
                             identifier, revision, json.dumps([action for _, action in actions]), int(notify), time.time()))
        if notify:
            self.wake.set()

    def _lookup(self, address, message, token=None):
        with self.lock:
            row = self.db.execute("""SELECT session,revision,actions,token FROM telegram_memory_cards
                WHERE bot=? AND chat=? AND owner=? AND generation=? AND message=? AND created>?""",
                                  (self.gateway.bot_id, address.chat, address.owner, address.generation,
                                   message.get("message_id"), time.time() - 30 * 86400)).fetchone()
        if not row or (token is not None and not secrets.compare_digest(row[3], token)):
            raise _Notice("Controle expirado. Use /memoria para retomar o diálogo.")
        return row[0], row[1], json.loads(row[2])

    def _home(self, address, offset=0):
        listing = self._call(address, "list")
        recent = listing["sessions"]
        projects = {p["id"]: p["name"] for p in listing["projects"]}
        buttons = [("Ensinar", "teach"), ("Consultar", "search"), ("Revisar memórias", "review"),
                   ("Testar aplicação", "simulate"), ("Sugestões para revisar", "pending:0")]
        for key, name in projects.items():
            buttons.append(("Abrir no projeto · " + name[:42], "project:" + key))
        for item in recent[offset:offset + 5]:
            scope = projects[item["project"]][:18] + " · " if item["project"] in projects else ""
            buttons.append(("Retomar · " + scope + (item["title"] or "Conversa")[:32], "get:" + item["id"]))
        if offset:
            buttons.append(("‹ Anteriores", f"page:{offset - 5}"))
        if offset + 5 < len(recent):
            buttons.append(("Mais conversas ›", f"page:{offset + 5}"))
        self._card(address, "Responda a esta mensagem com texto ou áudio para conversar com a memória. "
                   "As mensagens soltas continuam na conversa principal.", buttons)

    def _pending(self, address, offset):
        page = self._call(address, "pending", offset=offset)
        buttons = []
        body = [f"Sugestões para revisar neste tópico · {page['total']}"]
        for index, item in enumerate(page["items"][:5], offset + 1):
            change = item["change"]
            body.append(f"{index}. {change['applies_when']}")
            if item.get("stale"):
                body.append("A versão mudou. Confira a regra no painel Web.")
            else:
                buttons.append((f"Revisar {index} · {LABELS[change['action']]}", f"proposal:{item['id']}:{item['revision']}"))
        if offset:
            buttons.append(("‹ Anteriores", f"pending:{offset - 5}"))
        if offset + 5 < page["total"]:
            buttons.append(("Mais sugestões ›", f"pending:{offset + 5}"))
        buttons.append(("Voltar", "page:0"))
        self._card(address, "\n\n".join(body), buttons)

    def _show(self, address, session):
        if session.get("deleted"):
            self.gateway._ephemeral(address.chat, "Diálogo excluído. As memórias salvas foram preservadas.")
            return
        status = session["status"]
        if status in PENDING:
            self._card(address, "Analisando seu pedido…", [("Cancelar análise", "cancel")], session, notify=True)
            return
        body = next((item["text"] for item in reversed(session["messages"]) if item["role"] == "assistant"), "")
        buttons = []
        if status == "failed":
            body = session.get("error") or "Não consegui concluir a análise."
            buttons.append(("Tentar novamente", "retry"))
        elif status == "cancelled":
            body = "Análise cancelada."
            buttons.append(("Tentar novamente", "retry"))
        elif status == "proposed":
            changes = session["changes"]
            body += f"\n\nRevisão {session['revision']}\n" + _proposal(changes, session["project_name"])
            buttons.extend([("Aprovar e salvar" if len(changes) == 1 else f"Aprovar as {len(changes)} alterações", "approve"),
                            ("Ajustar", "adjust"), ("Descartar proposta", "reject")])
        if session.get("can_undo"):
            buttons.append(("Desfazer última gravação", "undo"))
        if session["project"] and status == "ready":
            buttons.append(("Revisar projeto", "review:" + session["project"]))
            buttons.append(("Testar aplicação no projeto", "simulate:" + session["project"]))
        buttons.extend([("Outras conversas", "page:0"), ("Excluir diálogo", "remove")])
        self._card(address, (body + "\n\nResponda a esta mensagem para continuar.").strip(), buttons, session)

    def _dispatch(self, address, handler, *args):
        try:
            handler(address, *args)
        except _Notice as error:
            if address.generation == self.gateway._generation(address.chat):
                self.gateway._ephemeral(address.chat, str(error), 15)

    def open(self, chat, owner, generation):
        self._dispatch(_Address(chat, owner, generation), self._home)

    def pending(self, chat, owner, generation):
        self._dispatch(_Address(chat, owner, generation), self._pending, 0)

    def offer(self, chat, owner, message):
        """Uma sugestão na conversa comum só compartilha a orientação após clique do proprietário."""
        if not EXPLICIT.match((message.get("text") or "").strip()) or _relayed(message):
            return
        try:
            address = self._address(chat, owner)
            if not self._current(address):
                return
            with self.lock:
                if self.gateway.store.learning.effective(chat, "")["mode"] == "off":
                    return
            action = "offer:" + str(message["message_id"])
            self._card(address, "Usar esta orientação para preparar uma memória?",
                       [("Abrir agente de memória", action)], reply=message["message_id"])
        except Exception:
            self.gateway._diagnostic("memory.failed", reason="telegram_offer")

    def _address(self, chat, owner):
        generation = getattr(self.gateway._input_local, "generation", None)
        return _Address(chat, owner, self.gateway._generation(chat) if generation is None else generation)

    def message(self, chat, owner, message, *, command):
        self._dispatch(self._address(chat, owner), self._message, message, command)

    def callback(self, chat, owner, callback):
        self._dispatch(self._address(chat, owner), self._callback, callback)

    def _callback(self, address, callback):
        parts = callback["data"].split(":")
        if len(parts) != 3 or not re.fullmatch(r"[A-Za-z0-9_-]{16}", parts[1]) or not re.fullmatch("[0-9]{1,2}", parts[2]):
            return
        message = callback["message"]
        identifier, revision, allowed = self._lookup(address, message, parts[1])
        index = int(parts[2])
        if index >= len(allowed):
            return
        action, _, arg = allowed[index].partition(":")
        client_id = _id(callback["id"])
        if action == "page":
            self._home(address, int(arg))
            return
        if action == "pending":
            self._pending(address, int(arg))
            return
        if action == "get":
            session = self._call(address, "get", id=arg)
        elif action == "proposal":
            proposal, revision = arg.split(":")
            session = self._call(address, "open", proposal=proposal, proposal_revision=int(revision), client_id=client_id)
        elif action == "project":
            session = self._call(address, "open", project=arg, client_id=client_id)
        elif action == "offer":
            source = message.get("reply_to_message") or {}
            if str(source.get("message_id")) != arg or (source.get("from") or {}).get("id") != address.owner:
                raise _Notice("Mensagem indisponível. Use /memoria ensinar com sua orientação.")
            session = self._call(address, "open", mode="teach", client_id=client_id,
                                 text=self._context(address, source))
        elif action in MODES.values():
            session = self._call(address, "open", mode=action, project=arg, client_id=client_id)
        elif action in {"adjust", "remove"}:
            session = self._call(address, "get", id=identifier)
            if session["revision"] != revision:
                raise _Notice("A proposta mudou. Use /memoria para ver a última versão.")
            if action == "adjust":
                self._card(address, "Responda a esta mensagem com os ajustes desejados.", [], session)
            else:
                self._card(address, "Excluir este diálogo? As memórias salvas serão preservadas.",
                           [("Excluir diálogo", "delete"), ("Voltar", "get:" + identifier)], session)
            return
        else:
            session = self._call(address, action, id=identifier, revision=revision, client_id=client_id)
        self._show(address, session)

    def _context(self, address, source):
        """O conteúdo selecionado precisa ter origem elegível no próprio Gateway, inclusive após reativar."""
        g = self.gateway
        sender = (source.get("from") or {}).get("id")
        if (_relayed(source) or sender not in (address.owner, g.bot_id)
                or (source.get("chat") or {}).get("id") != address.owner
                or g._conversation_id(source["chat"], source) != address.chat
                or not source.get("text") or source["text"].startswith("/")):
            raise _Notice("Escolha uma mensagem de texto sua ou do assistente neste tópico.")
        with self.lock:
            params = (address.chat, address.generation, g.store.learning.epoch(), str(g.bot_id),
                      time.time() - 7 * 86400, source.get("message_id"))
            if sender == address.owner:
                found = self.db.execute("""SELECT 1 FROM learning_inputs q JOIN inbox_items i ON i.id=q.inbox
                    JOIN ingress_updates u ON u.source_key=i.source_key
                    WHERE q.chat=? AND q.generation=? AND q.epoch=? AND u.bot_scope=?
                    AND i.created_at>=? AND q.state<>'expired'
                    AND json_extract(u.payload,'$.message.message_id')=? AND i.text=? LIMIT 1""",
                                        (*params, source["text"].strip())).fetchone()
            else:
                found = self.db.execute("""SELECT 1 FROM learning_inputs q JOIN inbox_items i ON i.id=q.inbox
                    JOIN ingress_updates u ON u.source_key=i.source_key
                    JOIN gateway_deliveries d ON d.execution_id=q.execution AND d.conversation_id=q.chat
                    WHERE q.chat=? AND q.generation=? AND q.epoch=? AND u.bot_scope=?
                    AND i.created_at>=? AND q.state<>'expired'
                    AND d.telegram_message_id=? AND d.state='sent' AND d.kind='final' AND d.payload IS NOT NULL
                    LIMIT 1""", params).fetchone()
        if not found:
            raise _Notice("Esse trecho não está disponível para aprendizado. Escreva a orientação com /memoria ensinar.")
        return source["text"]

    def _message(self, address, message, command):
        if _relayed(message):
            raise _Notice("Escreva a orientação diretamente, sem encaminhar a mensagem.")
        if not self._current(address):
            raise _Notice("O assistente de memória está indisponível nesta conversa.")
        reply = message.get("reply_to_message")
        text = (message.get("text") or message.get("caption") or "").strip()
        mode, word = "chat", ""
        target = None
        fields = {"client_id": _id(f"{address.chat}:{message['message_id']}")}
        if command:
            text = text[len(text.split()[0]):].strip()
            word = text.split(maxsplit=1)[0].casefold() if text else ""
            if text.casefold() == "analisar" and not reply and not (message.get("voice") or message.get("audio")):
                queue = self.gateway.store.learning
                try:
                    with self.lock, self.db:
                        if not self._current(address):
                            return
                        queue.request(address.chat)
                except ValueError:
                    raise _Notice("Não há turnos disponíveis para análise. Confira o modo em /config.")
                self.gateway.learning.wake.set()
                self.gateway._ephemeral(address.chat, "Análise solicitada. Acompanhe em /config › Aprendizado e revise em /memoria › Sugestões para revisar.", 15)
                return
            if word in MODES:
                mode = MODES[word]
                if word not in {"corrigir", "esquecer"}:
                    text = text[len(word):].strip()
            if reply:
                fields["context_text"] = self._context(address, reply)
        else:
            target, revision, _ = self._lookup(address, reply)
            if target:
                fields.update(id=target, revision=revision)
        if message.get("voice") or message.get("audio"):
            text = (text + "\n" + self._transcribe(message)).strip()
            fields["voice"] = True
        if text:
            fields["text"] = text
        elif not command:
            raise _Notice("Responda com texto ou áudio.")
        elif not reply and mode == "chat" and not word:
            self._home(address)
            return
        if not target:
            fields["mode"] = mode
        self._show(address, self._call(address, "send" if target else "open", **fields))

    def _transcribe(self, message):
        g = self.gateway
        voice = bool(message.get("voice"))
        item = message["voice" if voice else "audio"]
        audio = channel_audio(g.settings, "telegram")
        files = channel_files(g.settings, "telegram")
        if not (audio.transcribe_voice if voice else audio.transcribe_audio):
            raise _Notice("A transcrição deste áudio está desativada no Telegram. Envie texto.")
        suffix = ".ogg" if voice else Path(item.get("file_name") or "audio.m4a").suffix.casefold()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) or (not voice and not files.accepts("audio" + suffix)):
            raise _Notice("Formato de áudio não aceito no Telegram.")
        maximum = min(TELEGRAM_DOWNLOAD_BYTES, files.max_attachment_bytes, files.max_batch_attachment_bytes,
                      audio.audio_in_bytes or TELEGRAM_DOWNLOAD_BYTES)
        if (item.get("file_size") or 0) > maximum:
            raise _Notice("O áudio ultrapassa o limite de recebimento.")
        root = g.settings.root.resolve() / "tmp"
        try:
            if root.resolve() != root:
                raise OSError
            root.mkdir(exist_ok=True)
            with TemporaryDirectory(prefix="memory-voice-", dir=root) as directory:
                path = Path(directory) / ("audio" + suffix)
                g.api.download(item["file_id"], path, maximum)
                audio.validate_file(path)
                transcript = g._transcribe_voice(path)
                if transcript:
                    return transcript
        except Exception:
            g._diagnostic("memory.failed", reason="audio_unavailable")
        raise _Notice("Não foi possível transcrever o áudio. Envie sua orientação em texto.")

    def deliver(self):
        """Retoma avisos após reinício. Uma falha na entrega não repete a operação de memória."""
        with self.lock:
            waiting = self.db.execute("""SELECT chat,owner,generation,session,token FROM telegram_memory_cards
                WHERE bot=? AND notify=1 ORDER BY created LIMIT 32""", (self.gateway.bot_id,)).fetchall()
        for chat, owner, generation, identifier, token in waiting:
            address = _Address(chat, owner, generation)
            if chat in self.gateway.totp_sessions:
                continue
            try:
                session = self._call(address, "get", id=identifier)
            except _Notice:
                session = None
            if session and session["status"] in PENDING:
                continue
            with self.lock, self.db:
                claimed = self.db.execute("UPDATE telegram_memory_cards SET notify=0 WHERE token=? AND notify=1",
                                          (token,)).rowcount
            if session and claimed:
                self._show(address, session)
        return bool(waiting)

    def watch(self):
        purge_at = 0
        while not self.gateway.stop_event.is_set():
            try:
                if time.monotonic() >= purge_at:
                    with self.lock, self.db:
                        self.db.execute("DELETE FROM telegram_memory_cards WHERE created<?", (time.time() - 30 * 86400,))
                    purge_at = time.monotonic() + 3600
                delay = 1 if self.deliver() else 60
            except Exception:
                self.gateway._diagnostic("memory.failed", reason="telegram_delivery")
                delay = 5
            self.wake.wait(delay)
            self.wake.clear()


def _id(value):
    return hashlib.sha256(str(value).encode()).hexdigest()
