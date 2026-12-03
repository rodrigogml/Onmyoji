"""Controle delimitado do Serviço do Windows durante a atualização local."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import management
from .state_layout import daemon_runtime_path

SC_MANAGER_CONNECT = 0x0001
SERVICE_QUERY_STATUS = 0x0004
SERVICE_START = 0x0010
SERVICE_STOP = 0x0020
SERVICE_WIN32_OWN_PROCESS = 0x0010
SERVICE_STOPPED = 1
SERVICE_RUNNING = 4
ERROR_ACCESS_DENIED = 5
ERROR_SERVICE_DOES_NOT_EXIST = 1060
COMMAND_TIMEOUT = 15
READINESS_TIMEOUT = management.UPDATE_DAEMON_READY_TIMEOUT
STOP_READINESS_TIMEOUT = 120
WEB_UPDATE_OPERATOR_VALUE = "OnmyojiWebUpdateOperatorSid"


class WindowsUpdateServiceError(RuntimeError):
    """Falha com código estável e mensagem segura para mostrar no atualizador."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _ServiceStatusProcess(ctypes.Structure):
    _fields_ = [(field, wintypes.DWORD) for field in (
        "service_type", "state", "controls_accepted", "win32_exit_code", "service_exit_code",
        "check_point", "wait_hint", "pid", "service_flags",
    )]


@dataclass(frozen=True)
class _ServiceStatus:
    state: int
    pid: int
    service_type: int = SERVICE_WIN32_OWN_PROCESS


def _error_status() -> WindowsUpdateServiceError:
    return WindowsUpdateServiceError("service_state_unknown", "O Windows não confirmou o estado do serviço da instância.")


def _error_registration() -> WindowsUpdateServiceError:
    return WindowsUpdateServiceError(
        "service_registration_mismatch",
        "O registro local do daemon não corresponde ao Serviço do Windows desta instância. Confira a instalação do serviço antes de atualizar.",
    )


def _error_conflict() -> WindowsUpdateServiceError:
    return WindowsUpdateServiceError(
        "service_runtime_conflict",
        "Há um supervisor em execução fora do serviço registrado. Confira o processo ativo em Serviços > Daemon antes de atualizar.",
    )


def _same_path(first: Path, second: Path) -> bool:
    return first.is_absolute() and second.is_absolute() and Path(os.path.normpath(first)) == Path(os.path.normpath(second))


def _local_service_name(root: Path) -> str | None:
    try:
        record = json.loads(management.service_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise _error_registration() from error
    if not isinstance(record, dict):
        raise _error_registration()
    name, directory = record.get("name"), record.get("root")
    if (
        not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", name)
        or not isinstance(directory, str) or not _same_path(Path(directory), root)
        or record.get("platform", "Windows") != "Windows"
    ):
        raise _error_registration()
    return name


def _registered_host(name: str) -> tuple[str, str]:
    """Lê o caminho do executável e a classe gravados pelo instalador pywin32."""
    import winreg

    service_key = _service_registry_path(name)
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, service_key, access=winreg.KEY_QUERY_VALUE) as key:
        image, image_type = winreg.QueryValueEx(key, "ImagePath")
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, service_key + r"\PythonClass", access=winreg.KEY_QUERY_VALUE) as key:
        python_class, class_type = winreg.QueryValueEx(key, None)
    if image_type not in {winreg.REG_SZ, winreg.REG_EXPAND_SZ} or class_type != winreg.REG_SZ:
        raise _error_registration()
    return image, python_class


def _service_registry_path(name: str) -> str:
    return rf"SYSTEM\CurrentControlSet\Services\{name}"


def _validate_registration(root: Path, name: str) -> None:
    try:
        image, python_class = _registered_host(name)
        daemon_python = management.daemon_python(root)
        expected_image = daemon_python.parent / "pythonservice.exe"
        expected_module = root / "onmyoji-daemon" / "src" / "onmyoji_daemon" / "windows_service.py"
        match = re.fullmatch(r'"([^"\x00]+)"', image)
        suffix = ".OnmyojiManagedService"
        if (
            not match or not _same_path(Path(match[1]), expected_image)
            or not python_class.endswith(suffix)
            or not _same_path(Path(python_class.removesuffix(suffix) + ".py"), expected_module)
            or expected_module.resolve() != expected_module
        ):
            raise _error_registration()
    except WindowsUpdateServiceError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError) as error:
        raise _error_registration() from error


@contextmanager
def _open_service(name: str, access: int) -> Iterator[tuple[ctypes.WinDLL, int]]:
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    api.OpenSCManagerW.restype = wintypes.HANDLE
    api.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    api.OpenServiceW.restype = wintypes.HANDLE
    api.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    api.CloseServiceHandle.restype = wintypes.BOOL
    manager = api.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not manager:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        service = api.OpenServiceW(manager, name, access)
        if not service:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield api, service
        finally:
            api.CloseServiceHandle(service)
    finally:
        api.CloseServiceHandle(manager)


