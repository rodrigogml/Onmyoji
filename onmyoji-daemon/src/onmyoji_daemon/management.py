"""Controle local e multiplataforma da instância do daemon.

Este módulo nunca procura processos pelo nome: todo recurso administrado precisa
conter o identificador e a raiz da instância que o criou.
"""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
import tomllib
import unicodedata
import uuid
import shutil
from collections.abc import Callable


from .rpc import RpcError, call
from .registry import SERVICES
from .instance import identity
from .supervisor import endpoint
from . import runtime as shared_runtime
from .state_layout import SETUP_VERSION, codex_home, daemon_runtime_path
from .linux_service import ServiceLimits, load_execution_profile, provision_account, recommended_limits, repair_permissions as repair_linux_permissions
from .config_publication import write_instance_text


UPDATE_DAEMON_READY_TIMEOUT = 300


def daemon_root(root: Path) -> Path: return root.resolve() / "configs" / "daemon"
def manifest_path(root: Path) -> Path: return daemon_root(root) / "daemon.toml"
def runtime_path(root: Path) -> Path: return daemon_runtime_path(root)
def process_path(root: Path) -> Path: return runtime_path(root) / "process.json"
def service_path(root: Path) -> Path: return daemon_root(root) / "service.json"
def runtime_configuration(root: Path) -> dict[str, str]:
    """Expõe a configuração central para compatibilidade dos chamadores."""
    return shared_runtime.configuration(root)


def daemon_python(root: Path) -> Path:
    return shared_runtime.python(root)


_VERSION_PROBE = """import sys
from importlib.metadata import version
def parsed(name): return tuple(int(part) for part in version(name).split('.')[:2])
assert sys.version_info >= (3, 11)
assert (42, 0) <= parsed('cryptography') < (47, 0)
"""
_CORE_RUNTIME_PROBE = _VERSION_PROBE + """
assert (3, 10) <= parsed('aiohttp') < (4, 0)
assert (4, 0) <= parsed('jsonschema') < (5, 0)
assert (7, 0) <= parsed('croniter') < (8, 0)
assert parsed('tzdata') >= (2024, 1)
assert (12, 1) <= parsed('Pillow') < (14, 0)
from jsonschema import Draft202012Validator, FormatChecker
from croniter import croniter
from PIL import Image
"""

# A manutenção verifica o transporte de push. Uma instância anterior ainda pode iniciar
# o daemon e entregar os avisos no portal antes de preparar essas bibliotecas.
_PUSH_IMPORTS = """
assert (2, 3) <= parsed('pywebpush') < (2, 4)
assert (1, 9) <= parsed('py-vapid') < (2, 0)
from pywebpush import WebPusher
from py_vapid import Vapid02
"""
WEB_PUSH_PROBE = _VERSION_PROBE + _PUSH_IMPORTS
_RUNTIME_PROBE = _CORE_RUNTIME_PROBE + _PUSH_IMPORTS


def _runtime_ready(executable: Path, *, include_push: bool = False) -> bool:
    if not executable.is_file(): return False
    probe = _RUNTIME_PROBE if include_push else _CORE_RUNTIME_PROBE
    try:
        result = subprocess.run([str(executable), "-I", "-B", "-c", probe], text=True, capture_output=True, check=False, timeout=10)
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def runtime_ready(root: Path) -> bool:
    """Informa se o ambiente privado possui as dependências do daemon."""
    return _runtime_ready(daemon_python(root))


def configuration_revision(root: Path) -> str:
    """Identifica o conteúdo efetivo da configuração da plataforma."""
    try: return hashlib.sha256(manifest_path(root).read_bytes()).hexdigest()
    except OSError: return ""


def applied_configuration_revision(root: Path) -> str:
    """Retorna a revisão registrada pelo supervisor ativo da instância."""
    info = running_process(root)
    return str(info.get("configuration_revision") or "") if info else ""


def runtime_requirements() -> list[str]:
    project = Path(__file__).resolve().parents[2]
    metadata = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = list(metadata["project"]["dependencies"])
    if os.name == "nt": requirements.extend(metadata["project"].get("optional-dependencies", {}).get("windows", []))
    if not requirements or any(not isinstance(value, str) for value in requirements): raise ValueError
    return requirements


def pip_invocation(executable: Path, arguments: list[str]) -> list[str]:
    """Monta a chamada do pip sem acionar a consulta WMI defeituosa do Windows."""
    if os.name != "nt": return [str(executable), "-m", "pip", *arguments]
    # pip importa Rich, que chama platform.system(). No Python 3.12 essa chamada
    # consulta WMI e pode bloquear. A plataforma já é conhecida neste subprocesso.
    wrapper = "import platform, runpy; platform.system = lambda: 'Windows'; runpy.run_module('pip', run_name='__main__')"
    return [str(executable), "-c", wrapper, *arguments]


def ensure_runtime(root: Path, show_progress: bool = False, allow_install: bool = True, repair: bool = False, *, use_sudo: bool = False) -> tuple[bool, str]:
    """Prepara o runtime; ``use_sudo`` autoriza somente a instalação global do pip."""
    try:
        executable = daemon_python(root)
        if _runtime_ready(executable, include_push=allow_install) and (not repair or not allow_install):
            return True, "Runtime Python do Shikigami está pronto."
        if not allow_install:
            return False, "O runtime Python do Shikigami não possui os componentes necessários. Use a manutenção para instalá-los."
        installation_options = {"use_sudo": True} if use_sudo else {}
        message = shared_runtime.ensure(root, runtime_requirements(), _RUNTIME_PROBE, print if show_progress else None, **installation_options)
        return True, message
    except (OSError, ValueError, tomllib.TOMLDecodeError, shared_runtime.RuntimeError) as error:
        return False, str(error)


def _write_json(root: Path, path: Path, value: dict) -> None:
    write_instance_text(root, path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError): return {}


def instance_label(root: Path) -> str:
    return identity(root)


def normalized_service_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")[:128].rstrip("-") or "shikigami"


def default_service_name(root: Path) -> str: return normalized_service_name(instance_label(root))
def default_service_description(root: Path) -> str: return f"Shikigami {instance_label(root)} Daemon"


def is_installed(root: Path) -> bool:
    return manifest_path(root).is_file()


