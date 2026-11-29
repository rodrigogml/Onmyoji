from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon import setup_codex_jobs as jobs
from onmyoji_daemon.setup_initial import InitialSetupError


SCRIPT = Path(__file__).resolve().parents[1] / "webui" / "start_setup.py"
SPEC = importlib.util.spec_from_file_location("web_setup_launcher", SCRIPT)
assert SPEC and SPEC.loader
LAUNCHER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LAUNCHER)


def test_launch_without_php_prints_the_console_entrypoint(tmp_path, monkeypatch, capsys):
    docroot = tmp_path / "webui" / "public"
    docroot.mkdir(parents=True)
    (docroot / "setup.php").touch()
    (docroot.parent / "setup_router.php").touch()
    monkeypatch.setattr(LAUNCHER, "ROOT", tmp_path)
    monkeypatch.setattr(LAUNCHER.shutil, "which", lambda _name: None)
    monkeypatch.setattr(LAUNCHER.sys, "platform", "unsupported")

    assert LAUNCHER.main() == 1
    output = capsys.readouterr()
    assert "PHP CLI não encontrado" in output.err
    assert "python -B setupOnmyoji.py" in output.err
    assert not (tmp_path / "tmp").exists()


def test_uses_installed_php_without_asking_permission(tmp_path, monkeypatch):
    executable = tmp_path / "php.exe"
    monkeypatch.setattr(LAUNCHER.shutil, "which", lambda name: str(executable) if name == "php" else None)
    monkeypatch.setattr(LAUNCHER, "validate_php", lambda path: path == executable)
    confirmation = Mock()
    monkeypatch.setattr(LAUNCHER, "confirm_php_installation", confirmation)

    assert LAUNCHER.require_php(tmp_path) == executable
    confirmation.assert_not_called()


def test_uses_managed_php_if_path_finds_an_incompatible_version(tmp_path, monkeypatch):
    old = tmp_path / "old/php.exe"
    managed = tmp_path / "configs/web-runtime/php/8.5.11-x64/php.exe"
    monkeypatch.setattr(LAUNCHER.sys, "platform", "win32")
    monkeypatch.setattr(LAUNCHER.shutil, "which", lambda _name: str(old))
    monkeypatch.setattr(LAUNCHER, "windows_php_candidates", lambda root: [managed])
    check = Mock(side_effect=[False, True])
    monkeypatch.setattr(LAUNCHER, "validate_php", check)

    assert LAUNCHER.require_php(tmp_path) == managed
    assert [call.args[0] for call in check.call_args_list] == [old, managed]


@pytest.mark.parametrize("answer", ["", "n", "X", EOFError, KeyboardInterrupt])
def test_declined_php_does_not_install_or_launch_server(tmp_path, monkeypatch, capsys, answer):
    web = tmp_path / "webui"
    public = web / "public"
    public.mkdir(parents=True)
    (public / "setup.php").touch()
    (web / "setup_router.php").touch()
    monkeypatch.setattr(LAUNCHER, "ROOT", tmp_path)
    monkeypatch.setattr(LAUNCHER.sys, "platform", "win32")
    monkeypatch.setattr(LAUNCHER, "find_php", lambda _root: None)
    monkeypatch.setattr(LAUNCHER, "windows_php_installation", lambda _root: "PHP privado da instância.")
    install, serve = Mock(), Mock()
    monkeypatch.setattr(LAUNCHER, "install_windows_php", install)
    monkeypatch.setattr(LAUNCHER, "run_session", serve)
    prompt = Mock(side_effect=answer if isinstance(answer, type) else None, return_value=answer)
    monkeypatch.setattr("builtins.input", prompt)

    assert LAUNCHER.main() == LAUNCHER.CONTINUE_CONSOLE
    assert "PHP cancelada" in capsys.readouterr().out
    assert "[s/N]" in prompt.call_args.args[0]
    install.assert_not_called()
    serve.assert_not_called()


