"""Inicia uma sessão temporária do assistente web na própria máquina."""
from __future__ import annotations

import base64
import http.client
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path


HOST = "127.0.0.1"
SETUP_PATH = "/setup.php"
CONTINUE_CONSOLE = 10
START_ATTEMPTS = 3
READY_TIMEOUT = 4
CHECK_INTERVAL = 0.1
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT / "onmyoji-daemon" / "src"))

from onmyoji_daemon.setup_codex_jobs import CodexJobSupervisor
from php_linux import LinuxPhpError, install_linux_php, linux_php_candidates, linux_php_installation
from php_windows import WindowsPhpError, install_windows_php, windows_php_candidates, windows_php_installation


class SetupLaunchError(RuntimeError):
    """Indica que o assistente não pôde iniciar ou foi interrompido pelo PHP."""


class SetupPreparationCancelled(RuntimeError):
    """A instalação do PHP foi recusada pelo operador."""


def validate_php(executable: Path) -> bool:
    """Confirma versão, SAPI e recursos usados durante o assistente."""
    check = (
        "exit(PHP_SAPI === 'cli' && PHP_VERSION_ID >= 80100 "
        "&& function_exists('session_start') && function_exists('proc_open') "
        "&& function_exists('password_hash') && function_exists('password_verify') ? 0 : 1);"
    )
    try:
        result = subprocess.run([str(executable), "-r", check], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def find_php(root: Path) -> Path | None:
    """Prefere um PHP compatível no PATH e verifica também as instalações conhecidas."""
    executable = shutil.which("php")
    if executable:
        path = Path(executable).resolve()
        if validate_php(path):
            return path
    if sys.platform == "win32":
        candidates = windows_php_candidates(root)
    elif sys.platform.startswith("linux"):
        candidates = linux_php_candidates()
    else:
        candidates = []
    return next((path for path in candidates if validate_php(path)), None)


def confirm_php_installation(description: str) -> None:
    """Solicita confirmação antes de baixar arquivos ou instalar pacotes."""
    print("PHP CLI compatível não encontrado. Use PHP 8.1 ou superior com sessões, proc_open e hash de senhas.")
    print(description)
    try:
        confirmation = input("› Instalar PHP CLI agora? [s/N]: ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        confirmation = ""
    if confirmation not in {"s", "sim"}:
        raise SetupPreparationCancelled("Instalação do PHP cancelada. A instância criada pode ser configurada mais tarde.")


def require_php(root: Path) -> Path:
    """Usa PHP disponível ou oferece uma instalação compatível com o sistema."""
    current = find_php(root)
    if current is not None:
        return current

    try:
        if sys.platform == "win32":
            description = windows_php_installation(root)
            if description is not None:
                confirm_php_installation(description)
                return install_windows_php(root, validate_php, report=print)
        elif sys.platform.startswith("linux"):
            plan = linux_php_installation()
            if plan is not None:
                confirm_php_installation(plan.description)
                candidates = install_linux_php(plan)
                installed = next((path for path in candidates if validate_php(path)), None) or find_php(root)
                if installed is not None:
                    return installed
                raise SetupLaunchError("Os pacotes instalados não forneceram PHP CLI 8.1 ou superior com sessões, proc_open e hash de senhas.")
    except (LinuxPhpError, WindowsPhpError) as error:
        raise SetupLaunchError(str(error)) from error

    raise SetupLaunchError("PHP CLI não encontrado ou incompatível. Instale PHP 8.1 ou superior com sessões, proc_open e hash de senhas ou continue pelo console.")


def available_port() -> int:
    """Solicita ao sistema operacional uma porta local disponível."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind((HOST, 0))
        return server.getsockname()[1]


def server_ready(process: subprocess.Popen, port: int, password: str, token: str) -> bool:
    """Confirma a identidade da sessão antes de divulgar seu endereço."""
    deadline = time.monotonic() + READY_TIMEOUT
    authorization = base64.b64encode(f"onmyoji:{password}".encode("ascii")).decode("ascii")
    while process.poll() is None and time.monotonic() < deadline:
        conn = http.client.HTTPConnection(HOST, port, timeout=0.25)
        try:
            conn.request("GET", SETUP_PATH + "?health=1", headers={"Authorization": f"Basic {authorization}"})
            response = conn.getresponse()
            if response.status == 200 and response.read(len(token) + 1) == token.encode("ascii"):
                return process.poll() is None
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(CHECK_INTERVAL)
    return False


def open_browser(url: str) -> None:
    """Abre o navegador sem impedir acesso manual se ele estiver indisponível."""
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print(f"Abra o navegador manualmente em {url}.", flush=True)


def wait_for_stop(process: subprocess.Popen, stop_file: Path, jobs: CodexJobSupervisor) -> str:
    """Aguarda uma ação explícita do assistente ou detecta falha do servidor."""
    while process.poll() is None:
        try:
            action = stop_file.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            action = ""
        if action in {"console", "cancelled", "installed"}:
            return action
        jobs.tick()
        time.sleep(CHECK_INTERVAL)
    raise SetupLaunchError("O servidor PHP foi encerrado durante a configuração.")


def stop_server(process: subprocess.Popen) -> None:
    """Encerra o PHP iniciado pelo lançador e libera a porta antes de sair."""
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=2)
    except ProcessLookupError:
        return
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def run_session(root: Path, php: Path, stop_file: Path) -> str:
    """Serve somente o assistente, usando uma porta local e senha de sessão."""
    password = secrets.token_urlsafe(24)
    token = secrets.token_urlsafe(24)
    environment = os.environ.copy()
    environment.pop("PHP_CLI_SERVER_WORKERS", None)
    environment.update({
        "ONMYOJI_SETUP_PASSWORD": password,
        "ONMYOJI_SETUP_PYTHON": str(Path(sys.executable).resolve()),
        "ONMYOJI_SETUP_HEALTH_TOKEN": token,
        "ONMYOJI_SETUP_STOP_FILE": str(stop_file),
    })
    docroot = root / "webui" / "public"
    router = root / "webui" / "setup_router.php"
    for _ in range(START_ATTEMPTS):
        port = available_port()
        address = f"{HOST}:{port}"
        command = [
            str(php), "-d", "display_errors=0", "-d", "max_execution_time=0",
            "-S", address, "-t", str(docroot), str(router),
        ]
        process = subprocess.Popen(command, cwd=str(root), env=environment)
        try:
            if not server_ready(process, port, password, token):
                continue
            url = f"http://{address}{SETUP_PATH}"
            print(f"Assistente web em {url}", flush=True)
            print(f"Usuário: onmyoji\nSenha temporária: {password}", flush=True)
            print("Mantenha este terminal aberto. Ctrl+C encerra o assistente.", flush=True)
            threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            jobs = CodexJobSupervisor(root, stop_file.parent, environment)
            try:
                action = wait_for_stop(process, stop_file, jobs)
            finally:
                jobs.close()
            # A segunda requisição aguarda o PHP terminar de enviar a página final.
            server_ready(process, port, password, token)
            return action
        finally:
            stop_server(process)
    raise SetupLaunchError("Não foi possível iniciar o PHP em uma porta local disponível.")


def main() -> int:
    """Inicia ou retoma o assistente em uma instância já criada."""
    try:
        if sys.version_info < (3, 11):
            raise SetupLaunchError("Use Python 3.11 ou superior para iniciar o assistente.")
        if not (ROOT / "webui" / "public" / "setup.php").is_file() or not (ROOT / "webui" / "setup_router.php").is_file():
            raise SetupLaunchError("Os arquivos do assistente web não foram encontrados na instância.")
        php = require_php(ROOT)
        temporary_root = ROOT / "tmp" / "web-ui"
        temporary_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="setup-", dir=temporary_root) as session:
            action = run_session(ROOT, php, Path(session) / "stop")
    except SetupPreparationCancelled as error:
        print(error)
        print(f"Para concluir a instalação pelo console deprecado em {ROOT}, execute python -B setupOnmyoji.py.")
        return CONTINUE_CONSOLE
    except KeyboardInterrupt:
        action = "cancelled"
    except (SetupLaunchError, OSError) as error:
        print(f"Falha no assistente web: {error}", file=sys.stderr)
        print(f"Para concluir a instalação pelo console deprecado em {ROOT}, execute python -B setupOnmyoji.py.", file=sys.stderr)
        return 1

    print("Servidor do assistente encerrado.")
    if action == "console":
        print(f"Para concluir a instalação pelo console deprecado em {ROOT}, execute python -B setupOnmyoji.py.")
        return CONTINUE_CONSOLE
    if action == "cancelled":
        print(f"Para retomar a instalação em {ROOT}, execute python -B webui/start_setup.py.")
    if action == "installed":
        print("Para administrar a instância no painel Web, execute python -B webui/start.py.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