def _query_status(name: str) -> _ServiceStatus:
    try:
        with _open_service(name, SERVICE_QUERY_STATUS) as (api, service):
            api.QueryServiceStatusEx.argtypes = [
                wintypes.HANDLE, ctypes.c_int, wintypes.LPBYTE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ]
            api.QueryServiceStatusEx.restype = wintypes.BOOL
            status, needed = _ServiceStatusProcess(), wintypes.DWORD()
            if not api.QueryServiceStatusEx(
                service, 0, ctypes.cast(ctypes.byref(status), wintypes.LPBYTE), ctypes.sizeof(status), ctypes.byref(needed),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
    except OSError as error:
        if getattr(error, "winerror", None) == ERROR_SERVICE_DOES_NOT_EXIST:
            raise _error_registration() from error
        raise _error_status() from error
    if status.service_type != SERVICE_WIN32_OWN_PROCESS:
        raise _error_registration()
    return _ServiceStatus(status.state, status.pid, status.service_type)


def _can_control(name: str, action: str) -> bool:
    access = SERVICE_STOP if action == "stop" else SERVICE_START
    try:
        with _open_service(name, access):
            return True
    except OSError as error:
        if getattr(error, "winerror", None) == ERROR_ACCESS_DENIED:
            return False
        raise _error_status() from error


def _error_control_denied() -> WindowsUpdateServiceError:
    return WindowsUpdateServiceError(
        "service_control_denied",
        "Autorize a conta que executa o painel a iniciar e parar o serviço desta instância pelo setup do Onmyōji.",
    )


def _system_sc() -> Path:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    kernel.GetSystemDirectoryW.restype = wintypes.UINT
    buffer = ctypes.create_unicode_buffer(32_768)
    size = kernel.GetSystemDirectoryW(buffer, len(buffer))
    executable = Path(buffer.value) / "sc.exe"
    if not 0 < size < len(buffer) or not executable.is_absolute() or not executable.is_file():
        raise WindowsUpdateServiceError("service_control_failed", "O Windows não disponibilizou o executável de controle de serviços.")
    return executable


def _send_control(name: str, action: str) -> None:
    if not _can_control(name, action):
        raise _error_control_denied()
    executable = _system_sc()
    try:
        code = subprocess.run(
            [str(executable), action, name], cwd=executable.parent, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=COMMAND_TIMEOUT,
        ).returncode
    except subprocess.TimeoutExpired as error:
        raise _error_status() from error
    except OSError as error:
        raise WindowsUpdateServiceError("service_control_failed", "O Windows não conseguiu executar o controle do serviço.") from error
    if code == ERROR_ACCESS_DENIED:
        raise _error_control_denied()
    if code not in ({0, 1062} if action == "stop" else {0, 1056}):
        raise WindowsUpdateServiceError("service_control_failed", "O Serviço do Windows não aceitou a operação solicitada.")


@contextmanager
def _process_exit_probe(pid: int) -> Iterator[Callable[[], bool] | None]:
    if pid <= 0:
        yield None
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        absent = ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER indica que o PID não existe.
        yield (lambda: True) if absent else None
        return
    try:
        yield lambda: kernel.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel.CloseHandle(handle)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    with _process_exit_probe(pid) as exited:
        return exited is None or not exited()


def _has_conflicting_daemon(root: Path, service_pid: int = 0) -> bool:
    local = management.running_process(root)
    if local and int(local["pid"]) != service_pid:
        return True
    legacy = root / "configs" / "daemon" / "runtime"
    for marker in (
        legacy / "process.json", legacy / "supervisor.lock", daemon_runtime_path(root) / "supervisor.lock",
    ):
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            pid = int(data.get("pid", 0))
            directory = data.get("root")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, AttributeError) as error:
            raise _error_status() from error
        if pid > 0 and pid != service_pid and isinstance(directory, str) and _same_path(Path(directory), root) and _pid_alive(pid):
            return True
    if not management.daemon_reachable(root):
        return False
    confirmed = management._confirmed_daemon(root) if service_pid else None
    return not confirmed or int(confirmed["pid"]) != service_pid


