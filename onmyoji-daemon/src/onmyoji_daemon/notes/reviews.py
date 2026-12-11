"""Política do MCP e ciclo de revisão de propostas de Notas."""

import hashlib
import json
import re
from uuid import uuid4

from .contracts import NotesError, identifier, markdown_body
from .images import IMAGE_DESTINATION
from .merge import review_blocks


MAX_OPEN = 10
MODES = ("off", "read", "review", "direct")
ACCESS = ("none", "read", "edit")
REQUEST_ID = re.compile(r"[a-zA-Z0-9_.-]{1,96}\Z")
REVIEW_SCHEMA = (
    "ALTER TABLE notes ADD COLUMN mcp_access TEXT NOT NULL DEFAULT 'none' CHECK(mcp_access IN ('none','read','edit'))",
    "ALTER TABLE notes ADD COLUMN review_required INTEGER NOT NULL DEFAULT 1 CHECK(review_required IN (0,1))",
    "ALTER TABLE versions ADD COLUMN origin TEXT NOT NULL DEFAULT 'user'",
    "ALTER TABLE versions ADD COLUMN proposal_id TEXT",
    """CREATE TABLE notes_mcp_settings (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        mode TEXT NOT NULL CHECK(mode IN ('off','read','review','direct')), revision INTEGER NOT NULL
    )""",
    "INSERT INTO notes_mcp_settings VALUES(1, 'off', 1)",
    """CREATE TABLE notes_proposals (
        id TEXT PRIMARY KEY, note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        base_version INTEGER NOT NULL, proposed_body TEXT, created_at INTEGER NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1, resolved_at INTEGER
    )""",
    """CREATE INDEX notes_proposals_open ON notes_proposals(note_id, base_version)
        WHERE resolved_at IS NULL""",
    """CREATE TABLE notes_proposal_decisions (
        proposal_id TEXT REFERENCES notes_proposals(id) ON DELETE CASCADE,
        part INTEGER, decision TEXT NOT NULL, PRIMARY KEY(proposal_id, part)
    )""",
    """CREATE TABLE notes_agent_requests (
        note_id TEXT REFERENCES notes(id) ON DELETE CASCADE, request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(note_id, request_id)
    )""",
)


