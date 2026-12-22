#!/usr/bin/env python3
"""Executa as etapas locais da atualização Linux solicitadas pela Web UI."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = {"inspect", "stop", "migrate", "start"}
SYSTEM_UNIT_DIRECTORY = Path("/etc/systemd/system")
QUERY_PROPERTIES = (
    "Id", "LoadState", "ActiveState", "MainPID", "ControlPID",
    "FragmentPath", "WorkingDirectory", "ExecStart", "NeedDaemonReload",
)


class LinuxUpdateError(RuntimeError):
    """Falha do atualizador com código estável e texto apropriado para a Web UI."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ServiceUnit:
    name: str
    scope: str

    @property
    def path(self) -> Path:
        directory = Path.home() / ".config" / "systemd" / "user" if self.scope == "user" else SYSTEM_UNIT_DIRECTORY
        return directory / self.name


@dataclass(frozen=True)
class DaemonState:
    status: str
    pid: int = 0
    unit: ServiceUnit | None = None


def unknown() -> LinuxUpdateError:
    return LinuxUpdateError("service_state_unknown", "Não foi possível confirmar o estado do daemon da instância.")


def mismatched_unit() -> LinuxUpdateError:
    return LinuxUpdateError("service_registration_mismatch", "O serviço registrado no systemd não corresponde à instância atual.")


def start_not_confirmed(timeout: int) -> LinuxUpdateError:
    return LinuxUpdateError(
        "service_readiness_failed",
        f"O systemd não confirmou o daemon com a versão e a configuração atuais em {timeout} segundos. "
        "Consulte o diagnóstico do daemon antes de tentar novamente.",
    )


def read_record(path: Path, error: LinuxUpdateError) -> dict | None:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as cause:
        raise error from cause
    if not isinstance(result, dict):
        raise error
    return result


def systemctl() -> str:
    # O helper não carrega executáveis da instância nem do PATH do servidor PHP.
    executable = shutil.which("systemctl", path=os.defpath)
    if executable is None:
        raise LinuxUpdateError("service_manager_unavailable", "O executável de controle do systemd está indisponível.")
    return executable


