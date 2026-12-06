"""Interface JSON local da tela de hosts da aplicação."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .catalog import PublicHostCatalog
from .cloudflare import read_tunnel_inventory
from .exception import PublicHostError


FIELDS = {
    "list": (),
    "save": ("alias", "revision", "origin"),
    "link_tunnel": ("tunnel", "route", "revision"),
    "rename": ("alias", "new_alias", "revision"),
    "delete": ("alias", "revision"),
}


def perform(root: Path, action: str, payload: dict) -> dict:
    if action not in FIELDS or not isinstance(payload, dict) or payload.keys() != set(FIELDS[action]):
        raise PublicHostError("invalid_arguments", "Operação ou campos de host inválidos.")
    catalog = PublicHostCatalog(root)
    if action == "list":
        state = catalog.read()
        try:
            routes = [asdict(route) for route in read_tunnel_inventory(root).routes if route.points_to_web_ui]
            issue = None
        except PublicHostError as error:
            routes, issue = [], str(error)
        return {"revision": state["revision"], "hosts": [{"alias": alias, **host} for alias, host in state["hosts"].items()],
                "tunnel_routes": routes, "tunnel_issue": issue}
    if action == "save":
        return catalog.save(**payload, create_only=True)
    if action == "link_tunnel":
        return catalog.save(payload["tunnel"], **payload, create_only=True)
    if action == "rename":
        return catalog.rename(**payload)
    return catalog.delete(**payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=tuple(FIELDS))
    args = parser.parse_args()
    try:
        result = perform(args.home, args.action, json.loads(sys.stdin.read(8193)))
    except PublicHostError as error:
        print(json.dumps({"ok": False, "error": {"code": error.code, "message": str(error)}}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, TypeError, RecursionError):
        print(json.dumps({"ok": False, "error": {
            "code": "operation_failed", "message": "Não foi possível executar a operação de hosts.",
        }}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "data": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
