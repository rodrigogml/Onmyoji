from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from onmyoji_daemon import windows_update_service as service


@pytest.fixture
def service_instance(tmp_path, monkeypatch):
    name = "Onmyoji-Lab.@_01"
    executable = tmp_path / "Runtime Python" / "python.exe"
    module = tmp_path / "onmyoji-daemon" / "src" / "onmyoji_daemon" / "windows_service.py"
    host = service.management.service_path(tmp_path)
    host.parent.mkdir(parents=True)
    host.write_text(json.dumps({"name": name, "root": str(tmp_path.resolve()), "platform": "Windows"}), encoding="utf-8")
    registry = SimpleNamespace(
        image='"' + str(executable.parent / "pythonservice.exe") + '"',
        class_name=str(module.with_suffix("")) + ".OnmyojiManagedService",
        pid=124,
        state=service.SERVICE_RUNNING,
    )
    monkeypatch.setattr(service, "os", SimpleNamespace(name="nt", path=os.path))
    monkeypatch.setattr(service, "_registered_host", lambda _name: (registry.image, registry.class_name))
    monkeypatch.setattr(service, "_query_status", lambda _name: service._ServiceStatus(registry.state, registry.pid))
    monkeypatch.setattr(service.management, "daemon_python", lambda _root: executable)
    monkeypatch.setattr(service.management, "daemon_reachable", lambda _root: False)
    monkeypatch.setattr(service.management, "running_process", lambda _root: None)
    return SimpleNamespace(root=tmp_path.resolve(), name=name, registry=registry, file=host)


def test_queries_numerical_status_and_absence(service_instance):
    instance = service_instance
    assert service.inspect_service(instance.root) == "running"
    instance.registry.state = service.SERVICE_STOPPED
    instance.registry.pid = 0
    assert service.inspect_service(instance.root) == "stopped"
    instance.file.unlink()
    assert service.inspect_service(instance.root) == "absent"


@pytest.mark.parametrize("state", [2, 3, 5, 6, 7])
def test_refuses_transitional_or_paused_service(service_instance, state):
    service_instance.registry.state = state
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.inspect_service(service_instance.root)
    assert error.value.code == "service_transition"


@pytest.mark.parametrize("change", ["name", "root", "image", "class"])
def test_rejects_a_service_record_that_does_not_prove_instance_ownership(service_instance, monkeypatch, change):
    instance = service_instance
    if change in {"name", "root"}:
        record = json.loads(instance.file.read_text(encoding="utf-8"))
        record[change] = "outro serviço" if change == "name" else str(instance.root.parent)
        instance.file.write_text(json.dumps(record), encoding="utf-8")
    elif change == "image":
        instance.registry.image += " --argumento"
    else:
        instance.registry.class_name = str(instance.root.parent / "windows_service.OnmyojiManagedService")

    def unexpected(*args):
        pytest.fail("O controle não deve executar sem comprovar a instância")

    monkeypatch.setattr(service, "_send_control", unexpected)
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.control_service(instance.root, "stop")
    assert error.value.code == "service_registration_mismatch"


@pytest.mark.parametrize("registered", [True, False])
def test_refuses_a_local_supervisor_outside_the_service(service_instance, monkeypatch, registered):
    instance = service_instance
    if not registered:
        instance.file.unlink()
    monkeypatch.setattr(service.management, "running_process", lambda _root: {"pid": 901})

    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.inspect_service(instance.root)
    assert error.value.code == "service_runtime_conflict"


def test_legacy_supervisor_blocks_merge_even_without_a_registered_service(service_instance, monkeypatch):
    instance = service_instance
    instance.file.unlink()
    marker = instance.root / "configs/daemon/runtime/supervisor.lock"
    marker.parent.mkdir()
    marker.write_text(json.dumps({"root": str(instance.root), "pid": 901}), encoding="utf-8")
    monkeypatch.setattr(service, "_pid_alive", lambda pid: pid == 901)
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.inspect_service(instance.root)
    assert error.value.code == "service_runtime_conflict"

    monkeypatch.setattr(service, "_pid_alive", lambda _pid: False)
    assert service.inspect_service(instance.root) == "absent"


def test_stop_does_not_request_elevation_if_already_stopped(service_instance, monkeypatch):
    instance = service_instance
    instance.registry.state = service.SERVICE_STOPPED
    instance.registry.pid = 0
    monkeypatch.setattr(service, "_send_control", lambda *args: pytest.fail("O serviço já está parado"))
    service.control_service(instance.root, "stop")


