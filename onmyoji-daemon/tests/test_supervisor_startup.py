from __future__ import annotations

import shutil
import subprocess
import threading

import pytest

from onmyoji_daemon import supervisor as supervisor_module
from onmyoji_daemon.rpc import call
from onmyoji_daemon.supervisor import Supervisor, endpoint


def test_supervisor_serves_rpc_while_an_enabled_service_is_starting(tmp_path, monkeypatch):
    """O endpoint responde antes de o gateway terminar sua inicialização."""
    supervisor = Supervisor(tmp_path)
    supervisor.services["telegram"].enabled = True
    initializing = threading.Event()
    release = threading.Event()
    failures = []

    def start(name):
        if name == "telegram":
            initializing.set()
            assert release.wait(5)
        else:
            assert name == "task-scheduler"
        supervisor.services[name].state = "running"
        return supervisor.status(name)

    def run():
        try:
            supervisor.run_forever()
        except Exception as error:
            failures.append(error)

    monkeypatch.setattr(supervisor, "start", start)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert initializing.wait(2)
        address = endpoint(tmp_path)
        ping = call(*address, "ping", timeout=1)
        assert ping["service"] == "onmyoji-daemon"
        assert ping["state"] == "running"
        assert ping["instance"] == supervisor.process_identity["instance"]
        services = call(*address, "list-services", timeout=1)
        telegram = next(service for service in services if service["name"] == "telegram")
        assert telegram["enabled"] is True
        assert telegram["state"] == "starting"
        assert telegram["pid"] is None
        scheduler = next(service for service in services if service["name"] == "task-scheduler")
        assert scheduler["enabled"] and scheduler["state"] == "starting"
        release.set()
        assert call(*address, "shutdown", timeout=1) == {"state": "stopping"}
    finally:
        release.set()
        supervisor.stop_event.set()
        thread.join(3)
    assert not thread.is_alive()
    assert failures == []
    assert not supervisor.endpoint_file.exists()
    assert not supervisor.process_file.exists()
    assert not supervisor.lock_file.exists()


def test_shutdown_during_initialization_does_not_start_later_services(tmp_path, monkeypatch):
    """Uma parada aceita por RPC cancela as partidas ainda pendentes."""
    supervisor = Supervisor(tmp_path)
    supervisor.services["telegram"].enabled = True
    supervisor.services["mini-apps"].enabled = True
    initializing = threading.Event()
    release = threading.Event()
    started = []
    failures = []

    def start(name):
        started.append(name)
        initializing.set()
        assert release.wait(5)
        supervisor.services[name].state = "running"
        return supervisor.status(name)

    def run():
        try:
            supervisor.run_forever()
        except Exception as error:
            failures.append(error)

    monkeypatch.setattr(supervisor, "start", start)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert initializing.wait(2)
        address = endpoint(tmp_path)
        services = call(*address, "list-services", timeout=1)
        assert {service["name"]: service["state"] for service in services if service["enabled"]} == {
            "telegram": "starting", "mini-apps": "starting", "task-scheduler": "starting",
        }
        assert call(*address, "shutdown", timeout=1) == {"state": "stopping"}
        assert supervisor.stop_event.is_set()
        assert started == ["telegram"]
    finally:
        release.set()
        supervisor.stop_event.set()
        thread.join(3)
    assert not thread.is_alive()
    assert failures == []
    assert started == ["telegram"]
    assert all(service.state == "stopped" for service in supervisor.services.values())
    assert not supervisor.endpoint_file.exists()


