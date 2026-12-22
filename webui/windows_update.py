#!/usr/bin/env python3
"""Executa as etapas locais da atualização Windows solicitadas pela Web UI."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(root: Path, action: str) -> dict:
    """Executa uma operação fixa contra a instância que contém este script."""
    from onmyoji_daemon.setup_initial import InitialSetupError, initial_installation_lock
    from onmyoji_daemon.state_layout import StateLayoutError, migrate_installation
    from onmyoji_daemon.windows_update_service import (
        WindowsUpdateServiceError, check_service_control, control_service, inspect_service,
    )

    try:
        if action == "inspect":
            return {"ok": True, "status": inspect_service(root)}
        if action == "check-control":
            return {"ok": True, "status": check_service_control(root)}
        if action == "migrate":
            with initial_installation_lock(root):
                if inspect_service(root) != "running":
                    migrate_installation(root)
                    return {"ok": True}
            return failure("service_still_running", "O daemon ainda está ativo. A migração do estado não foi iniciada.")
        control_service(root, action)
        return {"ok": True}
    except (WindowsUpdateServiceError, InitialSetupError) as error:
        return failure(error.code, str(error))
    except StateLayoutError as error:
        return failure("migration_failed", str(error))
    except (OSError, ValueError, RuntimeError):
        return failure("update_step_failed", "Não foi possível concluir esta etapa da atualização Windows.")


def failure(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"inspect", "check-control", "stop", "migrate", "start"}:
        result = failure("invalid_action", "Operação de atualização Windows inválida.")
    elif os.name != "nt":
        result = failure("unsupported_platform", "Esta operação de atualização exige Windows.")
    elif sys.version_info < (3, 11):
        result = failure("python_unavailable", "Use Python 3.11 ou superior para atualizar o estado da instância.")
    else:
        sys.path.insert(0, str(ROOT / "onmyoji-daemon" / "src"))
        try:
            result = run(ROOT, sys.argv[1])
        except ImportError:
            result = failure("backend_unavailable", "Os componentes Python da atualização estão indisponíveis na instância.")
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
