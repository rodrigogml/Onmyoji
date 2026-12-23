"""Consulta MCP vinculada a uma conversa pelo Gateway, sem escopo fornecido pelo modelo."""
from __future__ import annotations

from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
import secrets

from ..codex import CodexMcpRegistration, DEFAULT_TOOLS_APPROVAL_MODE
from .service import MemoryError, MemoryService


TOOL_PATH = "/internal/memory/read"
READS = ("memory.get_instruction", "memory.list_instructions", "memory.search_instructions")


def remote_call(name, arguments):
    try:
        capability = os.environ["ONMYOJI_MEMORY_SESSION"]
        port = int(os.environ["ONMYOJI_MEMORY_PORT"])
        if not capability or capability == "isolated" or name not in READS or not 1 <= port <= 65535:
            raise ValueError
        channel = HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            channel.request("POST", TOOL_PATH, json.dumps({"tool": name, "arguments": arguments}).encode("utf-8"),
                            {"Authorization": "Bearer " + capability, "Content-Type": "application/json"})
            response = channel.getresponse()
            if response.status != 200:
                raise ValueError
            return json.loads(response.read(2 * 1024 * 1024))
        finally:
            channel.close()
    except (KeyError, ValueError, OSError, HTTPException) as error:
        raise MemoryError("A memória está indisponível para esta conversa.") from error


class Sessions:
    def __init__(self, gateway):
        self.gateway = gateway
        self.queue = gateway.store.learning
        self.port = None
        self.tokens = {}
        self.grants = {}

    def prepare(self, chat, generation, *, allowed=True):
        """Mantém o nome do servidor registrado e troca apenas seu transporte de memória."""
        gateway = self.gateway
        with gateway.database_lock:
            epoch = self.queue.epoch()
            boundary = gateway.database.execute(
                "SELECT clean FROM learning_boundaries WHERE chat=? AND generation=?", (chat, generation)).fetchone()
            clean = bool(boundary and boundary[0])
            if not epoch and not clean:
                return None, "", False
            binding = self.queue.binding(chat)
            isolated = (not epoch or not allowed or not binding or not self.port or generation != binding["generation"]
                        or self.queue.effective(chat, binding["project"])["mode"] == "isolated")
            grant = (chat, generation, binding["owner"] if binding else None,
                     binding["project"] if binding else None, epoch)
            previous = self.tokens.get(chat)
            if isolated or self.grants.get(previous) != grant:
                self.grants.pop(previous, None)
                self.tokens.pop(chat, None)
            if isolated:
                token = "isolated"
            else:
                if chat not in self.tokens:
                    self.tokens[chat] = secrets.token_urlsafe(32)
                    self.grants[self.tokens[chat]] = grant
                token = self.tokens[chat]
        registration = CodexMcpRegistration(gateway.settings.root, gateway.settings.executable)
        command, *args = registration.expected_command()
        entry = {"command": command, "args": args, "default_tools_approval_mode": DEFAULT_TOOLS_APPROVAL_MODE,
                 "env": {"PYTHONPATH": str(registration.source_directory), "ONMYOJI_MEMORY_SESSION": token,
                         "ONMYOJI_MEMORY_PORT": str(self.port or 0)}}
        return entry, sha256(token.encode()).hexdigest(), clean

    @staticmethod
    def configure(params, entry, *, bundle=None):
        if not entry:
            return
        config = params.setdefault("config", {})
        config.setdefault("features", {})["memories"] = False
        config.setdefault("mcp_servers", {})["onmyoji"] = entry
        config["thread_unload_delay_secs"] = 1
        if entry["env"]["ONMYOJI_MEMORY_SESSION"] == "isolated":
            if bundle is not None:
                params["developerInstructions"] = bundle.isolated_text()
                return
            params["developerInstructions"] = "\n".join(line for line in params["developerInstructions"].splitlines()
                                                       if not line.startswith("- " + chr(96) + "memory-decision" + chr(96)))

    def _check(self, token):
        gateway = self.gateway
        with gateway.database_lock:
            grant = self.grants.get(token)
            if not grant or gateway.stop_event.is_set():
                raise MemoryError("Sessão inválida.")
            chat, generation, owner, project, epoch = grant
            current = self.queue.binding(chat)
            if (not current or current["owner"] != owner or current["generation"] != generation
                    or current["project"] != project or self.queue.epoch() != epoch
                    or self.queue.effective(chat, project)["mode"] == "isolated"
                    or gateway.database.execute("SELECT 1 FROM learning_boundaries WHERE chat=? AND clean=1",
                                                (chat,)).fetchone()):
                raise MemoryError("Permissão revogada.")
        with gateway.app_server_lock:
            turns = [turn for turn in gateway.app_turns.values()
                     if turn.conversation_id == chat and turn.generation == generation]
            if len(turns) != 1:
                raise MemoryError("Turno inativo.")
            active = turns[0]
            if (not active.turn_id or active.cancel_requested or active.suppressed or active.completed.is_set()
                    or active.process_epoch != getattr(gateway.app_server, "process_epoch", "legacy")
                    or not ((active.origin == "web" and active.source_trust == "WEB_OPERATOR")
                            or (active.origin == "telegram" and active.source_trust == "OWNER"))):
                raise MemoryError("Consulta fora do turno autorizado.")
        return project, active.turn_id

    def call(self, token, name, arguments):
        if name not in READS or not isinstance(arguments, dict) or arguments.keys() - {"id", "query", "intent", "limit", "offset"}:
            raise MemoryError("Consulta inválida.")
        project, turn = self._check(token)
        settings = self.queue.configuration.memory()
        service = MemoryService(self.gateway.settings.root, project=project, max_results=settings["max_results"])
        data = service.invoke(name.removeprefix("memory."), arguments)
        if self._check(token) != (project, turn):
            raise MemoryError("Turno encerrado.")
        return data
