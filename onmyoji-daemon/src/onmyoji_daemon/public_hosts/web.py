"""Interface JSON local da tela de hosts da aplicação."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .catalog import PublicHostCatalog
from .cloudflare import read_tunnel_inventory
from .exception import PublicHostError


FIELDS = {
    "list": (),
    "save": ("alias", "revision", "origin"),
    "save_mini_app": ("alias", "revision", "origin", "mini_app"),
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
            routes = [
                {"alias": route.tunnel_alias, "origin": route.origin, "name": route.name, "mini_app": route.mini_app,
                 "enabled": route.enabled, "provisioned": route.provisioned, "access": {"type": "tunnel"}}
                for route in read_tunnel_inventory(root).routes if route.points_to_web_ui or route.mini_app
            ]
            issue = None
        except PublicHostError as error:
            routes, issue = [], str(error)
        hosts = [{"alias": alias, **host} for alias, host in state["hosts"].items() if host["access"]["type"] == "direct"]
        return {"revision": state["revision"], "hosts": hosts + routes, "tunnel_issue": issue}
    if action == "save":
        return catalog.save(**payload, create_only=True)
    if action == "save_mini_app":
        from ..miniapp_catalog.store import require_published_app

        try:
            require_published_app(root, payload["mini_app"])
        except (ValueError, TypeError) as error:
            raise PublicHostError("mini_app_unavailable", str(error)) from error
        return catalog.save(**payload, create_only=True)
    if action == "rename":
        return catalog.rename(**payload)
    return catalog.delete(**payload, direct_only=True)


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