class Reviews:
    """Autoriza o agente e aplica decisões humanas na transação da nota."""

    def __init__(self, notes):
        self.notes = notes

    @staticmethod
    def config(db, data, now):
        return dict(db.execute("SELECT mode, revision FROM notes_mcp_settings WHERE singleton = 1").fetchone())

    def configure(self, db, data, now):
        current = self.config(db, data, now)
        if type(data.get("revision")) is not int or current["revision"] != data["revision"]:
            raise NotesError("conflict", "A configuração do MCP mudou em outra aba.")
        mode = data.get("mode")
        if mode not in MODES:
            raise NotesError("invalid_input", "Escolha um modo válido de acesso a Notas.")
        if current["mode"] != mode:
            db.execute("UPDATE notes_mcp_settings SET mode = ?, revision = revision + 1", (mode,))
        return self.config(db, data, now)

    def policy(self, db, data, now):
        row = self.notes.active(db, data.get("id"))
        self.notes.revision(row, data.get("revision"))
        access = data.get("access")
        required = data.get("review_required")
        if access not in ACCESS or type(required) is not bool:
            raise NotesError("invalid_input", "Escolha permissões válidas para a nota.")
        if access != row["mcp_access"] or required != row["review_required"]:
            db.execute("UPDATE notes SET mcp_access = ?, review_required = ?, revision = revision + 1 WHERE id = ?",
                       (access, required, row["id"]))
        return self.notes.page(db, data, now)

    def mode(self):
        if not self.notes.path.is_file():
            return "off"
        with self.notes.transaction() as db:
            return self.config(db, {}, 0)["mode"]

    def require_mcp(self, db, *, write=False):
        mode = self.config(db, {}, 0)["mode"]
        if mode == "off" or (write and mode == "read"):
            raise NotesError("mcp_disabled", "Esta operação MCP não foi habilitada para Notas.")
        return mode

    @staticmethod
    def authorized(db, note, *, write=False):
        row = db.execute("SELECT * FROM notes WHERE id = ? AND trash_id IS NULL", (identifier(note),)).fetchone()
        allowed = ("edit",) if write else ("read", "edit")
        if row is None or row["mcp_access"] not in allowed:
            raise NotesError("not_found", "A nota não está disponível para esta operação.")
        return row

    def agent_get(self, db, data, now):
        self.require_mcp(db)
        row = self.authorized(db, data.get("id"))
        body = self.notes.version(db, {"id": row["id"], "number": row["version"]}, now)["body"]
        return {"id": row["id"], "title": row["title"], "version": row["version"], "body": body,
                "path": self.notes.path_titles(db, row["id"], mcp=True)}

    def agent_search(self, db, data, now):
        self.require_mcp(db)
        return self.notes.search(db, data, now, mcp=True)

    def agent_edit(self, db, data, now):
        mode = self.require_mcp(db, write=True)
        note = self.authorized(db, data.get("id"), write=True)
        note_id = note["id"]
        request = data.get("request_id")
        base_version = data.get("base_version")
        if not isinstance(request, str) or not REQUEST_ID.fullmatch(request) or type(base_version) is not int or base_version < 1:
            raise NotesError("invalid_input", "Informe a versão-base e uma chave de operação válida.")
        body = markdown_body(data.get("body"))
        fingerprint = hashlib.sha256(f"{base_version}:".encode() + body.encode("utf-8")).hexdigest()
        receipt = db.execute("SELECT fingerprint, result FROM notes_agent_requests WHERE note_id = ? AND request_id = ?",
                             (note_id, request)).fetchone()
        if receipt:
            if receipt["fingerprint"] != fingerprint:
                raise NotesError("conflict", "A chave de operação já foi usada com outro conteúdo.")
            return json.loads(receipt["result"])

        direct = mode == "direct" and not note["review_required"]
        if direct and note["version"] != base_version:
            raise NotesError("conflict", "A versão-base deixou de ser a vigente. Leia a nota novamente.")
        try:
            base = self.notes.version(db, {"id": note_id, "number": base_version}, now)["body"]
        except NotesError as error:
            raise NotesError("stale_base", "A versão-base não está disponível. Leia a nota novamente.") from error
        if set(IMAGE_DESTINATION.findall(body)) - set(IMAGE_DESTINATION.findall(base)):
            raise NotesError("image_unavailable", "A edição pelo MCP pode reutilizar imagens da versão-base.")
        if body == base:
            result = {"status": "unchanged", "id": note_id, "version": note["version"]}
        elif direct:
            saved = self.notes.write_body(db, note, body, now, origin="agent")
            result = {"status": "applied", "id": note_id, "version": saved["version"]}
        else:
            if self.pending(db, note_id) >= MAX_OPEN:
                raise NotesError("proposal_limit", "Esta nota já tem dez propostas pendentes.")
            proposal = uuid4().hex
            db.execute("""INSERT INTO notes_proposals(id, note_id, base_version, proposed_body, created_at)
                          VALUES (?, ?, ?, ?, ?)""", (proposal, note_id, base_version, body, now))
            result = {"status": "pending", "id": note_id, "proposal": proposal, "base_version": base_version}
        db.execute("INSERT INTO notes_agent_requests VALUES (?, ?, ?, ?)",
                   (note_id, request, fingerprint, json.dumps(result)))
        return result

    @staticmethod
    def pending(db, note_id):
        return db.execute("""SELECT count(*) FROM notes_proposals WHERE note_id = ? AND resolved_at IS NULL""",
                          (note_id,)).fetchone()[0]

    def proposals(self, db, data, now):
        row = self.notes.active(db, data.get("id"))
        return {"proposals": [dict(item) for item in db.execute("""SELECT id, base_version, created_at, revision
            FROM notes_proposals WHERE note_id = ? AND resolved_at IS NULL ORDER BY created_at, id""", (row["id"],))]}

    def load(self, db, data):
        proposal = db.execute("SELECT * FROM notes_proposals WHERE id = ?", (identifier(data.get("proposal")),)).fetchone()
        if proposal is None:
            raise NotesError("not_found", "A proposta não está disponível.")
        note = self.notes.active(db, proposal["note_id"])
        if proposal["resolved_at"] is not None:
            raise NotesError("review_finished", "Esta proposta já foi concluída.")
        bodies = dict(db.execute("SELECT number, body FROM versions WHERE note_id = ? AND number IN (?, ?)",
                                 (note["id"], proposal["base_version"], note["version"])))
        decided = {row[0] for row in db.execute("SELECT part FROM notes_proposal_decisions WHERE proposal_id = ?",
                                               (proposal["id"],))}
        current = bodies[note["version"]]
        blocks = review_blocks(bodies[proposal["base_version"]], current, proposal["proposed_body"], decided)
        return note, proposal, blocks, current

    def review(self, db, data, now):
        note, proposal, blocks, _ = self.load(db, data)
        return {"id": proposal["id"], "note_id": note["id"], "note_revision": note["revision"],
                "version": note["version"], "base_version": proposal["base_version"], "revision": proposal["revision"],
                "blocks": [block.public() for block in blocks]}

    def apply(self, db, data, now):
        note, proposal, blocks, current = self.load(db, data)
        self.notes.revision(note, data.get("note_revision"))
        if type(data.get("revision")) is not int or proposal["revision"] != data["revision"]:
            raise NotesError("conflict", "A proposta mudou em outra aba. Confira os trechos atualizados.")
        selections = data.get("decisions")
        if not isinstance(selections, list) or len(selections) > len(blocks):
            raise NotesError("invalid_input", "Envie decisões válidas para os trechos pendentes.")
        entries = {}
        for choice in selections:
            if not isinstance(choice, dict) or not isinstance(choice.get("id"), str) or choice["id"] in entries:
                raise NotesError("invalid_input", "Cada trecho deve receber uma única decisão.")
            entries[choice["id"]] = choice
        if entries.keys() - {block.key for block in blocks}:
            raise NotesError("conflict", "Os trechos da proposta mudaram.")

        current_lines = current.splitlines(keepends=True)
        decisions = []
        for block in reversed(blocks):
            choice = entries.get(block.key, {})
            decision = choice.get("action")
            replacement = None
            if block.state == "already_applied":
                decision = "already_applied"
            elif not choice:
                continue
            elif decision == "edit":
                replacement = markdown_body(choice.get("body"))
                if replacement and block.end < len(current_lines) and not replacement.endswith(("\r", "\n")):
                    replacement += "\n"
            elif decision == "accept" and block.state == "clean":
                replacement = block.proposed
            elif decision != "keep":
                raise NotesError("invalid_input", "Resolva o conflito editando o trecho ou mantendo o texto vigente.")
            if replacement is not None:
                current_lines[block.start:block.end] = replacement.splitlines(keepends=True)
            decisions.extend((proposal["id"], part, decision) for part in block.parts)
        if not decisions:
            raise NotesError("invalid_input", "Escolha ao menos um trecho para confirmar.")

        db.executemany("INSERT INTO notes_proposal_decisions VALUES(?, ?, ?)", decisions)
        remaining = any(block.state != "already_applied" and block.key not in entries for block in blocks)
        if remaining:
            db.execute("UPDATE notes_proposals SET revision = revision + 1 WHERE id = ?", (proposal["id"],))
        else:
            db.execute("""UPDATE notes_proposals SET revision = revision + 1, resolved_at = ?, proposed_body = NULL
                          WHERE id = ?""", (now, proposal["id"]))
        saved = self.notes.write_body(db, note, markdown_body("".join(current_lines)), now,
                                      origin="review", proposal_id=proposal["id"])
        return {"page": saved, "status": "pending" if remaining else "resolved"}