def prepare_instance(root: Path) -> tuple[bool, str]:
    from .execution_gateway.execution_policy import ensure_policy

    ensure_policy(root)
    path = manifest_path(root)
    created = not path.exists()
    if created:
        instance_id = uuid.uuid4().hex
        write_instance_text(root, path, "\n".join([
            "schema_version = 1",
            f"instance_id = {json.dumps(instance_id)}",
            f"instance_name = {json.dumps(instance_label(root), ensure_ascii=False)}",
            "",
            "[app_server]",
            "enabled = false",
            "idle_timeout_seconds = 1800",
            "",
            "[instructions]",
            "enabled = true",
            'shikigami_file = "instructions.md"',
            "",
        ]))
    return True, "Manifesto do daemon preparado." if created else "Manifesto do daemon já existe."


def install_instance(root: Path, show_progress: bool = False) -> tuple[bool, str]:
    created, message = prepare_instance(root)
    if not created: return False, message
    ready, message = ensure_runtime(root, show_progress=show_progress)
    if not ready: return False, message
    return True, "Daemon instalado. " + message


def remove_instance(root: Path) -> tuple[bool, str]:
    if not is_installed(root): return True, "Daemon não está instalado nesta instância."
    if running_process(root): return False, "Finalize primeiro o processo local do daemon."
    if service_path(root).exists(): return False, "Remova primeiro o serviço do sistema operacional."
    target = daemon_root(root)
    # O diretório é fixo sob configs locais; nenhum outro alvo é aceito.
    if target.name != "daemon" or target.parent != root.resolve() / "configs": return False, "Alvo de remoção inválido."
    shutil.rmtree(target)
    return True, "Daemon, configurações e estado local removidos."