def test_launches_windows_server_with_the_new_private_php(tmp_path, monkeypatch):
    web = tmp_path / "webui"
    public = web / "public"
    public.mkdir(parents=True)
    (public / "setup.php").touch()
    (web / "setup_router.php").touch()
    php = tmp_path / "configs/web-runtime/php/8.5.11-x64/php.exe"
    monkeypatch.setattr(LAUNCHER, "ROOT", tmp_path)
    monkeypatch.setattr(LAUNCHER.sys, "platform", "win32")
    monkeypatch.setattr(LAUNCHER, "find_php", lambda _root: None)
    monkeypatch.setattr(LAUNCHER, "windows_php_installation", lambda _root: "PHP privado da instância.")
    monkeypatch.setattr("builtins.input", lambda _prompt: "sim")
    install, serve = Mock(return_value=php), Mock(return_value="installed")
    monkeypatch.setattr(LAUNCHER, "install_windows_php", install)
    monkeypatch.setattr(LAUNCHER, "run_session", serve)

    assert LAUNCHER.main() == 0
    install.assert_called_once_with(tmp_path, LAUNCHER.validate_php, report=print)
    assert serve.call_args.args[:2] == (tmp_path, php)


def test_linux_revalidates_candidates_after_installation(tmp_path, monkeypatch):
    php8 = tmp_path / "bin/php83"
    php7 = tmp_path / "bin/php7"
    monkeypatch.setattr(LAUNCHER.sys, "platform", "linux")
    monkeypatch.setattr(LAUNCHER, "find_php", lambda _root: None)
    plan = SimpleNamespace(description="Instala o PHP CLI pelo gerenciador da distribuição.")
    monkeypatch.setattr(LAUNCHER, "linux_php_installation", lambda: plan)
    install = Mock(return_value=[php7, php8])
    monkeypatch.setattr(LAUNCHER, "install_linux_php", install)
    monkeypatch.setattr("builtins.input", lambda _prompt: "S")
    validation = Mock(side_effect=[False, True])
    monkeypatch.setattr(LAUNCHER, "validate_php", validation)

    assert LAUNCHER.require_php(tmp_path) == php8
    install.assert_called_once_with(plan)
    assert [call.args[0] for call in validation.call_args_list] == [php7, php8]


def test_linux_refuses_to_start_with_incompatible_package(tmp_path, monkeypatch):
    monkeypatch.setattr(LAUNCHER.sys, "platform", "linux")
    monkeypatch.setattr(LAUNCHER, "find_php", lambda _root: None)
    monkeypatch.setattr(LAUNCHER, "linux_php_installation", lambda: SimpleNamespace(description="PHP CLI da distribuição."))
    monkeypatch.setattr(LAUNCHER, "install_linux_php", lambda _plan: [tmp_path / "php"])
    monkeypatch.setattr(LAUNCHER, "validate_php", lambda _path: False)
    monkeypatch.setattr("builtins.input", lambda _prompt: "s")

    with pytest.raises(LAUNCHER.SetupLaunchError, match="não forneceram PHP CLI"):
        LAUNCHER.require_php(tmp_path)


