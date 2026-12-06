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
from .migration import apply_import, preview_import
from .validation import HostValidation


FIELDS = {
    "list": (),
    "save": ("alias", "revision", "origin", "tunnel", "route"),
    "set_default": ("service", "revision", "host"),
    "preview_import": (),
    "apply_import": ("preview_id", "confirm"),
    "probe": ("alias", "service", "revision"),
    "start_external": ("alias", "service", "revision"),
    "confirm_external": ("alias", "service", "revision", "nonce"),
}
REQUIRED = {
    **FIELDS,
    "save": ("alias", "revision"),
}


def perform(root: Path, action: str, payload: dict) -> dict:
    if (action not in FIELDS or not isinstance(payload, dict)
            or set(payload) - set(FIELDS[action]) or set(REQUIRED[action]) - set(payload)):
        raise PublicHostError("invalid_arguments", "Operação ou campos de host inválidos.")
    catalog = PublicHostCatalog(root)
    validation = HostValidation(catalog)
    if action == "list":
        state = catalog.read()
        hosts = [catalog._inspect(state, alias) for alias in state["hosts"]]
        for host in hosts:
            host["evidence"] = validation.evidence(host)
        try:
            routes = [asdict(route) for route in read_tunnel_inventory(root).routes]
            issue = None
        except PublicHostError as error:
            routes, issue = [], str(error)
        return {"revision": state["revision"], "hosts": hosts, "bindings": state["bindings"],
                "tunnel_routes": routes, "tunnel_issue": issue}
    if action == "save":
        return catalog.save(**payload)
    if action == "set_default":
        return catalog.bind(**payload)
    if action == "preview_import":
        return preview_import(catalog)
    if action == "apply_import":
        return apply_import(catalog, **payload)
    return {
        "probe": validation.probe,
        "start_external": validation.start_external,
        "confirm_external": validation.confirm_external,
    }[action](**payload)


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