def installed_metadata(root: Path) -> dict:
    import tomllib
    try: return tomllib.loads(manifest_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def set_enabled(root: Path, service: str, enabled: bool) -> tuple[bool, str]:
    if not is_installed(root): return False, "Instale primeiro o daemon desta instância."
    if service not in SERVICES: return False, "Serviço não registrado."
    if enabled and service in {"mini-apps", "callbacks", "gateway"}:
        ready, message = ensure_runtime(root, allow_install=False)
        if not ready: return False, message
    path = daemon_root(root) / "services.json"; values = _read_json(path)
    values.setdefault(service, {})["enabled"] = enabled
    _write_json(root, path, values)
    if daemon_reachable(root):
        try:
            host, port, token = endpoint(root); call(host, port, token, "enable" if enabled else "disable", {"service": service})
        except Exception: pass
    label = SERVICES[service].description
    return True, f"{label} habilitado." if enabled else f"{label} desabilitado."


def _pid_alive(pid: int) -> bool:
    if pid <= 0: return False
    if os.name == "nt":
        from .windows_update_service import _pid_alive as windows_pid_alive

        return windows_pid_alive(pid)
    try: os.kill(pid, 0)
    except PermissionError: return True
    except OSError: return False
    if sys.platform.startswith("linux"):
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z": return False
        except (OSError, IndexError): pass
    return True


def running_process(root: Path) -> dict | None:
    info = _read_json(process_path(root))
    if not info or str(info.get("root")) != str(root.resolve()): return None
    try: pid = int(info.get("pid", 0))
    except (TypeError, ValueError): return None
    return info if _pid_alive(pid) else None


def daemon_reachable(root: Path) -> bool:
    try:
        host, port, token = endpoint(root)
        return call(host, port, token, "ping", timeout=0.5).get("service") == "onmyoji-daemon"
    except Exception: return False


def _daemon_identity(root: Path) -> dict | None:
    """Lê a identidade de inicialização sem confundir PID com uma nova execução."""
    try:
        directory = root.resolve()
        path = process_path(directory).resolve(strict=True)
        if not path.is_relative_to(directory) or not path.is_file():
            return None
    except (OSError, RuntimeError):
        return None
    info = _read_json(path)
    if str(info.get("root")) != str(directory) or not info.get("instance"): return None
    try:
        if int(info.get("pid", 0)) <= 0: return None
    except (TypeError, ValueError): return None
    return info


def _confirmed_daemon(root: Path) -> dict | None:
    """Exige que o RPC autenticado responda pela identidade publicada no disco."""
    info = _daemon_identity(root)
    if not info: return None
    try:
        reply = call(*endpoint(root), "ping", timeout=0.5)
        if not isinstance(reply, dict): return None
        if (
            reply.get("service") == "onmyoji-daemon"
            and reply.get("root") == str(root.resolve())
            and reply.get("instance") == info["instance"]
            and int(reply.get("pid", 0)) == int(info["pid"])
            and reply.get("setup_version") == info.get("setup_version")
            and reply.get("configuration_revision") == info.get("configuration_revision")
        ):
            return info
    except (OSError, ValueError, TypeError, KeyError, RuntimeError): pass
    return None


def _service_main_pid(root: Path) -> int | None:
    """Consulta o PID do gestor; zero significa parado, None significa não confirmado."""
    info = service_info(root)
    if not info.get("name"): return None
    name = str(info["name"])
    if os.name == "nt":
        from .windows_update_service import WindowsUpdateServiceError, _query_status

        try:
            return _query_status(name).pid
        except WindowsUpdateServiceError:
            return None

    command = _systemctl(str(info.get("scope") or "system"), "show", "--property=MainPID", "--value", name)
    try:
        value = subprocess.run(command, text=True, capture_output=True, check=False, timeout=5)
        if value.returncode: return None
        pid = int(value.stdout.strip())
        return pid if pid >= 0 else None
    except (OSError, subprocess.SubprocessError, ValueError): return None


def _wait_for_daemon(root: Path, *, previous: dict | None = None, service: bool = False, timeout: float = 30) -> tuple[bool, str]:
    """Confirma nova execução, versão, configuração e vínculo com o serviço.

    ``previous`` impede que uma resposta do supervisor anterior satisfaça um
    reinício. O UUID permite distinguir execuções mesmo com reutilização de PID.
    """
    previous = previous or {}
    deadline = time.monotonic() + timeout
    detail = "O controle local não confirmou a identidade do daemon."
    while True:
        current = _confirmed_daemon(root)
        if current:
            pid = int(current["pid"])
            old_pids = {int(previous.get(key) or 0) for key in ("pid", "service_pid")}
            if previous.get("instance") == current["instance"]:
                detail = "O daemon anterior continua respondendo; o reinício não foi confirmado."
            elif not previous.get("instance") and pid in old_pids:
                detail = "O PID do serviço não mudou e a identidade anterior não pôde ser comparada."
            elif any(old_pid > 0 and old_pid != pid and _pid_alive(old_pid) for old_pid in old_pids):
                detail = "O processo anterior do daemon ainda não foi encerrado."
            elif current.get("setup_version") != SETUP_VERSION:
                detail = "O daemon respondeu com uma versão diferente do setup; consulte o runtime e o serviço registrado."
            elif current.get("configuration_revision") != configuration_revision(root):
                detail = "O daemon respondeu com uma configuração anterior à configuração salva."
            elif service and _service_main_pid(root) != pid:
                detail = "O daemon que respondeu não pertence ao PID do serviço registrado; pode haver um processo fora do serviço."
            elif service and not service_is_active(root):
                detail = "O gestor não confirmou o serviço ativo."
            else:
                label = "Serviço do daemon" if service else "Daemon local"
                return True, f"{label} {'reiniciado' if previous else 'iniciado'} e confirmado · PID {pid} · execução {current['instance']}."
        remaining = deadline - time.monotonic()
        if remaining <= 0: return False, detail + " Consulte o diagnóstico do daemon."
        time.sleep(min(0.2, remaining))


def _wait_for_daemon_stopped(root: Path, previous: dict | None = None, *, service: bool = False, timeout: float = 30) -> tuple[bool, str]:
    """Confirma a saída do processo anterior e a ausência de controle RPC ativo."""
    previous = previous or {}
    old_pids = {int(previous.get(key) or 0) for key in ("pid", "service_pid")}
    deadline = time.monotonic() + timeout
    while True:
        alive = any(pid > 0 and _pid_alive(pid) for pid in old_pids)
        if not alive and not running_process(root) and not daemon_reachable(root):
            if not service or (_service_main_pid(root) == 0 and not service_is_active(root)):
                return True, "Serviço do daemon parado e confirmado." if service else "Processo do daemon encerrado e confirmado."
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, "A parada do daemon não foi confirmada: o processo, o controle local ou o serviço ainda está ativo ou indisponível para verificação."
        time.sleep(min(0.2, remaining))


def daemon_status(root: Path) -> dict:
    """Distingue atividade do gestor e disponibilidade do controle local."""
    service = bool(service_info(root) or service_path(root).exists())
    process = running_process(root)
    reachable = daemon_reachable(root)
    service_active = bool(service and service_is_active(root))
    return {"mode": "service" if service else "process", "active": bool(service_active or process or reachable), "service_active": service_active, "reachable": reachable, "process": process}


def supervised_caller(root: Path) -> bool:
    """Identifica o próprio supervisor e os processos que herdaram sua identidade."""
    current = _daemon_identity(root)
    if not current:
        return False
    pid = str(current["pid"])
    return pid in {str(os.getpid()), os.environ.get("ONMYOJI_SUPERVISOR_PID")} and _pid_alive(int(pid))


def request_daemon_restart(root: Path, *, migrate: bool = False) -> tuple[bool, str]:
    """Solicita o reinício por RPC e confirma somente que a operação foi aceita."""
    try:
        reply = call(*endpoint(root), "daemon.restart", {"migrate": migrate}, timeout=10)
    except RpcError as error:
        if error.code == "rpc_method_not_found":
            return False, "O supervisor atual ainda não oferece reinício independente. Use o painel ou um terminal independente."
        return False, str(error)
    except (OSError, ValueError, KeyError):
        return False, "O daemon está indisponível para receber o pedido de reinício."
    if not isinstance(reply, dict) or reply.get("state") != "accepted":
        return False, "O daemon não confirmou a entrega do pedido de reinício."
    return True, "Reinício aceito. Consulte daemon-status para confirmar a nova execução."


def daemon_action(root: Path, action: str, use_sudo: bool = False) -> tuple[bool, str]:
    """Centraliza o ciclo de vida; um serviço registrado nunca usa o motor local."""
    if action not in {"start", "stop", "restart", "force"}: return False, "Ação do daemon inválida."
    try:
        if service_info(root) or service_path(root).exists():
            return service_action(root, action, use_sudo=use_sudo)
        if action == "start": return start_background(root)
        if action in {"stop", "force"}: return stop_background(root, force=action == "force")
        if supervised_caller(root): return request_daemon_restart(root)
        previous = _daemon_identity(root)
        stopped, message = stop_background(root)
        if not stopped: return False, message
        started, message = start_background(root, timeout=UPDATE_DAEMON_READY_TIMEOUT)
        if not started: return False, message
        return _wait_for_daemon(root, previous=previous)
    except (OSError, subprocess.SubprocessError) as error:
        operation = {"start": "iniciar", "stop": "parar", "restart": "reiniciar", "force": "finalizar"}[action]
        return False, f"Não foi possível {operation} o daemon: {error}"


def start_background(root: Path, *, timeout: float | None = None) -> tuple[bool, str]:
    """Inicia o processo local. Um prazo explícito inclui a preparação do runtime."""
    deadline = time.monotonic() + timeout if timeout is not None else None
    if not is_installed(root): return False, "Instale primeiro o daemon desta instância."
    if service_path(root).exists(): return False, "O serviço do sistema operacional está instalado; gerencie-o no submenu Serviço."
    if daemon_reachable(root) or running_process(root): return False, "Já existe um daemon em execução nesta instância."
    ready, message = ensure_runtime(root, allow_install=False)
    if not ready: return False, message
    source = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(source) + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
    command = [str(daemon_python(root)), "-m", "onmyoji_daemon.cli", "--onmyoji-root", str(root.resolve()), "run"]
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if os.name == "nt" else 0
    with open(os.devnull, "w", encoding="utf-8") as sink:
        subprocess.Popen(command, cwd=str(root), env=environment, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, creationflags=flags, start_new_session=os.name != "nt")
    remaining = 8 if deadline is None else max(0.0, deadline - time.monotonic())
    return _wait_for_daemon(root, timeout=remaining)


def _rpc(root: Path, method: str) -> tuple[bool, str]:
    try:
        host, port, token = endpoint(root); call(host, port, token, method, timeout=4)
        return True, "Solicitação entregue ao daemon."
    except Exception as error: return False, f"Daemon indisponível: {error}"


def stop_background(root: Path, force: bool = False, *, timeout: float = 8) -> tuple[bool, str]:
    if service_path(root).exists(): return False, "O serviço do sistema operacional está instalado; gerencie-o no submenu Serviço."
    info = running_process(root)
    if not info:
        if daemon_reachable(root): return False, "O daemon responde, mas seu processo não pôde ser identificado. Consulte o diagnóstico antes de pará-lo."
        return True, "Nenhum processo local do daemon está em execução."
    pid = int(info["pid"])
    if not force:
        ok, message = _rpc(root, "shutdown")
        if ok:
            return _wait_for_daemon_stopped(root, info, timeout=timeout)
        return False, message
    if os.name == "nt": result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], text=True, capture_output=True, check=False)
    else: result = subprocess.run(["kill", "-KILL", str(pid)], text=True, capture_output=True, check=False)
    if result.returncode: return False, (result.stderr or result.stdout).strip()
    return _wait_for_daemon_stopped(root, info, timeout=timeout)


