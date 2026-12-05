"""Comando privado do Gateway para ler um cofre por solicitação do painel."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import socket
import sys
from typing import Any

from ..mcp.credentials.keepass import CredentialError
from ..mcp.credentials.vault_browser import VaultBrowser


_RESPONSE_LIMIT = 1024 * 1024
_CATALOG_RESPONSE_LIMIT = 8 * _RESPONSE_LIMIT


def _execute(browser: VaultBrowser, action: str, request: dict[str, Any]) -> dict:
    keys = request.keys()
    scope = {"profile", "revision"}
    if action == "catalog" and keys == scope:
        return browser.catalog(request["profile"], revision=request["revision"])
    if action == "browse" and scope <= keys <= scope | {"group_id", "offset"}:
        return browser.list_group(request["profile"], revision=request["revision"],
                                  group_id=request.get("group_id"), offset=request.get("offset", 0))
    if action == "search" and scope | {"query"} <= keys <= scope | {"query", "offset"}:
        return browser.search(request["profile"], revision=request["revision"], query=request["query"], offset=request.get("offset", 0))
    if action == "details" and keys == scope | {"entry_id"}:
        return browser.details(request["profile"], revision=request["revision"], entry_id=request["entry_id"])
    if action == "reveal":
        expected = scope | {"entry_id", "field"}
        if request.get("field") == "custom":
            expected.add("key")
        if keys == expected:
            return browser.reveal(request["profile"], revision=request["revision"], entry_id=request["entry_id"],
                                  field=request["field"], key=request.get("key"))
    raise CredentialError("invalid_request", "Operação de cofre inválida.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("action", choices=("catalog", "browse", "search", "details", "reveal"))
    arguments = parser.parse_args()
    if not 1 <= arguments.port <= 65535:
        return 2
    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            return 2
        envelope = json.loads(raw)
        token = envelope.get("token") if isinstance(envelope, dict) else None
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token) or not isinstance(envelope.get("request"), dict):
            return 2
    except (UnicodeError, ValueError):
        return 2

    try:
        result = _execute(VaultBrowser(arguments.home), arguments.action, envelope["request"])
        body = json.dumps({"ok": True, "data": result}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        limit = _CATALOG_RESPONSE_LIMIT if arguments.action == "catalog" else _RESPONSE_LIMIT
        if len(body) > limit:
            body = b'{"ok":false,"code":"response_too_large"}'
    except CredentialError as error:
        body = json.dumps({"ok": False, "code": error.code}).encode("ascii")
    except Exception:
        body = b'{"ok":false,"code":"vault_unavailable"}'

    try:
        with socket.create_connection(("127.0.0.1", arguments.port), timeout=3) as channel:
            channel.sendall(token.encode("ascii") + b"\n" + body)
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
