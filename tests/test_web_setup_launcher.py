from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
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

    assert LAUNCHER.main() == 1
    output = capsys.readouterr()
    assert "PHP CLI não encontrado" in output.err
    assert "python -B setupOnmyoji.py" in output.err
    assert not (tmp_path / "tmp").exists()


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
    monkeypatch.setattr(LAUNCHER, "require_php", lambda: tmp_path / "php")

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