def service_info(root: Path) -> dict: return _read_json(service_path(root))


def _systemctl(scope: str, *arguments: str) -> list[str]:
    return ["systemctl", *( ["--user"] if scope == "user" else []), *arguments]


def _systemd_quote(value: str | Path) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _systemd_path(value: str | Path) -> str:
    """Serializa um path para diretivas que não removem aspas externas."""
    rendered: list[str] = []
    for character in str(value):
        if character == "%":
            rendered.append("%%")
        elif character.isascii() and (character.isalnum() or character in "/._-+"):
            rendered.append(character)
        elif not character.isascii():
            rendered.append(character)
        else:
            rendered.append(f"\\x{ord(character):02x}")
    return "".join(rendered)


def _systemd_unit(root: Path, executable: str, source: Path, description: str, scope: str, run_as_user: str, run_as_group: str, *, workspace: Path | None = None, home: Path | None = None, isolated: bool = False, limits: ServiceLimits | None = None) -> str:
    """Gera uma unit sem depender do shell e preservando paths com espaços."""
    resolved_root = root.resolve()
    service = ["[Service]", "Type=simple", f"WorkingDirectory={_systemd_path(resolved_root)}", f"Environment={_systemd_quote('PYTHONPATH=' + str(source))}", f"Environment={_systemd_quote('CODEX_HOME=' + str(codex_home(resolved_root)))}", f"Environment={_systemd_quote('ONMYOJI_ROOT=' + str(resolved_root))}"]
    if scope == "system" and run_as_user: service.append(f"User={run_as_user}")
    if scope == "system" and run_as_group: service.append(f"Group={run_as_group}")
    if home: service.append(f"Environment={_systemd_quote('HOME=' + str(home))}")
    if isolated:
        writable = [home, resolved_root, workspace.resolve() if workspace else None]
        service.extend([
            "UMask=0007", "ProtectSystem=strict", "ProtectHome=tmpfs", "PrivateTmp=yes", "NoNewPrivileges=yes",
            "CapabilityBoundingSet=", "AmbientCapabilities=", "RestrictSUIDSGID=yes", "LockPersonality=yes",
            "ProtectControlGroups=yes", "ProtectKernelModules=yes", "ProtectKernelTunables=yes", "ProtectKernelLogs=yes",
            "ProtectClock=yes", "ProtectHostname=yes",
            *(f"BindPaths={_systemd_path(path)}" for path in writable if path),
            *(f"ReadWritePaths={_systemd_path(path)}" for path in writable if path),
        ])
    service.extend((limits or ServiceLimits()).systemd_lines())
    service.extend([f"ExecStart={_systemd_quote(executable)} -m onmyoji_daemon.cli --onmyoji-root {_systemd_quote(resolved_root)} run", "Restart=on-failure", "RestartSec=3"])
    return "\n".join(["[Unit]", f"Description={description}", "Wants=network-online.target", "After=network-online.target", "", *service, "", "[Install]", "WantedBy=default.target" if scope == "user" else "WantedBy=multi-user.target", ""])


def _systemd_analyze_command(scope: str, *arguments: str | Path) -> list[str]:
    analyzer = shutil.which("systemd-analyze")
    return [str(analyzer), *(["--user"] if scope == "user" else []), *(str(argument) for argument in arguments)] if analyzer else []


def _systemd_verify_command(scope: str, unit: Path) -> list[str]:
    return _systemd_analyze_command(scope, "verify", unit)


def _verify_systemd_unit(root: Path, name: str, content: str, scope: str) -> tuple[bool, str]:
    """Valida a unit em tmp/ antes de tocar a configuração do sistema."""
    command_available = shutil.which("systemd-analyze")
    if not command_available:
        return False, "systemd-analyze não está disponível para validar a unit antes da instalação."
    directory = root.resolve() / "tmp" / "systemd-validation"
    candidate = directory / f"{name}.service"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        candidate.write_text(content, encoding="utf-8", newline="\n")
        environment = dict(os.environ); environment["LC_ALL"] = "C"
        checked = subprocess.run(_systemd_verify_command(scope, candidate), text=True, encoding="utf-8", errors="replace", capture_output=True, env=environment, check=False)
    except OSError as error:
        return False, f"Não foi possível validar a unit systemd: {error}"
    finally:
        candidate.unlink(missing_ok=True)
        try: directory.rmdir()
        except OSError: pass
    detail = (checked.stderr or checked.stdout).strip()
    return checked.returncode == 0, detail or ("Unit systemd validada." if checked.returncode == 0 else "systemd-analyze rejeitou a unit sem fornecer detalhes.")


def _rollback_systemd_unit(unit: Path, scope: str, name: str, prefix: list[str]) -> None:
    """Remove somente a unit recém-criada e atualiza o catálogo após uma falha."""
    subprocess.run([*prefix, *_systemctl(scope, "disable", name)], text=True, capture_output=True, check=False)
    if prefix:
        subprocess.run([*prefix, "rm", "-f", str(unit)], text=True, capture_output=True, check=False)
    else:
        unit.unlink(missing_ok=True)
    subprocess.run([*prefix, *_systemctl(scope, "daemon-reload")], text=True, capture_output=True, check=False)


def prepare_windows_service_host(root: Path) -> tuple[bool, str]:
    """Posiciona o host pywin32 onde o Python reconhece corretamente o venv."""
    executable = daemon_python(root); scripts = executable.parent; environment = scripts.parent; site_packages = environment / "Lib" / "site-packages"
    service_source = next((candidate for candidate in (site_packages / "win32" / "pythonservice.exe", environment / "pythonservice.exe") if candidate.is_file()), None)
    dlls = list((site_packages / "pywin32_system32").glob("pywintypes*.dll"))
    try:
        base_home = next(Path(line.split("=", 1)[1].strip()) for line in (environment / "pyvenv.cfg").read_text(encoding="utf-8").splitlines() if line.lower().startswith("home ="))
    except (OSError, StopIteration):
        return False, "Não foi possível identificar o Python-base do ambiente dedicado. Recrie o runtime do daemon."
    python_dlls = list(base_home.glob("python*.dll"))
    if not executable.is_file() or service_source is None or not dlls or not python_dlls:
        return False, "O runtime não possui os arquivos do pywin32 necessários ao Serviço do Windows. Reinstale/valide o runtime do daemon."
    try:
        shutil.copy2(service_source, scripts / "pythonservice.exe")
        for dll in [*dlls, *python_dlls]: shutil.copy2(dll, scripts / dll.name)
    except OSError as error:
        return False, f"Não foi possível preparar o host do Serviço do Windows: {error}"
    return True, "Host do Serviço do Windows preparado no ambiente dedicado."


