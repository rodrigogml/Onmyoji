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


def _execute(browser: VaultBrowser, action: str, request: dict[str, Any]) -> dict:
    if action == "browse" and set(request) <= {"profile", "revision", "group_id", "offset"}:
        return browser.list_group(request.get("profile"), revision=request.get("revision"),
                                  group_id=request.get("group_id"), offset=request.get("offset", 0))
    if action == "reveal" and set(request) == {"profile", "revision", "entry_id", "field"}:
        return browser.reveal(request["profile"], revision=request["revision"], entry_id=request["entry_id"], field=request["field"])
    raise CredentialError("invalid_request", "Operação de cofre inválida.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("action", choices=("browse", "reveal"))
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
        body = json.dumps({"ok": True, "data": result}, ensure_ascii=False).encode("utf-8")
        if len(body) > 1_048_576:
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