@pytest.mark.parametrize(("scenario", "expected_warning"), [
    ("missing_rule", "archived_sessions"),
    ("missing_git", "Git"),
    ("no_repository", None),
])
def test_startup_gitignore_diagnostic_preserves_files_and_rpc(tmp_path, monkeypatch, scenario, expected_warning):
    """Registra falhas do Git sem atrasar o RPC ou alterar o repositório."""
    ignore = tmp_path / ".gitignore"
    original = b"/configs/\r\n/state/\r\n/tmp/\r\n"
    ignore.write_bytes(original)
    git_metadata = {}
    if scenario != "no_repository":
        git = shutil.which("git")
        if not git:
            pytest.skip("Git indisponível para preparar o repositório de teste.")
        subprocess.run([git, "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
        subprocess.run([git, "add", "--", ".gitignore"], cwd=tmp_path, check=True, capture_output=True)
        for name in ("HEAD", "config", "index"):
            path = tmp_path / ".git" / name
            git_metadata[path] = path.read_bytes()
    if scenario == "missing_git":
        monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))

    supervisor = Supervisor(tmp_path)
    checking = threading.Event()
    continue_check = threading.Event()
    reported = threading.Event()
    failures = []
    validate = supervisor_module.validate_gitignore
    report = supervisor._report_gitignore_diagnostics

    def wait_before_validation(root):
        checking.set()
        assert continue_check.wait(5)
        return validate(root)

    def report_then_signal():
        try:
            report()
        finally:
            reported.set()

    def run():
        try:
            supervisor.run_forever()
        except Exception as error:
            failures.append(error)

    monkeypatch.setattr(supervisor_module, "validate_gitignore", wait_before_validation)
    monkeypatch.setattr(supervisor, "_report_gitignore_diagnostics", report_then_signal)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert checking.wait(2)
        address = endpoint(tmp_path)
        assert call(*address, "ping", timeout=1)["state"] == "running"
        assert not reported.is_set()

        continue_check.set()
        assert reported.wait(6)
        assert call(*address, "ping", timeout=1)["state"] == "running"
        log = supervisor.log_root / "supervisor.log"
        if expected_warning is None:
            assert not log.exists()
        else:
            diagnostic = log.read_text(encoding="utf-8")
            assert "[WARNING]" in diagnostic
            assert expected_warning in diagnostic
        assert ignore.read_bytes() == original
        assert all(path.read_bytes() == contents for path, contents in git_metadata.items())
        assert call(*address, "shutdown", timeout=1) == {"state": "stopping"}
    finally:
        continue_check.set()
        supervisor.stop_event.set()
        thread.join(6)
    assert not thread.is_alive()
    assert failures == []


def test_shutdown_does_not_wait_for_gitignore_diagnostic(tmp_path, monkeypatch):
    """A parada do daemon independe da disponibilidade do Git."""
    supervisor = Supervisor(tmp_path)
    checking = threading.Event()
    release = threading.Event()
    reported = threading.Event()
    report = supervisor._report_gitignore_diagnostics

    def pending_validation(_root):
        checking.set()
        assert release.wait(5)
        return ("Diagnóstico concluído depois de a parada ter sido solicitada.",)

    def report_then_signal():
        try:
            report()
        finally:
            reported.set()

    monkeypatch.setattr(supervisor_module, "validate_gitignore", pending_validation)
    monkeypatch.setattr(supervisor, "_report_gitignore_diagnostics", report_then_signal)
    thread = threading.Thread(target=supervisor.run_forever, daemon=True)
    thread.start()
    try:
        assert checking.wait(2)
        assert call(*endpoint(tmp_path), "shutdown", timeout=1) == {"state": "stopping"}
        thread.join(2)
        assert not thread.is_alive()
        assert not reported.is_set()
    finally:
        supervisor.stop_event.set()
        release.set()
        reported.wait(3)
        thread.join(3)
    assert not (supervisor.log_root / "supervisor.log").exists()


def test_rpc_failure_stops_supervisor_and_removes_runtime_markers(tmp_path, monkeypatch):
    """Falha do transporte em sua thread não deixa o processo principal aguardando."""
    supervisor = Supervisor(tmp_path)

    def unavailable(_stop_event):
        raise OSError("RPC indisponível")

    monkeypatch.setattr(supervisor.rpc, "serve_forever", unavailable)

    with pytest.raises(OSError, match="RPC indisponível"):
        supervisor.run_forever()

    assert supervisor.stop_event.is_set()
    assert not supervisor.endpoint_file.exists()
    assert not supervisor.process_file.exists()
    assert not supervisor.lock_file.exists()


def test_stopping_supervisor_does_not_launch_or_recover_services(tmp_path, monkeypatch):
    """Pedidos de partida e recuperação respeitam a parada já solicitada."""
    supervisor = Supervisor(tmp_path)
    supervisor.stop_event.set()
    service = supervisor.services["telegram"]
    service.enabled = True
    service.state = "failed"
    monkeypatch.setattr("onmyoji_daemon.supervisor.subprocess.Popen", lambda *_args, **_kwargs: pytest.fail("O supervisor está encerrando."))
    try:
        assert supervisor.start("telegram")["state"] == "stopped"
        service.state = "failed"
        monkeypatch.setattr(supervisor, "start", lambda _name: pytest.fail("A recuperação não inicia novos processos durante a parada."))
        supervisor._recover_enabled_services_once()
        assert service.state == "failed"
    finally:
        supervisor.rpc.close()