def configure_windows_service_account(root: Path, account: str, password: str = "") -> tuple[bool, str]:
    """Atualiza a conta de logon sem expor a senha na linha de comando."""
    if os.name != "nt": return False, "A conta de serviço é configurável por este comando somente no Windows."
    info = service_info(root)
    if not info: return False, "Serviço do sistema operacional não está instalado para esta instância."
    configured, detail = _set_windows_service_account(str(info["name"]), account, password)
    if not configured:
        return False, detail
    info["run_as_user"] = detail
    _write_json(root, service_path(root), info)
    return True, f"Conta do serviço atualizada para {detail}. Reinicie o serviço para aplicar a alteração."


def _set_windows_service_account(name: str, account: str, password: str) -> tuple[bool, str]:
    selected = account.strip()
    if not selected: return False, "Informe a conta do Windows que executará o serviço."
    local_system = selected.casefold() == "localsystem"
    if not local_system and not password: return False, "Informe a senha da conta do Windows; ela não será armazenada pelo Onmyōji."
    try:
        import win32service
        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            service = win32service.OpenService(manager, name, win32service.SERVICE_CHANGE_CONFIG)
            try:
                win32service.ChangeServiceConfig(
                    service, win32service.SERVICE_NO_CHANGE, win32service.SERVICE_NO_CHANGE,
                    win32service.SERVICE_NO_CHANGE, None, None, 0, None,
                    None if local_system else selected, None if local_system else password, None,
                )
            finally:
                win32service.CloseServiceHandle(service)
        finally:
            win32service.CloseServiceHandle(manager)
    except Exception as error:
        return False, f"Não foi possível alterar a conta do Serviço do Windows: {error}"
    return True, "LocalSystem" if local_system else selected