def test_launch_retries_on_an_unavailable_port_and_opens_browser_after_readiness(tmp_path, monkeypatch, capsys):
    first_process, second_process = Mock(), Mock()
    spawn = Mock(side_effect=[first_process, second_process])
    port = Mock(side_effect=[43210, 43211])
    ready = Mock(side_effect=[False, True, True])
    stop = Mock()
    browser = Mock()
    monkeypatch.setattr(LAUNCHER, "available_port", port)
    monkeypatch.setattr(LAUNCHER.subprocess, "Popen", spawn)
    monkeypatch.setattr(LAUNCHER, "server_ready", ready)
    monkeypatch.setattr(LAUNCHER, "stop_server", stop)
    monkeypatch.setattr(LAUNCHER, "wait_for_stop", lambda _process, _path, _jobs: "console")
    monkeypatch.setattr(LAUNCHER.threading, "Thread", browser)
    monkeypatch.setenv("PHP_CLI_SERVER_WORKERS", "4")

    php = tmp_path / "php"
    stop_file = tmp_path / "tmp" / "web-ui" / "setup-test" / "stop"
    assert LAUNCHER.run_session(tmp_path, php, stop_file) == "console"

    first, second = spawn.call_args_list
    assert first.args[0] == [
        str(php), "-d", "display_errors=0", "-d", "max_execution_time=0",
        "-S", "127.0.0.1:43210", "-t",
        str(tmp_path / "webui" / "public"), str(tmp_path / "webui" / "setup_router.php"),
    ]
    retry_arguments = second.args[0]
    assert retry_arguments[retry_arguments.index("-S") + 1] == "127.0.0.1:43211"
    assert second.kwargs["cwd"] == str(tmp_path)
    env = second.kwargs["env"]
    assert env["ONMYOJI_SETUP_PYTHON"] == str(Path(sys.executable).resolve())
    assert env["ONMYOJI_SETUP_STOP_FILE"] == str(stop_file)
    assert "PHP_CLI_SERVER_WORKERS" not in env
    password, token = env["ONMYOJI_SETUP_PASSWORD"], env["ONMYOJI_SETUP_HEALTH_TOKEN"]
    assert ready.call_args_list[1].args == (second_process, 43211, password, token)
    browser.assert_called_once_with(
        target=LAUNCHER.open_browser, args=("http://127.0.0.1:43211/setup.php",), daemon=True
    )
    browser.return_value.start.assert_called_once()
    assert [call.args[0] for call in stop.call_args_list] == [first_process, second_process]
    assert password in capsys.readouterr().out


@pytest.mark.parametrize(("action", "exit_code"), [("console", 10), ("cancelled", 0), ("installed", 0)])
def test_launch_reports_action_and_removes_the_session_directory(tmp_path, monkeypatch, capsys, action, exit_code):
    docroot = tmp_path / "webui" / "public"
    docroot.mkdir(parents=True)
    (docroot / "setup.php").touch()
    (docroot.parent / "setup_router.php").touch()
    monkeypatch.setattr(LAUNCHER, "ROOT", tmp_path)
    monkeypatch.setattr(LAUNCHER, "require_php", lambda _root: tmp_path / "php")

    def run_session(root, php, stop_file):
        assert root == tmp_path
        assert php == tmp_path / "php"
        assert stop_file.is_absolute() and not stop_file.exists()
        assert stop_file.parent.is_dir()
        assert stop_file.parent.parent == tmp_path / "tmp" / "web-ui"
        return action

    monkeypatch.setattr(LAUNCHER, "run_session", run_session)
    assert LAUNCHER.main() == exit_code
    assert "Servidor do assistente encerrado" in capsys.readouterr().out
    assert list((tmp_path / "tmp" / "web-ui").iterdir()) == []


def test_launcher_supervises_jobs_until_the_wizard_exits(tmp_path, monkeypatch):
    stop = tmp_path / "stop"
    php = Mock()
    php.poll.return_value = None
    supervisor = Mock()
    supervisor.tick.side_effect = lambda: stop.write_text("cancelled", encoding="ascii")
    monkeypatch.setattr(LAUNCHER, "CHECK_INTERVAL", 0)

    assert LAUNCHER.wait_for_stop(php, stop, supervisor) == "cancelled"
    supervisor.tick.assert_called_once()


def test_setup_job_blocks_duplicates_and_hides_cancelled_challenge(tmp_path):
    directory = tmp_path / "tmp" / "web-ui" / "setup-test"
    directory.mkdir(parents=True)
    jobs.enqueue(tmp_path, directory, "login", "revision", "discovered-codex")
    with pytest.raises(InitialSetupError, match="em andamento"):
        jobs.enqueue(tmp_path, directory, "install", "revision")

    job = jobs.current_job(directory)
    jobs.publish(directory, job, "awaiting_authorization", "Confirme o código.",
                 url="https://auth.openai.com/codex/device", code="TEST-CODE")
    assert jobs.public_job(directory)["code"] == "TEST-CODE"
    assert jobs.request_cancel(directory) == {
        "kind": "login", "status": "running", "message": jobs.CANCEL_MESSAGE,
    }
    assert jobs.cancelled(directory, job)
