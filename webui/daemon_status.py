"""Consulta o modo e a versão do daemon que responde à instância local."""

from __future__ import annotations

import json
import sys
import time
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
    if sys.argv[1:] == ["--control-status"]:
        result = read_control_status(root)
    elif len(sys.argv) == 3 and sys.argv[1] == "--action" and sys.argv[2] in {"start", "stop", "restart"}:
        from onmyoji_daemon import management

        ok, detail = management.daemon_action(root, sys.argv[2])
        # Mensagens do gestor podem conter caminhos, saída de processos e IDs internos.
        message = "Operação concluída e confirmada."
        if not ok:
            lower = detail.lower()
            if any(word in lower for word in ("acesso", "permiss", "access", "sudo")):
                message = "A conta do painel não tem permissão para controlar o serviço. Abra o painel Web com uma conta autorizada."
            elif "anterior" in lower or "pertence" in lower or "conflit" in lower:
                message = "A execução anterior ou o vínculo com o serviço não foi confirmado. Verifique o serviço e os logs locais."
            else:
                message = "O controle não confirmou a operação. Verifique a instalação, o serviço e os logs locais antes de tentar novamente."
        result = {"ok": ok, "message": message}
    elif not sys.argv[1:]:
        result = read_runtime(root)
    else:
        return 2
    print(json.dumps(result))
    return 0


def read_control_status(root: Path) -> dict:
    """Projeta somente campos públicos; nunca repassa registros de processo ou RPC."""
    from onmyoji_daemon import management
    from onmyoji_daemon.state_layout import SETUP_VERSION

    status = management.daemon_status(root)
    identity = management._confirmed_daemon(root)
    registered = management.service_path(root).exists()
    linked = not registered or bool(identity and management._service_main_pid(root) == int(identity["pid"]))
    installed = management.is_installed(root)
    state = "running" if identity and linked else "unresponsive" if status["active"] else "stopped" if installed else "not_installed"
    services = []
    if identity:
        try:
            values = management.call(*management.endpoint(root), "list-services", {}, timeout=0.5)
            for item in values if isinstance(values, list) else []:
                if not isinstance(item, dict) or item.get("name") not in management.SERVICES:
                    continue
                service_state = item.get("state")
                if service_state not in {"starting", "running", "stopping", "stopped", "failed"}:
                    continue
                services.append({"name": item["name"], "state": service_state, "enabled": item.get("enabled") is True})
        except (OSError, ValueError, RuntimeError):
            pass
    if state == "running" and any(item["enabled"] and item["state"] == "failed" for item in services):
        state = "degraded"
    started = identity.get("started_at") if identity else None
    started = int(started) if isinstance(started, (int, float)) and 0 < started <= time.time() else None
    return {
        "state": state, "installed": installed, "active": status["active"],
        "mode": status["mode"], "service_active": status["service_active"],
        "reachable": identity is not None, "linked": linked,
        "version": identity.get("setup_version") if identity else None, "installed_version": SETUP_VERSION,
        "started_at": started, "uptime": int(time.time() - started) if started else None,
        "pid": int(identity["pid"]) if identity else None,
        "restart_pending": bool(identity and (identity.get("setup_version") != SETUP_VERSION
            or identity.get("configuration_revision") != management.configuration_revision(root))),
        "services": services,
    }


if __name__ == "__main__":
    raise SystemExit(main())