def _inspect(root: Path) -> tuple[str | None, _ServiceStatus | None]:
    if os.name != "nt":
        raise WindowsUpdateServiceError("service_state_unknown", "O controle do Serviço do Windows exige um host Windows.")
    name = _local_service_name(root)
    if name is None:
        if _has_conflicting_daemon(root):
            raise _error_conflict()
        return None, None
    _validate_registration(root, name)
    status = _query_status(name)
    if status.state not in {SERVICE_RUNNING, SERVICE_STOPPED}:
        raise WindowsUpdateServiceError("service_transition", "O serviço está em transição ou pausado. Aguarde um estado estável antes de atualizar.")
    if (status.state == SERVICE_RUNNING) != (status.pid > 0):
        raise _error_status()
    if _has_conflicting_daemon(root, status.pid):
        raise _error_conflict()
    return name, status


def inspect_service(root: Path) -> str:
    """Retorna running, stopped ou absent quando o estado da instância é verificável."""
    _, status = _inspect(root.resolve())
    if status is None:
        return "absent"
    return "running" if status.state == SERVICE_RUNNING else "stopped"


def check_service_control(root: Path) -> str:
    """Confirma que a identidade do processo pode parar e iniciar o serviço verificado."""
    name, status = _inspect(root.resolve())
    if name is None or status is None:
        return "absent"
    if not (_can_control(name, "stop") and _can_control(name, "start")):
        raise _error_control_denied()
    return "running" if status.state == SERVICE_RUNNING else "stopped"


def _verified_service_name(root: Path, registered_name: str | None) -> str:
    if os.name != "nt":
        raise WindowsUpdateServiceError("service_state_unknown", "Esta permissão de atualização se aplica ao Windows.")
    name = _local_service_name(root) if registered_name is None else registered_name
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", name):
        raise _error_registration()
    _validate_registration(root, name)
    return name


def _resolve_operator(account: str):
    try:
        import ntsecuritycon
        import pywintypes
        import win32api
        import win32security
    except ImportError as error:
        raise WindowsUpdateServiceError(
            "service_permission_failed", "O runtime do daemon não disponibilizou os componentes de segurança do Windows.",
        ) from error

    account = account.strip()
    if len(account) > 512 or (account and not account.isprintable()):
        raise WindowsUpdateServiceError("service_account_invalid", "Informe a conta de usuário que executa o painel.")
    try:
        if not account:
            with closing(win32security.OpenProcessToken(win32api.GetCurrentProcess(), ntsecuritycon.TOKEN_QUERY)) as token:
                sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
            _, _, account_type = win32security.LookupAccountSid(None, sid)
        elif account.casefold().startswith("s-1-"):
            sid = win32security.ConvertStringSidToSid(account)
            _, _, account_type = win32security.LookupAccountSid(None, sid)
        else:
            if account.startswith(".\\"):
                account = win32api.GetComputerName() + account[1:]
            sid, _, account_type = win32security.LookupAccountName(None, account)
    except (pywintypes.error, ValueError) as error:
        raise WindowsUpdateServiceError("service_account_invalid", "A conta Windows informada não foi encontrada.") from error
    if account_type != win32security.SidTypeUser:
        raise WindowsUpdateServiceError("service_account_invalid", "Informe a conta de usuário que executa o painel.")
    return sid


def resolve_service_operator(account: str = "") -> str:
    """Resolve a conta escolhida ou o usuário efetivo do processo para um SID."""
    sid = _resolve_operator(account)
    import win32security

    return win32security.ConvertSidToStringSid(sid)


def _grant_service_rights(name: str, sid) -> None:
    try:
        import ntsecuritycon
        import pywintypes
        import win32security
        import win32service
    except ImportError as error:
        raise WindowsUpdateServiceError(
            "service_permission_failed", "O runtime do daemon não disponibilizou os componentes de segurança do Windows.",
        ) from error

    rights = SERVICE_START | SERVICE_STOP
    information = win32security.DACL_SECURITY_INFORMATION
    try:
        with closing(win32service.OpenSCManager(None, None, SC_MANAGER_CONNECT)) as manager:
            with closing(win32service.OpenService(manager, name, ntsecuritycon.READ_CONTROL | ntsecuritycon.WRITE_DAC)) as handle:
                descriptor = win32service.QueryServiceObjectSecurity(handle, information)
                acl = descriptor.GetSecurityDescriptorDacl()
                if acl is None:
                    raise WindowsUpdateServiceError("service_permission_failed", "O Serviço do Windows não possui uma lista de permissões verificável.")
                allowed = 0
                for index in range(acl.GetAceCount()):
                    (kind, flags), mask, *trustee = acl.GetAce(index)
                    if trustee != [sid] or flags & win32security.INHERIT_ONLY_ACE:
                        continue
                    if kind == win32security.ACCESS_DENIED_ACE_TYPE and mask & rights:
                        raise WindowsUpdateServiceError(
                            "service_permission_failed", "Existe uma restrição explícita para essa conta no Serviço do Windows.",
                        )
                    if kind == win32security.ACCESS_ALLOWED_ACE_TYPE:
                        allowed |= mask
                missing = rights & ~allowed
                if not missing:
                    return
                acl.AddAccessAllowedAce(acl.GetAclRevision(), missing, sid)
                descriptor.SetSecurityDescriptorDacl(True, acl, False)
                win32service.SetServiceObjectSecurity(handle, information, descriptor)
    except pywintypes.error as error:
        raise WindowsUpdateServiceError(
            "service_permission_failed", "Não foi possível aplicar a permissão. Execute o setup com privilégios administrativos.",
        ) from error


