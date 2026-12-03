"""Exercita o instalador PHP com o contrato Python e um Codex de teste."""
from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest

from onmyoji_daemon.setup_codex_jobs import CodexJobSupervisor
from onmyoji_daemon.state_layout import codex_bin_path, codex_home


ROOT = Path(__file__).resolve().parents[1]


class SetupForm(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.hidden: dict[str, str] = {}
        self.options: dict[str, list[tuple[str, str]]] = {}
        self.field = ""
        self.value = ""
        self.label: list[str] = []
        self.in_option = False
        self.feed(html)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        values = dict(attributes)
        if tag == "input" and values.get("type") == "hidden" and values.get("name"):
            self.hidden[values["name"]] = values.get("value") or ""
        if tag == "select" and values.get("name"):
            self.field = values["name"]
            self.options[self.field] = []
        if tag == "option" and self.field:
            self.value = values.get("value") or ""
            self.label = []
            self.in_option = True

    def handle_data(self, data: str) -> None:
        if self.in_option:
            self.label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "option" and self.in_option:
            self.options[self.field].append((self.value, "".join(self.label).strip()))
            self.in_option = False
        if tag == "select":
            self.field = ""


CODEX_TEST_PROGRAM = """
import json
import os
import sys
import threading
import time
from pathlib import Path

authorization = os.environ.get("ONMYOJI_TEST_AUTHORIZATION")
arguments = sys.argv[1:]
if arguments == ["--version"]:
    print("codex-cli 1.0.0-test")
    raise SystemExit(0)
instance = Path(os.environ["ONMYOJI_TEST_INSTANCE"]).resolve()
assert Path(os.environ["CODEX_HOME"]).resolve() == instance / "state" / "sessions" / "codex"
assert Path(os.environ["ONMYOJI_ROOT"]).resolve() == instance
if arguments == ["login", "status"]:
    authorized = not authorization or Path(authorization).is_file()
    print("Logged in" if authorized else "Not logged in")
    raise SystemExit(0 if authorized else 1)
if "app-server" in arguments:
    for line in sys.stdin:
        request = json.loads(line)
        if request["method"] == "initialize":
            print(json.dumps({"id": request["id"], "result": {}}), flush=True)
        if request["method"] == "account/login/start":
            assert request["params"] == {"type": "chatgptDeviceCode"}
            print(json.dumps({"id": request["id"], "result": {
                "type": "chatgptDeviceCode", "loginId": "fixture-login",
                "verificationUrl": "https://auth.openai.com/codex/device", "userCode": "TEST-LOGIN",
            }}), flush=True)

            def authorized():
                while not Path(authorization).exists():
                    time.sleep(0.05)
                print(json.dumps({"method": "account/login/completed", "params": {
                    "loginId": "fixture-login", "success": True,
                }}), flush=True)

            threading.Thread(target=authorized, daemon=True).start()
        if request["method"] == "account/login/cancel":
            print(json.dumps({"id": request["id"], "result": {"status": "canceled"}}), flush=True)
        if request["method"] == "model/list":
            model = {"model": "fixture-model", "displayName": "Modelo de teste",
                     "defaultReasoningEffort": "medium",
                     "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]}
            print(json.dumps({"id": request["id"], "result": {"data": [model]}}), flush=True)
            break
    raise SystemExit(0)
if arguments[:2] == ["exec", "--ephemeral"]:
    assert arguments[arguments.index("--model") + 1] == "fixture-model"
    assert arguments[arguments.index("--sandbox") + 1] == "read-only"
    print("OK")
    raise SystemExit(0)
raise SystemExit(1)
"""


CODEX_INSTALL_FIXTURE = """
import os
import shutil
from pathlib import Path

from .state_layout import codex_bin_path


class CodexInstallError(RuntimeError):
    pass


def codex_install_supported():
    return True


def destination(root):
    source = Path(os.environ["ONMYOJI_TEST_CODEX_SOURCE"])
    return codex_bin_path(root) / "fixture" / "bin" / source.name


def managed_codex_executables(root):
    if "ONMYOJI_TEST_CODEX_SOURCE" not in os.environ:
        return []
    target = destination(root)
    return [target] if target.is_file() else []


def install_codex(root, report, cancelled):
    report({"message": "Preparando o Codex simulado."})
    path = destination(root)
    shutil.copytree(Path(os.environ["ONMYOJI_TEST_CODEX_SOURCE"]).parent, path.parent)
    return path


def migrate_managed_codex_packages(root):
    return []
"""


def provision_installation_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "Shikigami de Teste"
    workspace = tmp_path / "Área de Trabalho"
    workspace.mkdir()
    (root / "configs").mkdir(parents=True)
    bootstrap = runpy.run_path(str(ROOT / "bootstrapShikigami.py"))
    bootstrap["write_initial_configuration"](root, "Teste Web", workspace)
    native_config = codex_home(root) / "config.toml"
    native_config.parent.mkdir(parents=True)
    native_config.write_text(
        '[mcp_servers.fixture]\ncommand = "preservar"\n', encoding="utf-8",
    )
    for name in ("setupInitial.py", "setupOnmyoji.py", "bootstrapShikigami.py"):
        shutil.copyfile(ROOT / name, root / name)
    for relative in ("onmyoji-daemon/src", "webui/public", "webui/src"):
        shutil.copytree(ROOT / relative, root / relative, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT / "webui/setup_router.php", root / "webui/setup_router.php")
    bin_directory = tmp_path / "bin com espaço"
    bin_directory.mkdir()
    (bin_directory / "codex_fixture.py").write_text(CODEX_TEST_PROGRAM, encoding="utf-8")
    if os.name == "nt":
        codex = bin_directory / "codex.cmd"
        codex.write_text(
            '@echo off\n"%ONMYOJI_TEST_PYTHON%" -B "%~dp0codex_fixture.py" %*\n',
            encoding="ascii",
        )
    else:
        codex = bin_directory / "codex"
        codex.write_text(
            '#!/bin/sh\nexec "$ONMYOJI_TEST_PYTHON" -B "${0%/*}/codex_fixture.py" "$@"\n',
            encoding="ascii",
        )
        codex.chmod(0o755)
    return root, workspace, codex


@pytest.mark.parametrize("scenario", ["codex-ready", "codex-fresh", "already-installed"])
def test_installation_via_php_publishes_a_setup_the_console_can_reopen(tmp_path, scenario):
    php = shutil.which("php")
    if not php or subprocess.run(
        [php, "-r", 'exit(PHP_VERSION_ID >= 80100 && function_exists("proc_open") && function_exists("session_start") ? 0 : 1);'],
        check=False, capture_output=True,
    ).returncode:
        pytest.skip("O teste de navegador exige PHP CLI com sessões e proc_open.")

    root, workspace, codex = provision_installation_fixture(tmp_path)
    system_file = root / "configs/onmyoji-system.toml"
    account_file = root / "configs/web-ui/admin-auth.json"
    if scenario == "already-installed":
        previous_configuration = system_file.read_text(encoding="utf-8")
        system_file.write_text(previous_configuration.replace("installed = false", "installed = true"), encoding="utf-8")
    install_and_login = scenario == "codex-fresh"
    server_directory = root / "tmp" / "web-ui" / "setup-fixture"
    server_directory.mkdir(parents=True)
    stop_file = server_directory / "stop"
    password = "senha-do-teste-local"
    health_token = "identidade-da-sessao-de-teste"
    environment = {
        **os.environ,
        "PATH": str(codex.parent) + os.pathsep + os.environ.get("PATH", ""),
        "ONMYOJI_SETUP_PASSWORD": password,
        "ONMYOJI_SETUP_PYTHON": sys.executable,
        "ONMYOJI_SETUP_HEALTH_TOKEN": health_token,
        "ONMYOJI_SETUP_STOP_FILE": str(stop_file),
        "ONMYOJI_TEST_PYTHON": sys.executable,
        "ONMYOJI_TEST_INSTANCE": str(root),
    }
    if install_and_login:
        (root / "onmyoji-daemon/src/onmyoji_daemon/setup_codex_install.py").write_text(
            CODEX_INSTALL_FIXTURE, encoding="utf-8",
        )
        authorization = server_directory / "authorized"
        environment.update(
            PATH=str(tmp_path / "empty-path"),
            ONMYOJI_TEST_AUTHORIZATION=str(authorization),
            ONMYOJI_TEST_CODEX_SOURCE=str(codex),
        )
        codex = codex_bin_path(root) / "fixture" / "bin" / codex.name
    supervisor = CodexJobSupervisor(root, server_directory, environment)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = "127.0.0.1:{}".format(listener.getsockname()[1])
    base_url = "http://" + address
    auth = "Basic " + base64.b64encode(("onmyoji:" + password).encode("ascii")).decode("ascii")
    client = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
    )
    server_log = server_directory / "php.log"

    def request(path="/setup.php", *, fields=None, authorized=True, host=None, timeout=20):
        headers = {"Authorization": auth} if authorized else {}
        if host is not None:
            headers["Host"] = host
        body = None if fields is None else urllib.parse.urlencode(fields).encode("ascii")
        req = urllib.request.Request(base_url + path, data=body, headers=headers)
        with client.open(req, timeout=timeout) as response:
            if path == "/setup.php":
                assert "connect-src 'self'" in response.headers["Content-Security-Policy"]
            return response.read().decode("utf-8")

    def step(html, action, **fields):
        form = SetupForm(html)
        return request(fields={
            "csrf": form.hidden["csrf"], "turn": form.hidden["turn"], "action": action, **fields,
        })

    def wait_for_job(status):
        for _ in range(80):
            supervisor.tick()
            job = json.loads(request("/setup.php?job=1"))["job"]
            if job and job["status"] == status:
                return job
            if job and job["status"] in {"failed", "expired", "cancelled", "succeeded"}:
                pytest.fail(f"Esperava {status}, a operação terminou com {job}")
            time.sleep(0.075)
        pytest.fail(f"A operação não chegou a {status}")

    with server_log.open("wb") as output:
        server = subprocess.Popen(
            [php, "-S", address, "-t", str(root / "webui/public"), str(root / "webui/setup_router.php")],
            cwd=root, env=environment, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
        )
        try:
            for attempt in range(100):
                try:
                    assert request("/setup.php?health=1", timeout=1) == health_token
                    break
                except urllib.error.URLError:
                    if server.poll() is not None or attempt == 99:
                        pytest.fail(server_log.read_text(encoding="utf-8", errors="replace"))
                    time.sleep(0.05)

            with pytest.raises(urllib.error.HTTPError) as unauthorized:
                request(authorized=False)
            assert unauthorized.value.code == 401
            with pytest.raises(urllib.error.HTTPError) as admin:
                request("/index.php")
            assert admin.value.code == 404
            with pytest.raises(urllib.error.HTTPError) as private:
                request("/config.toml")
            assert private.value.code == 404
            with pytest.raises(urllib.error.HTTPError) as external_host:
                request(host="external.invalid")
            assert external_host.value.code == 403

            if scenario == "already-installed":
                account_file.parent.mkdir(parents=True)
                account_file.write_text("configuração incompleta", encoding="utf-8")
                unavailable = request()
                assert "Conta administrativa indisponível" in unavailable
                assert 'href="/setup.php">Verificar novamente' in unavailable
                assert "Configuração concluída" not in unavailable
                step(unavailable, "create_account", username="admin-teste", password="senha-nao-publicada")
                assert account_file.read_text(encoding="utf-8") == "configuração incompleta"
                account_file.unlink()

            account_form = request()
            assert "Crie a conta do painel" in account_form
            assert "data-portal-standalone" in account_form
            assert ".portal-notification" in request("/assets/portal-notifications.css")
            assert "showPortalNotification" in request("/assets/portal-notifications.js")
            assert "Ambiente de execução" not in account_form
            assert workspace.name not in account_form
            with pytest.raises(urllib.error.HTTPError) as csrf:
                request(fields={"csrf": "invalido", "action": "create_account"})
            assert csrf.value.code == 403
            assert 'data-portal-message="error"' in csrf.value.read().decode("utf-8")
            with pytest.raises(urllib.error.HTTPError) as job_without_account:
                request("/setup.php?job=1")
            assert job_without_account.value.code == 403
            denied = step(account_form, "finish")
            assert "Crie a conta administrativa para continuar" in denied
            denied = step(denied, "complete")
            assert "Crie a conta administrativa para continuar" in denied
            assert not stop_file.exists()
            assert not account_file.exists()
            account_password = "senha-da-conta-administrativa-123"
            mismatch = step(
                denied, "create_account", username="admin-teste", password=account_password,
                password_confirmation="outra-senha-administrativa-123",
            )
            assert "A confirmação deve ser igual à senha." in mismatch
            assert 'data-portal-message="error"' in mismatch
            assert "setup-notice" not in mismatch
            assert account_password not in mismatch
            assert not account_file.exists()

            first = step(
                mismatch, "create_account", username="admin-teste", password=account_password,
                password_confirmation=account_password,
            )
            assert "Crie a conta do painel" not in first
            assert account_file.is_file()
            saved_account = account_file.read_bytes()
            assert account_password.encode() not in saved_account
            first = step(
                first, "create_account", username="outro-admin", password=account_password,
                password_confirmation=account_password,
            )
            assert "A criação da conta administrativa já não está disponível." in first
            assert account_file.read_bytes() == saved_account
            assert account_password not in first

            if scenario == "already-installed":
                assert "Configuração concluída" in first
                assert "python -B webui/start.py" in first
                closed = step(first, "finish")
                assert "python -B webui/start.py" in closed
                assert stop_file.read_text(encoding="ascii").strip() == "installed"
                return

            assert "Teste Web" in first
            assert workspace.name in first
            if install_and_login:
                assert "Instalar Codex" in first
                step(first, "install_start", python_mode="isolated")
                assert wait_for_job("succeeded")["kind"] == "install"
                first = request()
            form = SetupForm(first)
            codex_id = next(value for value, label in form.options["codex_id"] if str(codex) in label)
            if install_and_login:
                step(first, "login_start", python_mode="isolated", codex_id=codex_id)
                challenge = wait_for_job("awaiting_authorization")
                assert challenge["code"] == "TEST-LOGIN"
                assert challenge["url"] == "https://auth.openai.com/codex/device"
                job_page = request()
                assert 'data-portal-message="pending"' not in job_page
                assert 'role="status" aria-atomic="true" data-job-message' in job_page
                assert challenge["message"] in job_page
                assert 'role="status" aria-atomic="true" data-setup-progress' in job_page
                assert 'value="job_check"' in job_page
                step(job_page, "job_cancel")
                assert wait_for_job("cancelled")["kind"] == "login"
                assert "TEST-LOGIN" not in request()

                step(request(), "login_start", python_mode="isolated", codex_id=codex_id)
                assert wait_for_job("awaiting_authorization")["code"] == "TEST-LOGIN"
                authorization.touch()
                final_job = wait_for_job("succeeded")
                assert final_job["kind"] == "login" and "code" not in final_job and "url" not in final_job
                final_page = request()
                assert "TEST-LOGIN" not in final_page
                assert 'data-portal-message="success"' in final_page
                first = request()
                assert 'data-portal-message="success"' not in first
            second = step(first, "catalog", python_mode="isolated", codex_id=codex_id)
            assert "Modelo de teste" in second
            third = step(second, "model", model="fixture-model")
            review = step(third, "review", effort="medium", sandbox="workspace-write", approval="on-request")
            assert "fixture-model" in review or "Modelo de teste" in review
            completed = step(review, "complete")
            assert "Configuração concluída" in completed
            step(completed, "finish")
            assert stop_file.read_text(encoding="ascii").strip() == "installed"

            state = tomllib.loads(system_file.read_text(encoding="utf-8"))
            assert state["shikigami"] == {"identity": "Teste Web", "installed": True}
            assert state["codex"]["project_directory"] == str(workspace)
            assert state["codex"]["model"] == "fixture-model"
            assert state["python"]["mode"] == "isolated"
            codex_config = tomllib.loads((codex_home(root) / "config.toml").read_text(encoding="utf-8"))
            assert codex_config["model_reasoning_effort"] == "medium"
            assert codex_config["mcp_servers"]["fixture"]["command"] == "preservar"
            skills = tomllib.loads((root / "configs/shikigami/skills.toml").read_text(encoding="utf-8"))
            assert skills["schema_version"] == 1

            reopened = subprocess.run(
                [sys.executable, "-B", "setupOnmyoji.py", "--action", "status", "--json"],
                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=15, check=True,
            )
            assert json.loads(reopened.stdout) == {"ok": True, "skills": []}
        finally:
            supervisor.close()
            server.terminate()
            server.wait(timeout=10)
