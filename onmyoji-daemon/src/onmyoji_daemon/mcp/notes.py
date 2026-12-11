"""Ferramentas do agente para a biblioteca de Notas da instância."""

import sqlite3

from ..notes.contracts import MAX_BODY, NotesError
from ..notes.service import Notes


ID = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
OPERATIONS = {
    "search": ("Busca por título e conteúdo nas notas autorizadas para o agente.", {
        "query": {"type": "string", "minLength": 1, "maxLength": 200},
    }),
    "get": ("Lê o Markdown vigente de uma nota autorizada e a versão-base para uma edição.", {"id": ID}),
    "edit": ("Envia o Markdown completo. Pode gerar uma proposta pendente de revisão humana. "
             "Reutilize a mesma request_id ao repetir uma operação idêntica.", {
        "id": ID,
        "base_version": {"type": "integer", "minimum": 1},
        "body": {"type": "string", "maxLength": MAX_BODY},
        "request_id": {"type": "string", "pattern": "^[a-zA-Z0-9_.-]{1,96}$"},
    }),
}


class NotesToolRegistry:
    def __init__(self, root):
        self.notes = Notes(root)

    def definitions(self):
        try:
            mode = self.notes.reviews.mode()
        except (NotesError, OSError, sqlite3.Error):
            return []
        return [{"name": "notes." + action, "description": description,
                 "input_schema": {"type": "object", "properties": properties,
                                  "required": list(properties), "additionalProperties": False}}
                for action, (description, properties) in OPERATIONS.items()
                if mode != "off" and (mode != "read" or action != "edit")]

    def call(self, name, arguments):
        action = name.removeprefix("notes.")
        if action not in OPERATIONS or not isinstance(arguments, dict) or arguments.keys() != OPERATIONS[action][1].keys():
            raise NotesError("invalid_input", "Os argumentos da ferramenta de Notas são inválidos.")
        try:
            return self.notes.agent(action, arguments)
        except (OSError, sqlite3.Error) as error:
            raise NotesError("notes_unavailable", "O armazenamento de Notas está indisponível.") from error