class LinuxLifecycle:
    """Inspeciona e controla somente o supervisor pertencente à instância."""

    def __init__(self, root: Path, management):
        self.root = root.resolve()
        self.management = management

    def _unit(self) -> ServiceUnit | None:
        record = read_record(self.management.service_path(self.root), mismatched_unit())
        if record is None:
            return None
        name, scope = record.get("name"), record.get("scope", "system")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", name)
            or scope not in ("user", "system")
            or record.get("platform", "Linux") != "Linux"
            or record.get("root") != str(self.root)
        ):
            raise mismatched_unit()
        return ServiceUnit(name + ".service", scope)

    def _systemd(self, unit: ServiceUnit, *arguments: str, timeout: int = 5) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [systemctl(), "--no-ask-password", "--no-pager", f"--{unit.scope}", *arguments, "--", unit.name],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=False, env={**os.environ, "LC_ALL": "C"},
        )

    def _systemd_state(self, unit: ServiceUnit) -> DaemonState:
        try:
            response = self._systemd(unit, "--all", "--property=" + ",".join(QUERY_PROPERTIES), "show")
        except (OSError, subprocess.SubprocessError) as error:
            raise unknown() from error
        if response.returncode:
            raise unknown()
        properties: dict[str, str] = {}
        for line in response.stdout.splitlines():
            key, separator, value = line.partition("=")
            if not separator or key in properties or key not in QUERY_PROPERTIES:
                raise unknown()
            properties[key] = value
        if properties.keys() != set(QUERY_PROPERTIES):
            raise unknown()
        executable = str(self.management.daemon_python(self.root))
        arguments = f"{executable} -m onmyoji_daemon.cli --onmyoji-root {self.root} run"
        # systemctl show apresenta argv sem aspas. Compare a cadeia inteira
        # com o comando conhecido, incluindo raízes que contêm espaços.
        command = rf"\{{ path={re.escape(executable)} ; argv\[\]={re.escape(arguments)} ; ignore_errors=no ; [^{{}}]+ \}}"
        if (
            properties["Id"] != unit.name
            or properties["LoadState"] != "loaded"
            or properties["FragmentPath"] != str(unit.path)
            or properties["WorkingDirectory"] != str(self.root)
            or properties["NeedDaemonReload"] != "no"
            or not re.fullmatch(command, properties["ExecStart"])
        ):
            raise mismatched_unit()
        main_pid, control_pid = properties["MainPID"], properties["ControlPID"]
        if not re.fullmatch(r"[0-9]{1,10}", main_pid) or not re.fullmatch(r"[0-9]{1,10}", control_pid):
            raise unknown()
        state, pid, has_control = properties["ActiveState"], int(main_pid), int(control_pid) != 0
        if state == "active" and pid > 0 and not has_control:
            return DaemonState("running", pid, unit)
        if state in {"inactive", "failed"} and pid == 0 and not has_control:
            return DaemonState("stopped", unit=unit)
        if state in {"activating", "deactivating", "reloading", "refreshing"}:
            return DaemonState("transition", unit=unit)
        raise unknown()

    def _runtime_pids(self) -> set[int]:
        legacy = self.root / "configs" / "daemon" / "runtime"
        pids: set[int] = set()
        for directory in (self.management.runtime_path(self.root), legacy):
            for name in ("process.json", "supervisor.lock"):
                record = read_record(directory / name, unknown())
                if record is None:
                    continue
                pid = record.get("pid")
                if type(pid) is not int or pid <= 0 or record.get("root") != str(self.root):
                    raise unknown()
                if self.management._pid_alive(pid):
                    pids.add(pid)
        return pids

    def _confirm_systemd_owner(self, state: DaemonState) -> None:
        daemon = self.management._confirmed_daemon(self.root)
        pids = self._runtime_pids()
        if daemon:
            pids.add(int(daemon["pid"]))
        if pids - {state.pid} or (not daemon and self.management.daemon_reachable(self.root)):
            raise LinuxUpdateError("service_runtime_conflict", "O controle local do daemon não corresponde ao serviço do systemd.")

    def inspect(self) -> DaemonState:
        unit = self._unit()
        if unit is not None:
            state = self._systemd_state(unit)
            if state.status == "transition":
                raise LinuxUpdateError("service_transition", "O serviço do daemon está em transição. Aguarde um estado estável.")
            self._confirm_systemd_owner(state)
            return state
        daemon = self.management._confirmed_daemon(self.root)
        pids = self._runtime_pids()
        if daemon and pids <= {int(daemon["pid"])}:
            return DaemonState("running", int(daemon["pid"]))
        if daemon or pids or self.management.daemon_reachable(self.root):
            raise unknown()
        return DaemonState("stopped" if self.management.is_installed(self.root) else "absent")

    def _wait_systemd(self, unit: ServiceUnit, old_pid: int, action: str, deadline: float) -> None:
        while True:
            if self._unit() != unit:
                raise mismatched_unit()
            state = self._systemd_state(unit)
            if action == "stop" and state.status == "stopped" and not self.management._pid_alive(old_pid):
                self._confirm_systemd_owner(state)
                return
            if action == "start" and state.status == "running":
                daemon = self.management._confirmed_daemon(self.root)
                if (
                    daemon and int(daemon["pid"]) == state.pid
                    and daemon.get("setup_version") == self.management.SETUP_VERSION
                    and daemon.get("configuration_revision") == self.management.configuration_revision(self.root)
                ):
                    self._confirm_systemd_owner(state)
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if action == "start":
                    raise start_not_confirmed(self.management.UPDATE_DAEMON_READY_TIMEOUT)
                raise LinuxUpdateError("service_readiness_failed", "O systemd não confirmou o estado solicitado do daemon.")
            time.sleep(min(0.25, remaining))

    def control(self, action: str) -> None:
        state = self.inspect()
        if action == "stop" and state.status != "running":
            return
        if state.status == "absent":
            raise LinuxUpdateError("daemon_not_installed", "O daemon não está instalado nesta instância.")
        start_timeout = self.management.UPDATE_DAEMON_READY_TIMEOUT
        if state.unit is None:
            if action == "stop":
                ok, _ = self.management.stop_background(self.root)
                ok = ok and self.inspect().status != "running"
                error_message = "Não foi possível confirmar a parada do processo local do daemon."
            elif state.status == "running":
                ok, error_message = self.management._wait_for_daemon(self.root, timeout=start_timeout)
            else:
                ok, _ = self.management.start_background(self.root, timeout=start_timeout)
                error_message = (
                    "O processo local não confirmou a partida do daemon com a versão e a configuração atuais. "
                    "Consulte o diagnóstico do daemon antes de tentar novamente."
                )
            if not ok:
                raise LinuxUpdateError("service_readiness_failed", error_message)
            return
        start_deadline = time.monotonic() + start_timeout if action == "start" else None
        if action != "start" or state.status != "running":
            try:
                response = self._systemd(state.unit, action, timeout=start_timeout if action == "start" else 75)
            except subprocess.TimeoutExpired as error:
                if action == "start":
                    raise start_not_confirmed(start_timeout) from error
                raise unknown() from error
            except (OSError, subprocess.SubprocessError) as error:
                raise LinuxUpdateError("service_control_failed", "Não foi possível acionar o serviço no systemd.") from error
            if response.returncode:
                raise LinuxUpdateError("service_control_failed", "O systemd recusou a operação. A conta do painel precisa ter autorização para controlar este serviço.")
        deadline = start_deadline if start_deadline is not None else time.monotonic() + 30
        self._wait_systemd(state.unit, state.pid, action, deadline)


def failure(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def run(root: Path, action: str) -> dict:
    """Executa a ação fixa e devolve o mesmo envelope do helper do Windows."""
    from onmyoji_daemon import management
    from onmyoji_daemon.setup_initial import InitialSetupError, initial_installation_lock
    from onmyoji_daemon.state_layout import StateLayoutError, migrate_installation

    if action not in ACTIONS:
        return failure("invalid_action", "Operação de atualização Linux inválida.")
    lifecycle = LinuxLifecycle(root, management)
    try:
        if action == "inspect":
            return {"ok": True, "status": lifecycle.inspect().status}
        if action == "migrate":
            with initial_installation_lock(root):
                if lifecycle.inspect().status == "running":
                    return failure("service_still_running", "O daemon ainda está ativo. A migração do estado não foi iniciada.")
                migrate_installation(root)
        else:
            lifecycle.control(action)
        return {"ok": True}
    except (LinuxUpdateError, InitialSetupError) as error:
        return failure(error.code, str(error))
    except StateLayoutError as error:
        return failure("migration_failed", str(error))
    except (OSError, ValueError, RuntimeError):
        return failure("update_step_failed", "Não foi possível concluir esta etapa da atualização Linux.")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ACTIONS:
        result = failure("invalid_action", "Operação de atualização Linux inválida.")
    elif sys.platform != "linux":
        result = failure("unsupported_platform", "Esta operação de atualização exige Linux.")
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
