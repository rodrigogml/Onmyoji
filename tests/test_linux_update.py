"""Exercita a atualização Linux com systemd e supervisor simulados."""
from __future__ import annotations

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon import management, setup_initial, state_layout
from webui import linux_update


@pytest.fixture
def instance(tmp_path: Path, monkeypatch):
    root = tmp_path / "Test Shikigami"
    root.mkdir()
    daemon = {"reachable": False, "identity": None, "live": set()}
    monkeypatch.setattr(management, "_confirmed_daemon", lambda _root: daemon["identity"])
    monkeypatch.setattr(management, "daemon_reachable", lambda _root: daemon["reachable"])
    monkeypatch.setattr(management, "_pid_alive", lambda pid: pid in daemon["live"])
    monkeypatch.setattr(management, "daemon_python", lambda _root: root / "venv/bin/python")
    monkeypatch.setattr(management, "configuration_revision", lambda _root: "current")
    monkeypatch.setattr(linux_update, "systemctl", lambda: "/usr/bin/systemctl")
    monkeypatch.setattr(linux_update.subprocess, "run", Mock(side_effect=AssertionError("Não execute o systemd real.")))
    return root, daemon


def write_json(path: Path, values: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values), encoding="utf-8")


def register(root: Path, scope: str = "system", **overrides) -> linux_update.ServiceUnit:
    write_json(management.service_path(root), {
        "name": "test-daemon", "scope": scope, "root": str(root), "platform": "Linux", **overrides,
    })
    return linux_update.ServiceUnit("test-daemon.service", scope)


def unit_properties(root: Path, unit: linux_update.ServiceUnit, *, state="inactive", pid=0, **changes):
    python = management.daemon_python(root)
    arguments = f"{python} -m onmyoji_daemon.cli --onmyoji-root {root} run"
    return {
        "Id": unit.name, "LoadState": "loaded", "ActiveState": state, "MainPID": str(pid), "ControlPID": "0",
        "FragmentPath": str(unit.path), "WorkingDirectory": str(root), "NeedDaemonReload": "no",
        "ExecStart": f"{{ path={python} ; argv[]={arguments} ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid={pid} ; code=(null) ; status=0/0 }}",
        **changes,
    }


def manager_result(properties):
    return "".join(f"{key}={value}\n" for key, value in properties.items())


def identity(pid: int, *, version=management.SETUP_VERSION, revision="current"):
    return {"pid": pid, "instance": "verified-rpc", "setup_version": version, "configuration_revision": revision}


def test_local_absent_installed_and_running(instance, monkeypatch):
    root, daemon = instance
    assert linux_update.run(root, "inspect") == {"ok": True, "status": "absent"}
    management.manifest_path(root).parent.mkdir(parents=True)
    management.manifest_path(root).touch()
    assert linux_update.run(root, "inspect") == {"ok": True, "status": "stopped"}

    pid = 4062
    write_json(management.process_path(root), {"root": str(root), "pid": pid})
    daemon.update(identity=identity(pid), live={pid})
    assert linux_update.run(root, "inspect") == {"ok": True, "status": "running"}

    def stop(directory):
        assert directory == root
        daemon.update(identity=None, live=set())
        return True, "Encerrado."

    monkeypatch.setattr(management, "stop_background", stop)
    start = Mock(return_value=(True, "Pronto."))
    monkeypatch.setattr(management, "start_background", start)
    assert linux_update.run(root, "stop") == {"ok": True}
    assert linux_update.run(root, "start") == {"ok": True}
    start.assert_called_once_with(root, timeout=management.UPDATE_DAEMON_READY_TIMEOUT)
    linux_update.subprocess.run.assert_not_called()


def test_unconfirmed_legacy_process_refuses_migration(instance, monkeypatch):
    root, daemon = instance
    daemon["live"].add(4062)
    legacy = root / "configs" / "daemon" / "runtime" / "supervisor.lock"
    write_json(legacy, {"root": str(root), "pid": 4062})
    migrate = Mock()
    monkeypatch.setattr(state_layout, "migrate", migrate)

    result = linux_update.run(root, "migrate")

    assert result["error"]["code"] == "service_state_unknown"
    migrate.assert_not_called()


def test_migration_waits_for_verified_stop_under_installation_lock(instance, monkeypatch):
    root, daemon = instance
    events = []

    @contextmanager
    def lock(locked_root):
        assert locked_root == root
        events.append("locked")
        yield
        events.append("unlocked")

    monkeypatch.setattr(setup_initial, "initial_installation_lock", lock)
    migrate = Mock(side_effect=lambda _root: events.append("migrate"))
    monkeypatch.setattr(state_layout, "migrate", migrate)
    daemon["identity"] = identity(4062)
    assert linux_update.run(root, "migrate")["error"]["code"] == "service_still_running"
    migrate.assert_not_called()

    daemon["identity"] = None
    assert linux_update.run(root, "migrate") == {"ok": True}
    migrate.assert_called_once_with(root)
    assert events == ["locked", "unlocked", "locked", "migrate", "unlocked"]


