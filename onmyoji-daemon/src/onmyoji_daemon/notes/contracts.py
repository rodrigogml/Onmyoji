"""Validação compartilhada das operações web e MCP de Notas."""

import re


MAX_BODY = 1024 * 1024
ID = re.compile(r"[0-9a-f]{32}\Z")


class NotesError(ValueError):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise NotesError("invalid_input", "Identificador de Notas inválido.")
    return value


def markdown_body(value):
    if not isinstance(value, str) or "\0" in value:
        raise NotesError("invalid_input", "Envie o conteúdo da nota em Markdown.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise NotesError("invalid_input", "Envie Markdown válido em UTF-8.") from error
    if size > MAX_BODY:
        raise NotesError("too_large", "A nota ultrapassa o limite de 1 MiB.")
    return value
