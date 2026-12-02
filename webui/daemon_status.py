"""Consulta o modo e a versão do daemon que responde à instância local."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def read_runtime(root: Path) -> dict[str, bool | str | None]:
    """Confirma a identidade por RPC e compara o PID ao registrado pelo gestor."""
    from onmyoji_daemon import management

    daemon = management._confirmed_daemon(root)
    if daemon is None:
        return {"running": False, "mode": None, "version": None}

    mode: str | None = "process"
    if management.service_path(root).exists():
        service_pid = management._service_main_pid(root)
        if service_pid is None:
            mode = None
        elif service_pid == int(daemon["pid"]):
            mode = "service"

    version = daemon.get("setup_version")
    return {"running": True, "mode": mode, "version": version if isinstance(version, str) else None}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "onmyoji-daemon" / "src"))
    print(json.dumps(read_runtime(root)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