@pytest.mark.parametrize("scope", ["user", "system"])
def test_systemd_controls_fixed_unit_then_checks_rpc(instance, monkeypatch, scope):
    root, daemon = instance
    unit = register(root, scope)
    status, pid = "active", 4062
    daemon.update(identity=identity(pid), live={pid})
    actions = []
    elapsed = 0.0
    ready_at = 0.0

    def sleep(interval):
        nonlocal elapsed
        elapsed += interval

    monkeypatch.setattr(linux_update, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep))
    monkeypatch.setattr(management, "_confirmed_daemon", lambda _root: daemon["identity"] if elapsed >= ready_at else None)

    def systemd(command, **kwargs):
        nonlocal status, pid, elapsed, ready_at
        assert command[:4] == ["/usr/bin/systemctl", "--no-ask-password", "--no-pager", "--" + scope]
        assert command[-2:] == ["--", unit.name]
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["check"] is False
        operation = command[-3]
        if operation == "show":
            return subprocess.CompletedProcess(command, 0, manager_result(unit_properties(root, unit, state=status, pid=pid)), "")
        assert operation in ("stop", "start")
        actions.append(operation)
        if operation == "stop":
            status, pid = "inactive", 0
            daemon.update(identity=None, live=set())
        else:
            assert kwargs["timeout"] == management.UPDATE_DAEMON_READY_TIMEOUT
            elapsed = 25.0
            ready_at = 60.0
            status, pid = "active", 4063
            daemon.update(identity=identity(pid), live={pid})
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(linux_update.subprocess, "run", systemd)
    assert linux_update.run(root, "inspect") == {"ok": True, "status": "running"}
    assert linux_update.run(root, "stop") == {"ok": True}
    assert linux_update.run(root, "inspect") == {"ok": True, "status": "stopped"}
    assert linux_update.run(root, "start") == {"ok": True}
    assert actions == ["stop", "start"]
    assert elapsed == ready_at == 60.0


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"WorkingDirectory": "/different-instance"}, "service_registration_mismatch"),
        ({"ExecStart": "{ path=/tmp/other ; argv[]=/tmp/other ; ignore_errors=no ; status=0 }"}, "service_registration_mismatch"),
        ({"LoadState": "not-found"}, "service_registration_mismatch"),
        ({"NeedDaemonReload": "yes"}, "service_registration_mismatch"),
        ({"ActiveState": "activating"}, "service_transition"),
        ({"ActiveState": "inactive", "ControlPID": "123"}, "service_state_unknown"),
        ({"ActiveState": "unknown"}, "service_state_unknown"),
        ({"MainPID": ""}, "service_state_unknown"),
    ],
)
def test_systemd_unknown_or_foreign_unit_prevents_migration(instance, monkeypatch, changes, code):
    root, _daemon = instance
    unit = register(root)
    properties = unit_properties(root, unit, **changes)
    systemd = Mock(return_value=subprocess.CompletedProcess([], 0, manager_result(properties), ""))
    monkeypatch.setattr(linux_update.subprocess, "run", systemd)
    migrate = Mock()
    monkeypatch.setattr(state_layout, "migrate", migrate)

    result = linux_update.run(root, "migrate")

    assert result["error"]["code"] == code
    assert systemd.call_count == 1 and systemd.call_args.args[0][-3] == "show"
    migrate.assert_not_called()


def test_invalid_local_service_registration_does_not_call_systemd(instance):
    root, _daemon = instance
    register(root, name="--all")

    assert linux_update.run(root, "start")["error"]["code"] == "service_registration_mismatch"
    linux_update.subprocess.run.assert_not_called()


def test_systemd_unavailable_never_means_stopped(instance, monkeypatch):
    root, _daemon = instance
    register(root, "user")
    systemd = Mock(return_value=subprocess.CompletedProcess([], 1, "", "Private systemd stderr"))
    monkeypatch.setattr(linux_update.subprocess, "run", systemd)
    migrate = Mock()
    monkeypatch.setattr(state_layout, "migrate", migrate)

    result = linux_update.run(root, "migrate")

    assert result["error"]["code"] == "service_state_unknown"
    assert "Private systemd" not in result["error"]["message"]
    migrate.assert_not_called()


def test_systemd_refuses_conflicting_local_daemon(instance, monkeypatch):
    root, daemon = instance
    unit = register(root)
    daemon.update(identity=identity(4062), live={4062})
    stopped = manager_result(unit_properties(root, unit))
    systemd = Mock(return_value=subprocess.CompletedProcess([], 0, stopped, ""))
    monkeypatch.setattr(linux_update.subprocess, "run", systemd)

    result = linux_update.run(root, "start")

    assert result["error"]["code"] == "service_runtime_conflict"
    assert systemd.call_count == 1 and systemd.call_args.args[0][-3] == "show"


def test_systemd_denial_returns_failure_without_interactive_retry(instance, monkeypatch):
    root, _daemon = instance
    unit = register(root)
    stopped = manager_result(unit_properties(root, unit))
    systemd = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, stopped, ""),
        subprocess.CompletedProcess([], 1, "", "Interactive authentication required."),
    ])
    monkeypatch.setattr(linux_update.subprocess, "run", systemd)

    result = linux_update.run(root, "start")

    assert result["error"]["code"] == "service_control_failed"
    assert [call.args[0][-3] for call in systemd.call_args_list] == ["show", "start"]
    assert all("--no-ask-password" in call.args[0] for call in systemd.call_args_list)


def test_systemd_running_without_current_version_is_not_ready(instance, monkeypatch):
    root, daemon = instance
    unit = register(root)
    daemon.update(identity=identity(4062, revision="previous"), live={4062})
    active = manager_result(unit_properties(root, unit, state="active", pid=4062))
    systemd = Mock(return_value=subprocess.CompletedProcess([], 0, active, ""))
    monkeypatch.setattr(linux_update.subprocess, "run", systemd)
    ticks = iter([0, management.UPDATE_DAEMON_READY_TIMEOUT])
    monkeypatch.setattr(linux_update, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    result = linux_update.run(root, "start")

    assert result["error"]["code"] == "service_readiness_failed"
    assert str(management.UPDATE_DAEMON_READY_TIMEOUT) in result["error"]["message"]
    assert [call.args[0][-3] for call in systemd.call_args_list] == ["show", "show"]
