"""Entrega do reinício ao gestor e sequência executada fora do supervisor."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from onmyoji_daemon import management, supervisor_restart
from onmyoji_daemon.rpc import RpcError
from onmyoji_daemon.supervisor import Supervisor


def register_service(root):
    path = management.service_path(root)
    path.parent.mkdir(parents=True)
    management._write_json(root, path, {"name": "Akuma-test", "scope": "user", "root": str(root.resolve())})


def test_systemd_owns_the_restart_before_the_supervisor_exits(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    register_service(root)
    monkeypatch.setattr(supervisor_restart, "os", SimpleNamespace(name="posix", getpid=lambda: 42))
    monkeypatch.setattr(management, "_service_main_pid", lambda _root: 42)
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(supervisor_restart.subprocess, "run", run)
    assert supervisor_restart.handoff(root, "original") is None
    assert commands == [["systemctl", "--user", "--no-ask-password", "--no-block", "restart", "Akuma-test"]]
    with pytest.raises(RpcError) as error:
        supervisor_restart.handoff(root, "original", migrate=True)
    assert error.value.code == "update_requires_external_runner"
    assert len(commands) == 1


@pytest.mark.parametrize("migration_ok", [True, False])
def test_restart_after_update_migrates_with_service_stopped(tmp_path, monkeypatch, migration_ok):
    register_service(tmp_path)
    previous = {"instance": "original", "pid": 42}
    events = []
    monkeypatch.setattr(management, "_confirmed_daemon", lambda _root: previous)
    monkeypatch.setattr(supervisor_restart, "check_service_control", lambda _root: "running")
    monkeypatch.setattr(supervisor_restart, "control_service", lambda _root, action: events.append(action))

    @contextmanager
    def locked(_root):
        events.append("lock")
        yield
        events.append("unlock")

    def migrate(_root):
        events.append("migrate")
        return migration_ok, "layout"

    def confirm(_root, *, previous, service):
        assert previous == {"instance": "original", "pid": 42}
        assert service
        events.append("confirm")
        return True, "confirmed"

    monkeypatch.setattr(supervisor_restart, "initial_installation_lock", locked)
    monkeypatch.setattr(supervisor_restart, "verify_state_layout", migrate)
    monkeypatch.setattr(management, "_wait_for_daemon", confirm)

    assert supervisor_restart.restart(tmp_path, "original", migrate=True) == (
        (True, "confirmed") if migration_ok else (False, "layout")
    )
    assert events == ["stop", "lock", "migrate", "unlock"] + (["start", "confirm"] if migration_ok else [])


def test_pending_restart_rejects_duplicate_requests(tmp_path, monkeypatch):
    supervisor = Supervisor(tmp_path)
    supervisor.process_identity = {"instance": "original"}
    requests = []

    def handoff(root, instance, *, migrate):
        requests.append((root, instance, migrate))
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr(supervisor_restart, "handoff", handoff)
    try:
        assert supervisor.handle("daemon.restart", {}) == {"state": "accepted", "instance": "original"}
        with pytest.raises(RpcError) as error:
            supervisor.handle("daemon.restart", {"migrate": True})
        assert error.value.code == "restart_in_progress"
        assert requests == [(tmp_path.resolve(), "original", False)]
    finally:
        supervisor.rpc.close()


def test_local_restart_requires_runtime_ready_before_stopping(tmp_path, monkeypatch):
    monkeypatch.setattr(management, "_confirmed_daemon", lambda _root: {"instance": "original"})
    monkeypatch.setattr(management, "ensure_runtime", lambda _root, **_kwargs: (False, "runtime indisponível"))
    monkeypatch.setattr(management, "stop_background", lambda *_args, **_kwargs: pytest.fail("Parada sem runtime"))

    assert supervisor_restart.restart(tmp_path, "original") == (False, "runtime indisponível")