def test_stop_waits_for_the_old_pid_and_local_rpc_to_clear(service_instance, monkeypatch):
    instance = service_instance
    command = []
    previous_pid = instance.registry.pid
    observations = iter([True, False, False])
    reachable = iter([False, True, False])

    def stop(root, name, action):
        command.append((root, name, action))
        instance.registry.state = service.SERVICE_STOPPED
        instance.registry.pid = 0

    def pid_alive(pid):
        assert pid == previous_pid
        return next(observations)

    monkeypatch.setattr(service, "_send_control", stop)
    monkeypatch.setattr(service, "_pid_alive", pid_alive)
    monkeypatch.setattr(service.management, "daemon_reachable", lambda _root: next(reachable))
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: 0, sleep=lambda _time: None))
    service.control_service(instance.root, "stop")
    assert command == [(instance.root, instance.name, "stop")]


@pytest.mark.parametrize(("version", "ready"), [("anterior", False), (None, True)])
def test_start_requires_rpc_for_the_current_service_pid_and_revision(service_instance, monkeypatch, version, ready):
    instance = service_instance
    instance.registry.state = service.SERVICE_STOPPED
    instance.registry.pid = 0

    def start(_root, _name, action):
        assert action == "start"
        instance.registry.state = service.SERVICE_RUNNING
        instance.registry.pid = 125

    monkeypatch.setattr(service, "_send_control", start)
    monkeypatch.setattr(service, "READINESS_TIMEOUT", 0)
    monkeypatch.setattr(service.management, "configuration_revision", lambda _root: "current")
    monkeypatch.setattr(service.management, "_confirmed_daemon", lambda _root: {
        "pid": instance.registry.pid, "setup_version": version or service.management.SETUP_VERSION,
        "configuration_revision": "current",
    })
    if ready:
        service.control_service(instance.root, "start")
    else:
        with pytest.raises(service.WindowsUpdateServiceError) as error:
            service.control_service(instance.root, "start")
        assert error.value.code == "service_readiness_failed"


@pytest.mark.parametrize("authorized", [True, False])
def test_only_uses_elevation_if_current_token_lacks_service_rights(service_instance, monkeypatch, authorized):
    instance = service_instance
    executable = instance.root / "mock system" / "sc.exe"
    actions = []
    monkeypatch.setattr(service, "_system_sc", lambda: executable)
    monkeypatch.setattr(service, "_can_control", lambda _name, _action: authorized)
    monkeypatch.setattr(service.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def run(args, **kwargs):
        actions.append(("direct", args))
        assert kwargs["cwd"] == executable.parent
        assert kwargs["creationflags"] == service.subprocess.CREATE_NO_WINDOW
        return SimpleNamespace(returncode=0)

    def run_elevated(path, action, name):
        actions.append(("runas", [str(path), action, name]))
        return 0

    monkeypatch.setattr(service.subprocess, "run", run)
    monkeypatch.setattr(service, "_run_elevated", run_elevated)
    service._send_control(instance.root, instance.name, "stop")
    assert actions == [("direct" if authorized else "runas", [str(executable), "stop", instance.name])]


def test_native_uac_decline_is_reported_as_cancellation(tmp_path, monkeypatch):
    executable = tmp_path / "mock Windows System32" / "sc.exe"

    def shell_execute(pointer):
        arguments = pointer._obj
        assert arguments.verb == "runas"
        assert arguments.file == str(executable)
        assert arguments.parameters == "stop service-1"
        assert arguments.directory == str(executable.parent)
        assert arguments.show == 0
        return False

    def unused(*args):
        pytest.fail("Não deve existir processo de controle após cancelamento do UAC")

    shell = SimpleNamespace(ShellExecuteExW=shell_execute)
    kernel = SimpleNamespace(WaitForSingleObject=unused, GetExitCodeProcess=unused, CloseHandle=unused)
    monkeypatch.setattr(service.ctypes, "WinDLL", lambda dll, **_kwargs: shell if dll == "shell32" else kernel, raising=False)
    monkeypatch.setattr(service.ctypes, "get_last_error", lambda: service.ERROR_CANCELLED, raising=False)
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service._run_elevated(executable, "stop", "service-1")
    assert error.value.code == "uac_cancelled"