def _install_windows_service(
    root: Path, name: str, description: str, executable: str, account: str, password: str,
    update_account: str, progress: Callable[[str], None] | None,
) -> tuple[bool, str]:
    from .windows_update_service import WindowsUpdateServiceError, provision_service_control, resolve_service_operator

    try:
        operator = resolve_service_operator(update_account)
    except WindowsUpdateServiceError as error:
        return False, str(error)
    if progress:
        progress("Preparando o host do Serviço do Windows.")
    host_ready, detail = prepare_windows_service_host(root)
    if not host_ready:
        return False, detail
    source = str(Path(__file__).resolve().parents[1])
    environment = dict(os.environ)
    environment["PYTHONPATH"] = source + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
    command = [executable, "-m", "onmyoji_daemon.windows_service", "--service-name", name, "--onmyoji-root", str(root)]
    if progress:
        progress("Registrando o serviço no sistema operacional.")
    try:
        created = subprocess.run([*command, "--startup", "auto", "install"],
                                 text=True, capture_output=True, env=environment, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False, "Não foi possível registrar o Serviço do Windows. Confira as permissões administrativas e o estado do serviço."
    if created.returncode != 0:
        return False, (created.stderr or created.stdout).strip() or "O Windows recusou o registro do serviço."

    run_as = account.strip() or "LocalSystem"
    try:
        if run_as.casefold() != "localsystem":
            if progress:
                progress("Configurando a conta Windows de execução do serviço.")
            configured, detail = _set_windows_service_account(name, run_as, password)
            if not configured:
                raise RuntimeError(detail)
        if progress:
            progress("Configurando a partida e a parada do serviço pelo painel.")
        provision_service_control(root, operator, registered_name=name)
        _write_json(root, service_path(root), {
            "schema_version": 3, "name": name, "description": description, "root": str(root),
            "platform": "Windows", "scope": "system", "run_as_user": "LocalSystem" if run_as.casefold() == "localsystem" else run_as,
            "run_as_group": "", "isolated": False, "installer_user": "", "installer_access": False,
            "workspace": "", "home": "", "resource_limits": {},
        })
    except (OSError, RuntimeError, ValueError) as error:
        try:
            rollback = subprocess.run([*command, "remove"], text=True, capture_output=True, env=environment, check=False, timeout=60)
        except (OSError, subprocess.SubprocessError):
            rollback = None
        detail = str(error)
        if rollback is None or rollback.returncode != 0:
            return False, f"{detail} O Windows não confirmou a remoção do registro incompleto do serviço {name}."
        return False, f"{detail} A instalação do serviço {name} foi desfeita."
    return True, f"Serviço {name} instalado com controle de atualização remota."


def install_service(root: Path, name: str, description: str, scope: str = "system", run_as_user: str = "", run_as_group: str = "", use_sudo: bool = False, windows_account: str = "", windows_password: str = "", progress: Callable[[str], None] | None = None, *, windows_update_account: str = "", isolate_linux: bool = False, installer_user: str = "", installer_access: bool = True, workspace: str = "", resource_limits: dict[str, object] | None = None) -> tuple[bool, str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", name): return False, "O nome do serviço contém caracteres inválidos. Use letras, números, ponto, _, @ ou -."
    if not description.strip() or any(character in description for character in "\r\n"): return False, "A descrição do serviço deve ocupar uma única linha não vazia."
    if not is_installed(root): return False, "Instale primeiro o daemon desta instância."
    if service_path(root).exists(): return False, "Já existe um serviço instalado para esta instância."
    if running_process(root): return False, "Finalize o processo local antes de instalar o serviço."
    ready, message = ensure_runtime(root, allow_install=False)
    if not ready: return False, message
    executable = str(daemon_python(root))
    try: limits = ServiceLimits.from_mapping(resource_limits) if resource_limits is not None else recommended_limits()
    except (TypeError, ValueError) as error: return False, str(error)
    service_home: Path | None = None
    if os.name == "nt":
        if scope != "system": return False, "O Windows Service é sempre instalado no escopo do sistema operacional."
        return _install_windows_service(root.resolve(), name, description, executable, windows_account, windows_password,
                                        windows_update_account, progress)
    else:
        if not shutil.which("systemctl"): return False, "systemd não está disponível neste sistema."
        if scope not in {"user", "system"}: return False, "Escopo de serviço inválido."
        workspace_path = Path(workspace).expanduser().resolve() if workspace else None
        if isolate_linux:
            if scope != "system": return False, "A identidade Linux dedicada exige um serviço de sistema."
            if not run_as_user or not installer_user or workspace_path is None:
                return False, "Informe conta dedicada, usuário instalador e workspace para habilitar o isolamento."
            execution_profile = load_execution_profile(root)
            if execution_profile.get("mode") != "dedicated" or execution_profile.get("validated") is not True or execution_profile.get("account") != run_as_user or Path(str(execution_profile.get("workspace") or "")).resolve() != workspace_path:
                return False, "A conta dedicada ainda não foi validada pelo setup para esta instância e workspace."
            prepared, detail, service_home = provision_account(run_as_user, installer_user, root, workspace_path, use_sudo, progress, share_with_installer=installer_access)
            if not prepared: return False, detail
            run_as_group = run_as_user
        elif scope == "user":
            service_home = Path.home()
        unit = (Path.home() / ".config" / "systemd" / "user" if scope == "user" else Path("/etc/systemd/system")) / f"{name}.service"
        source = Path(__file__).resolve().parents[1]
        content = _systemd_unit(root, executable, source, description, scope, run_as_user, run_as_group, workspace=workspace_path, home=service_home, isolated=isolate_linux, limits=limits)
        verified, verification_detail = _verify_systemd_unit(root, name, content, scope)
        if not verified: return False, "A unit systemd foi rejeitada antes da instalação:\n" + verification_detail
        elevated = scope == "system" and getattr(os, "geteuid", lambda: 0)() != 0
        if elevated and not use_sudo: return False, "A instalação de serviço do sistema exige confirmação de sudo."
        if elevated and not shutil.which("sudo"): return False, "sudo não está disponível. Execute o setup como root ou use su para obter uma sessão administrativa."
        if unit.exists(): return False, f"A unit {unit} já existe e não será sobrescrita sem remoção explícita."
        try:
            if elevated:
                written = subprocess.run(["sudo", "tee", str(unit)], input=content, text=True, capture_output=True, check=False)
                if written.returncode != 0: return False, (written.stderr or written.stdout).strip() or "sudo não autorizou a gravação da unit."
            else:
                unit.parent.mkdir(parents=True, exist_ok=True); unit.write_text(content, encoding="utf-8")
        except OSError as error:
            privilege = "sudo" if scope == "system" else "permissão para o diretório do usuário"
            return False, f"Não foi possível gravar {unit}; execute o setup com {privilege}: {error}"
        command_prefix = ["sudo"] if elevated else []
        reloaded = subprocess.run([*command_prefix, *_systemctl(scope, "daemon-reload")], text=True, capture_output=True, check=False)
        if reloaded.returncode != 0:
            _rollback_systemd_unit(unit, scope, name, command_prefix)
            return False, (reloaded.stderr or reloaded.stdout).strip()
        loaded = subprocess.run([*command_prefix, *_systemctl(scope, "show", name, "--property=LoadState", "--value")], text=True, capture_output=True, check=False)
        if loaded.returncode != 0 or loaded.stdout.strip() != "loaded":
            verification = subprocess.run(_systemd_verify_command(scope, unit), text=True, encoding="utf-8", errors="replace", capture_output=True, env={**os.environ, "LC_ALL": "C"}, check=False)
            detail = (verification.stderr or verification.stdout or loaded.stderr or loaded.stdout).strip() or "O systemd não carregou a unit recém-instalada."
            _rollback_systemd_unit(unit, scope, name, command_prefix)
            return False, detail
        enabled = subprocess.run([*command_prefix, *_systemctl(scope, "enable", name)], text=True, capture_output=True, check=False)
        if enabled.returncode != 0:
            _rollback_systemd_unit(unit, scope, name, command_prefix)
            return False, (enabled.stderr or enabled.stdout).strip()
    configured_user = windows_account or run_as_user or ("LocalSystem" if os.name == "nt" else "")
    service_state = {"schema_version": 3, "name": name, "description": description, "root": str(root.resolve()), "platform": platform.system(), "scope": scope, "run_as_user": configured_user, "run_as_group": run_as_group, "isolated": isolate_linux, "installer_user": installer_user if isolate_linux else "", "installer_access": installer_access if isolate_linux else False, "workspace": workspace if isolate_linux else "", "home": str(service_home) if service_home else "", "resource_limits": limits.mapping() if os.name != "nt" else {}}
    if os.name != "nt" and isolate_linux and not installer_access and getattr(os, "geteuid", lambda: 0)() != 0:
        written = subprocess.run(["sudo", "tee", str(service_path(root))], input=json.dumps(service_state, ensure_ascii=False, indent=2) + "\n", text=True, capture_output=True, check=False)
        if written.returncode != 0: return False, (written.stderr or written.stdout).strip() or "Não foi possível registrar o serviço na instância isolada."
        owned = subprocess.run(["sudo", "chown", f"{run_as_user}:{run_as_group}", str(service_path(root))], text=True, capture_output=True, check=False)
        if owned.returncode != 0: return False, (owned.stderr or owned.stdout).strip() or "Não foi possível atribuir o registro à conta isolada."
    else:
        _write_json(root, service_path(root), service_state)
    return True, f"Serviço {name} instalado."


def _service_elevation(info: dict, use_sudo: bool) -> tuple[bool, list[str], str]:
    elevated = str(info.get("scope") or "system") == "system" and getattr(os, "geteuid", lambda: 0)() != 0
    if elevated and not use_sudo: return False, [], "A operação deste serviço de sistema exige confirmação de sudo."
    if elevated and not shutil.which("sudo"): return False, [], "sudo não está disponível."
    return True, ["sudo"] if elevated else [], ""


def configure_service_resources(root: Path, values: dict[str, object], use_sudo: bool = False) -> tuple[bool, str]:
    """Grava limites em um drop-in, preservando a unit principal e a identidade."""
    if os.name == "nt": return False, "Limites systemd estão disponíveis somente no Linux."
    info = service_info(root)
    if not info: return False, "Serviço do sistema operacional não está instalado para esta instância."
    try: limits = ServiceLimits.from_mapping(values)
    except (TypeError, ValueError) as error: return False, str(error)
    allowed, prefix, detail = _service_elevation(info, use_sudo)
    if not allowed: return False, detail
    name, scope = str(info["name"]), str(info.get("scope") or "system")
    directory = (Path.home() / ".config" / "systemd" / "user" if scope == "user" else Path("/etc/systemd/system")) / f"{name}.service.d"
    path = directory / "20-onmyoji-resources.conf"
    content = "\n".join(["[Service]", "CPUQuota=", "MemoryHigh=", "MemoryMax=", "MemorySwapMax=", "TasksMax=", "IOWeight=", "PrivateDevices=no", *limits.systemd_lines(), ""])
    if prefix:
        created = subprocess.run([*prefix, "mkdir", "-p", str(directory)], text=True, capture_output=True, check=False)
        if created.returncode != 0: return False, (created.stderr or created.stdout).strip()
        written = subprocess.run([*prefix, "tee", str(path)], input=content, text=True, capture_output=True, check=False)
        if written.returncode != 0: return False, (written.stderr or written.stdout).strip()
    else:
        try: directory.mkdir(parents=True, exist_ok=True); path.write_text(content, encoding="utf-8")
        except OSError as error: return False, f"Não foi possível gravar {path}: {error}"
    reloaded = subprocess.run([*prefix, *_systemctl(scope, "daemon-reload")], text=True, capture_output=True, check=False)
    if reloaded.returncode != 0: return False, (reloaded.stderr or reloaded.stdout).strip()
    info["resource_limits"] = limits.mapping(); _write_json(root, service_path(root), info)
    return True, "Limites atualizados; reinicie o serviço para aplicá-los aos processos em execução."


def repair_service_permissions(root: Path, use_sudo: bool = False, progress: Callable[[str], None] | None = None,
                               *, windows_update_account: str = "") -> tuple[bool, str]:
    if os.name == "nt":
        from .windows_update_service import WindowsUpdateServiceError, provision_service_control

        if progress:
            progress("Reaplicando o controle de atualização remota ao serviço registrado.")
        try:
            provision_service_control(root, windows_update_account)
        except WindowsUpdateServiceError as error:
            return False, str(error)
        return True, "Permissões de atualização remota do serviço reaplicadas."
    return repair_linux_permissions(root, service_info(root), use_sudo, progress)


def service_security(root: Path, use_sudo: bool = False) -> tuple[bool, str]:
    if os.name == "nt" or not shutil.which("systemd-analyze"): return False, "systemd-analyze não está disponível."
    info = service_info(root)
    if not info: return False, "Serviço do sistema operacional não está instalado para esta instância."
    allowed, prefix, detail = _service_elevation(info, use_sudo)
    if not allowed: return False, detail
    scope = str(info.get("scope") or "system")
    value = subprocess.run([*prefix, *_systemd_analyze_command(scope, "security", "--no-pager", str(info["name"]))], text=True, capture_output=True, check=False)
    return value.returncode == 0, (value.stdout or value.stderr).strip()


def service_is_active(root: Path) -> bool:
    """Consulta o gestor sem sudo; inclui inicialização e retomada em andamento.

    Retorna falso para registro ausente, serviço parado ou falha na consulta.
    No systemd, considera ``active``, ``activating`` e ``reloading``; no Windows,
    ``RUNNING``, ``START_PENDING`` e ``CONTINUE_PENDING``.
    """
    info = service_info(root)
    name = str(info.get("name") or "").strip()
    if not name: return False
    command = ["sc.exe", "query", name] if os.name == "nt" else _systemctl(str(info.get("scope") or "system"), "show", "--property=ActiveState", "--value", name)
    try:
        value = subprocess.run(command, text=True, encoding="oem" if os.name == "nt" else "utf-8", errors="replace", capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    if value.returncode != 0: return False
    if os.name == "nt":
        return _windows_service_state(value.stdout or "") in {"RUNNING", "START_PENDING", "CONTINUE_PENDING"}
    return (value.stdout or "").strip() in {"active", "activating", "reloading"}


def service_status(root: Path) -> tuple[bool, str]:
    info = service_info(root)
    if not info: return False, "Serviço do sistema operacional não está instalado para esta instância."
    if os.name == "nt":
        value = subprocess.run(["sc.exe", "query", str(info["name"])], text=True, encoding="oem", errors="replace", capture_output=True, check=False)
        return value.returncode == 0, (value.stdout or value.stderr).strip()
    scope, name = str(info.get("scope") or "system"), str(info["name"])
    value = subprocess.run(_systemctl(scope, "status", name, "--no-pager"), text=True, capture_output=True, check=False)
    detail = (value.stdout or value.stderr).strip()
    bad_setting = "bad-setting" in detail.casefold()
    if bad_setting:
        unit = (Path.home() / ".config" / "systemd" / "user" if scope == "user" else Path("/etc/systemd/system")) / f"{name}.service"
        command = _systemd_verify_command(scope, unit)
        if command:
            environment = dict(os.environ); environment["LC_ALL"] = "C"
            verified = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=True, env=environment, check=False)
            verification = (verified.stderr or verified.stdout).strip()
            if verification: detail += "\n\nDiagnóstico da unit:\n" + verification
    return value.returncode in {0, 3} and not bad_setting, detail


def _windows_service_state(status: str) -> str:
    """Extrai o estado do ``sc.exe`` nas localizações mais comuns do Windows."""
    matched = re.search(r"(?:STATE|ESTADO)\s*:\s*\d+\s+([A-Z_]+)", status, re.IGNORECASE)
    return matched.group(1).upper() if matched else ""


def _wait_for_windows_service_state(root: Path, expected: str, attempts: int = 61) -> tuple[bool, str]:
    """Aguarda o estado efetivo do serviço, além do aceite inicial do SCM."""
    last_status = ""
    for attempt in range(attempts):
        _ok, last_status = service_status(root)
        if _windows_service_state(last_status) == expected:
            return True, last_status
        if attempt < attempts - 1: time.sleep(0.5)
    observed = _windows_service_state(last_status) or "desconhecido"
    return False, f"O Windows aceitou a solicitação, mas o serviço não chegou ao estado {expected}; estado final: {observed}.\n{last_status}"


def service_action(root: Path, action: str, use_sudo: bool = False) -> tuple[bool, str]:
    """Controla o serviço e só confirma sucesso após verificar o daemon efetivo."""
    if action not in {"start", "stop", "restart", "force"}: return False, "Ação de serviço inválida."
    info = service_info(root)
    if not info or not info.get("name"): return False, "Serviço do sistema operacional não está instalado para esta instância."
    if str(info.get("root")) != str(root.resolve()): return False, "Registro de serviço não pertence a esta instância."
    try:
        if action == "restart" and supervised_caller(root): return request_daemon_restart(root)
        previous = dict(_daemon_identity(root) or {})
        previous["service_pid"] = _service_main_pid(root) or 0
        ok, message = _run_service_action(root, action, use_sudo)
        if not ok: return False, message
        if action in {"stop", "force"}: return _wait_for_daemon_stopped(root, previous, service=True)
        if action == "restart":
            return _wait_for_daemon(root, previous=previous, service=True, timeout=UPDATE_DAEMON_READY_TIMEOUT)
        return _wait_for_daemon(root, service=True)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"Não foi possível controlar o serviço do daemon: {error}"


def _run_service_action(root: Path, action: str, use_sudo: bool = False) -> tuple[bool, str]:
    """Envia a ação ao gestor; o aceite não equivale à confirmação do daemon."""
    info = service_info(root)
    if not info: return False, "Serviço do sistema operacional não está instalado para esta instância."
    if os.name != "nt":
        command = {"start": "start", "stop": "stop", "restart": "restart", "force": "stop"}.get(action)
        if not command: return False, "Ação de serviço inválida."
        scope = str(info.get("scope") or "system"); elevated = scope == "system" and getattr(os, "geteuid", lambda: 0)() != 0
        if elevated and not use_sudo: return False, "A operação deste serviço de sistema exige confirmação de sudo."
        if elevated and not shutil.which("sudo"): return False, "sudo não está disponível. Execute a operação como root ou use su para obter uma sessão administrativa."
        if action == "force":
            prefix = ["sudo"] if elevated else []
            stopped = subprocess.run([*prefix, *_systemctl(scope, "--no-block", "stop", str(info["name"]))], text=True, capture_output=True, check=False)
            if stopped.returncode: return False, (stopped.stderr or stopped.stdout).strip()
            pid = _service_main_pid(root)
            if pid is None: return False, "A parada foi solicitada, mas o PID do serviço não pôde ser confirmado para a finalização forçada."
            if pid:
                killed = subprocess.run([*prefix, *_systemctl(scope, "kill", "--signal=SIGKILL", str(info["name"]))], text=True, capture_output=True, check=False)
                if killed.returncode and _service_main_pid(root) != 0: return False, (killed.stderr or killed.stdout).strip()
            return True, "Parada forçada solicitada ao gerenciador do serviço."
        value = subprocess.run([*( ["sudo"] if elevated else []), *_systemctl(scope, command, str(info["name"]))], text=True, capture_output=True, check=False)
        return value.returncode == 0, ("Serviço atualizado." if value.returncode == 0 else (value.stderr or value.stdout).strip())
    command = {"start": "start", "stop": "stop", "restart": "stop", "force": "stop"}.get(action)
    if not command: return False, "Ação de serviço inválida."
    name = str(info["name"])
    if action == "force":
        stopped = subprocess.run(["sc.exe", "stop", name], text=True, encoding="oem", errors="replace", capture_output=True, check=False)
        if stopped.returncode not in {0, 1062}: return False, (stopped.stderr or stopped.stdout).strip()
        confirmed, status = _wait_for_windows_service_state(root, "STOPPED")
        if not confirmed: return False, status
        return True, "Solicitação de parada forçada concluída."
    if action == "restart":
        stopped = subprocess.run(["sc.exe", "stop", name], text=True, encoding="oem", errors="replace", capture_output=True, check=False)
        if stopped.returncode not in {0, 1062}: return False, (stopped.stderr or stopped.stdout).strip()
        confirmed, status = _wait_for_windows_service_state(root, "STOPPED")
        if not confirmed: return False, status
        command = "start"
    value = subprocess.run(["sc.exe", command, name], text=True, encoding="oem", errors="replace", capture_output=True, check=False)
    accepted = {0, 1056} if command == "start" else {0, 1062}
    if value.returncode not in accepted: return False, (value.stderr or value.stdout).strip()
    if action == "restart":
        # A confirmação da nova execução já verifica o estado do serviço.
        return True, "Partida do serviço solicitada."
    expected = "RUNNING" if command == "start" else "STOPPED"
    confirmed, status = _wait_for_windows_service_state(root, expected)
    if not confirmed: return False, status
    message = "Serviço em execução." if expected == "RUNNING" else "Serviço parado."
    return True, f"{message}\n{status}"


def remove_service(root: Path, use_sudo: bool = False) -> tuple[bool, str]:
    info = service_info(root)
    if not info: return True, "Nenhum serviço do sistema operacional foi registrado nesta instância."
    if str(info.get("root")) != str(root.resolve()): return False, "Registro de serviço não pertence a esta instância."
    if os.name != "nt":
        name = str(info["name"]); scope = str(info.get("scope") or "system"); elevated = scope == "system" and getattr(os, "geteuid", lambda: 0)() != 0
        if elevated and not use_sudo: return False, "A remoção deste serviço de sistema exige confirmação de sudo."
        if elevated and not shutil.which("sudo"): return False, "sudo não está disponível. Execute a remoção como root ou use su para obter uma sessão administrativa."
        prefix = ["sudo"] if elevated else []; subprocess.run([*prefix, *_systemctl(scope, "disable", "--now", name)], text=True, capture_output=True, check=False)
        unit = (Path.home() / ".config" / "systemd" / "user" if scope == "user" else Path("/etc/systemd/system")) / f"{name}.service"
        dropin = unit.parent / f"{name}.service.d" / "20-onmyoji-resources.conf"
        try:
            if elevated:
                value = subprocess.run(["sudo", "rm", "-f", str(unit), str(dropin)], text=True, capture_output=True, check=False); value.check_returncode()
                subprocess.run(["sudo", "rmdir", str(dropin.parent)], text=True, capture_output=True, check=False)
            else:
                unit.unlink(missing_ok=True); dropin.unlink(missing_ok=True)
                try: dropin.parent.rmdir()
                except OSError: pass
        except OSError as error: return False, f"Não foi possível remover {unit}: {error}"
        except subprocess.CalledProcessError as error: return False, f"Não foi possível remover {unit}: {error}"
        value = subprocess.run([*prefix, *_systemctl(scope, "daemon-reload")], text=True, capture_output=True, check=False)
        if value.returncode != 0: return False, (value.stderr or value.stdout).strip()
        service_path(root).unlink(missing_ok=True); return True, "Serviço systemd removido."
    service_action(root, "stop")
    source = str(Path(__file__).resolve().parents[1]); environment = dict(os.environ)
    environment["PYTHONPATH"] = source + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
    value = subprocess.run([str(daemon_python(root)), "-m", "onmyoji_daemon.windows_service", "--service-name", str(info["name"]), "--onmyoji-root", str(root.resolve()), "remove"], text=True, capture_output=True, env=environment, check=False)
    if value.returncode != 0: return False, (value.stderr or value.stdout).strip()
    service_path(root).unlink(missing_ok=True)
    return True, "Serviço removido."
