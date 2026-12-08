"""Entrega o reinício do supervisor a um executor que sobrevive à parada."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess

from . import management, runtime
from .rpc import RpcError
from .setup_initial import InitialSetupError, initial_installation_lock, verify_state_layout
from .windows_update_service import (
    WindowsUpdateServiceError, _can_control, _validate_registration, check_service_control, control_service,
)


def handoff(root: Path, instance: str, *, migrate: bool = False) -> subprocess.Popen | None:
    """Delega a reinicialização sem parar o supervisor durante a preparação.

    Retorna o processo independente, ou None quando o systemd assume a operação.
    Lança RpcError se o gerenciador, a permissão ou o runtime impedir a entrega.
    """
    service = management.service_info(root)
    if management.service_path(root).exists():
        if not service.get("name") or service.get("root") != str(root) or management._service_main_pid(root) != os.getpid():
            raise RpcError("O supervisor atual não corresponde ao serviço registrado.", "service_registration_mismatch")
        if os.name != "nt":
            if migrate:
                raise RpcError("Execute a atualização do serviço systemd pelo painel ou por um terminal independente.", "update_requires_external_runner")
            command = management._systemctl(str(service.get("scope") or "system"), "--no-ask-password", "--no-block", "restart", str(service["name"]))
            completed = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=5)
            if completed.returncode:
                raise RpcError("O systemd recusou o reinício. Confira a permissão da conta do daemon e o journal da unidade.", "restart_denied")
            return None
        name = service["name"]
        _validate_registration(root, name)
        if not (_can_control(name, "start") and _can_control(name, "stop")):
            raise RpcError("A conta do daemon precisa de permissão para iniciar e parar seu serviço no Windows.", "service_control_denied")

    executable = management.daemon_python(root)
    if not executable.is_file():
        raise RpcError("O Python configurado para o daemon está indisponível.", "restart_runtime_unavailable")
    environment = runtime._environment()
    environment.pop("ONMYOJI_SUPERVISOR_PID", None)
    environment["PYTHONPATH"] = str(root / "onmyoji-daemon" / "src") if migrate else str(Path(__file__).resolve().parents[1])
    command = [str(executable), "-B", "-X", "utf8", "-u", "-m", "onmyoji_daemon.supervisor_restart", str(root), instance]
    if migrate:
        command.append("--migrate")
    windows = os.name == "nt"
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB) if windows else 0
    with (management.runtime_path(root) / "logs" / "supervisor-restart.log").open("ab") as output:
        return subprocess.Popen(
            command, cwd=root, env=environment, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
            close_fds=True, start_new_session=not windows, creationflags=flags,
        )


def restart(root: Path, instance: str, *, migrate: bool = False) -> tuple[bool, str]:
    """Para a execução solicitada e confirma a identidade da nova execução."""
    previous = management._confirmed_daemon(root)
    if not previous or previous["instance"] != instance:
        return False, "A execução que solicitou o reinício já mudou ou está inacessível."
    service = management.service_path(root).exists()
    if service:
        # O controle Windows espera a saída pelo handle original após o STOPPED.
        if check_service_control(root) != "running":
            return False, "O Serviço do Windows deixou de estar em execução."
        control_service(root, "stop")
    else:
        ready, message = management.ensure_runtime(root, allow_install=False)
        if not ready:
            return False, message
        stopped, message = management.stop_background(root, timeout=management.UPDATE_DAEMON_READY_TIMEOUT)
        if not stopped:
            return False, message
    if migrate:
        with initial_installation_lock(root):
            migrated, message = verify_state_layout(root)
        if not migrated:
            return False, message
    if service:
        control_service(root, "start")
    else:
        started, message = management.start_background(root, timeout=management.UPDATE_DAEMON_READY_TIMEOUT)
        if not started:
            return False, message
    return management._wait_for_daemon(root, previous=previous, service=service)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("instance")
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()
    print(f"{datetime.now(timezone.utc).isoformat()} Reinício solicitado pela execução {args.instance}.")
    try:
        ok, message = restart(args.root.resolve(), args.instance, migrate=args.migrate)
    except (WindowsUpdateServiceError, InitialSetupError) as error:
        ok, message = False, str(error)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        ok, message = False, "Falha no controle local durante o reinício. Consulte o estado da instância."
    print(f"{datetime.now(timezone.utc).isoformat()} {message}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