def _read_service_operator(name: str) -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _service_registry_path(name), access=winreg.KEY_QUERY_VALUE) as key:
            try:
                account, value_type = winreg.QueryValueEx(key, WEB_UPDATE_OPERATOR_VALUE)
            except FileNotFoundError:
                return ""
    except OSError as error:
        raise WindowsUpdateServiceError("service_permission_failed", "Não foi possível consultar a conta do painel registrada no Windows.") from error
    if value_type != winreg.REG_SZ or not isinstance(account, str) or not re.fullmatch(r"S-(?:[0-9]+-)+[0-9]+", account):
        raise WindowsUpdateServiceError("service_account_invalid", "O SID registrado para o painel é inválido. Informe a conta do painel no setup.")
    return account


def _write_service_operator(name: str, account: str) -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _service_registry_path(name), access=winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, WEB_UPDATE_OPERATOR_VALUE, 0, winreg.REG_SZ, account)
    except OSError as error:
        raise WindowsUpdateServiceError("service_permission_failed", "Não foi possível registrar a conta do painel no Windows. Execute o setup como Administrador.") from error


def provision_service_control(root: Path, account: str = "", *, registered_name: str | None = None) -> str:
    """Delega partida e parada e registra a conta no SCM para reparos posteriores."""
    name = _verified_service_name(root.resolve(), registered_name)
    selected = account.strip() or _read_service_operator(name)
    sid = _resolve_operator(selected)
    import win32security

    canonical = win32security.ConvertSidToStringSid(sid)
    _grant_service_rights(name, sid)
    if canonical != selected or account.strip():
        _write_service_operator(name, canonical)
    return canonical


def grant_service_control(root: Path, account: str) -> None:
    """Concede os direitos delimitados sem alterar a conta armazenada no SCM."""
    name = _verified_service_name(root.resolve(), None)
    _grant_service_rights(name, _resolve_operator(account))


def _wait_for_control(root: Path, name: str, action: str, exited: Callable[[], bool] | None = None) -> None:
    timeout = STOP_READINESS_TIMEOUT if action == "stop" else READINESS_TIMEOUT
    deadline = time.monotonic() + timeout
    while True:
        status = _query_status(name)
        if action == "stop" and status.state == SERVICE_STOPPED and status.pid == 0:
            if (exited is None or exited()) and not _has_conflicting_daemon(root):
                return
        if action == "start" and status.state == SERVICE_RUNNING and status.pid > 0:
            daemon = management._confirmed_daemon(root)
            if (
                daemon and int(daemon["pid"]) == status.pid
                and daemon.get("setup_version") == management.SETUP_VERSION
                and daemon.get("configuration_revision") == management.configuration_revision(root)
            ):
                return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.25, remaining))
    if action == "stop":
        raise WindowsUpdateServiceError("service_readiness_failed", "A parada do serviço e do supervisor não foi confirmada. Consulte o estado do daemon.")
    raise WindowsUpdateServiceError(
        "service_readiness_failed",
        f"O Serviço do Windows não confirmou o daemon com a versão e a configuração atuais em {timeout} segundos. "
        "Consulte o diagnóstico do daemon antes de tentar novamente.",
    )


def control_service(root: Path, action: str) -> None:
    """Executa apenas stop/start na instância verificada e confirma o efeito real."""
    if action not in {"stop", "start"}:
        raise WindowsUpdateServiceError("service_control_failed", "A operação de controle do serviço é inválida.")
    root = root.resolve()
    name, status = _inspect(root)
    if name is None or status is None:
        raise _error_registration()
    if action == "stop" and status.state == SERVICE_STOPPED:
        return
    if action == "start" and status.state == SERVICE_RUNNING:
        _wait_for_control(root, name, action)
        return
    if action == "stop":
        # O handle acompanha o processo original durante a parada mesmo se o Windows reutilizar o PID.
        with _process_exit_probe(status.pid) as exited:
            _send_control(name, action)
            _validate_registration(root, name)
            _wait_for_control(root, name, action, exited)
        return
    _send_control(name, action)
    _validate_registration(root, name)
    _wait_for_control(root, name, action)
