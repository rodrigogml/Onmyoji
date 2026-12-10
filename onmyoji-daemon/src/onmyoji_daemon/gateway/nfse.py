"""Operações privadas do painel para cadastrar o A1 e testar o ADN de Produção Restrita."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import socket
import sys

from ..mcp.credentials.keepass import CredentialError
from ..mcp.nfse.certificate import NfseError
from ..mcp.nfse.vault import NfseVault


_REQUEST_LIMIT = 96 * 1024
_RESPONSE_LIMIT = 1024 * 1024
_ARGUMENTS = {
    "list": {"vault_profile"},
    "save": {"vault_profile", "profile", "cnpj", "pfx", "password"},
    "test": {"vault_profile", "profile"},
}


def _execute(root: Path, action: str, request: dict) -> dict:
    expected = _ARGUMENTS[action]
    if action == "save" and "entry_path" in request:
        expected = expected | {"entry_path"}
    if request.keys() != expected or any(not isinstance(value, str) for value in request.values()):
        raise CredentialError("invalid_request", "Operação NFS-e inválida.")
    vault = NfseVault(root)
    if action == "list":
        return {
            "profiles": vault.list_profiles(**request),
            "entry_prefix": vault.entry_prefix,
            "entry_suffix": vault.entry_suffix,
        }
    if action == "save":
        return vault.save(**request)
    return vault.test(**request)


def main() -> int:
    """Recebe dados sensíveis por stdin e devolve apenas o resultado administrativo."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("action", choices=_ARGUMENTS)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        return 2
    try:
        raw = sys.stdin.buffer.read(_REQUEST_LIMIT + 1)
        if len(raw) > _REQUEST_LIMIT:
            return 2
        envelope = json.loads(raw)
        if not isinstance(envelope, dict) or envelope.keys() != {"token", "request"}:
            return 2
        token, request = envelope["token"], envelope["request"]
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token) or not isinstance(request, dict):
            return 2
    except (ValueError, RecursionError):
        return 2

    try:
        result = _execute(args.home, args.action, request)
        body = json.dumps({"ok": True, "data": result}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > _RESPONSE_LIMIT:
            body = b'{"ok":false,"code":"response_too_large"}'
    except (CredentialError, NfseError) as error:
        body = json.dumps({"ok": False, "code": error.code}).encode("ascii")
    except Exception:
        body = b'{"ok":false,"code":"vault_unavailable"}'

    try:
        with socket.create_connection(("127.0.0.1", args.port), timeout=3) as channel:
            channel.sendall(token.encode("ascii") + b"\n" + body)
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
