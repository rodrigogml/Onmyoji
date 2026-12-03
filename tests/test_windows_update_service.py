from __future__ import annotations

import json
import os
import sys
from contextlib import nullcontext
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


def test_stop_does_not_send_control_if_already_stopped(service_instance, monkeypatch):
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

    def stop(name, action):
        command.append((name, action))
        instance.registry.state = service.SERVICE_STOPPED
        instance.registry.pid = 0

    def probe(pid):
        assert pid == previous_pid
        assert not command
        return nullcontext(lambda: not next(observations))

    monkeypatch.setattr(service, "_send_control", stop)
    monkeypatch.setattr(service, "_process_exit_probe", probe)
    monkeypatch.setattr(service.management, "daemon_reachable", lambda _root: next(reachable))
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: 0, sleep=lambda _time: None))
    service.control_service(instance.root, "stop")
    assert command == [(instance.name, "stop")]


def test_stop_accepts_a_slow_shutdown_when_the_process_is_inaccessible(service_instance, monkeypatch):
    instance = service_instance
    elapsed = 0.0

    def poll(_name):
        if elapsed >= 35:
            return service._ServiceStatus(service.SERVICE_STOPPED, 0)
        return service._ServiceStatus(service.SERVICE_RUNNING, instance.registry.pid)

    def sleep(interval):
        nonlocal elapsed
        elapsed += interval

    monkeypatch.setattr(service, "_query_status", poll)
    monkeypatch.setattr(service, "_send_control", lambda *_args: None)
    monkeypatch.setattr(service, "_process_exit_probe", lambda _pid: nullcontext(None))
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep))

    service.control_service(instance.root, "stop")

    assert elapsed == 35


@pytest.mark.parametrize(("version", "ready"), [("anterior", False), (None, True)])
def test_start_requires_rpc_for_the_current_service_pid_and_revision(service_instance, monkeypatch, version, ready):
    instance = service_instance
    instance.registry.state = service.SERVICE_STOPPED
    instance.registry.pid = 0
    elapsed = 0.0

    def sleep(interval):
        nonlocal elapsed
        elapsed += interval

    def start(_name, action):
        assert action == "start"
        instance.registry.state = service.SERVICE_RUNNING
        instance.registry.pid = 125

    monkeypatch.setattr(service, "_send_control", start)
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep))
    monkeypatch.setattr(service.management, "configuration_revision", lambda _root: "current")
    monkeypatch.setattr(service.management, "_confirmed_daemon", lambda _root: {
        "pid": instance.registry.pid, "setup_version": version or service.management.SETUP_VERSION,
        "configuration_revision": "current" if elapsed >= 35 else "previous",
    })
    if ready:
        service.control_service(instance.root, "start")
        assert elapsed == 35
    else:
        with pytest.raises(service.WindowsUpdateServiceError) as error:
            service.control_service(instance.root, "start")
        assert error.value.code == "service_readiness_failed"
        assert elapsed == service.READINESS_TIMEOUT


@pytest.mark.parametrize("authorized", [True, False])
def test_background_control_uses_only_current_token_permissions(service_instance, monkeypatch, authorized):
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

    monkeypatch.setattr(service.subprocess, "run", run)
    if authorized:
        service._send_control(instance.name, "stop")
        assert actions == [("direct", [str(executable), "stop", instance.name])]
    else:
        with pytest.raises(service.WindowsUpdateServiceError) as error:
            service._send_control(instance.name, "stop")
        assert error.value.code == "service_control_denied"
        assert not actions


def test_preflight_requires_both_directions_without_sending_control(service_instance, monkeypatch):
    instance = service_instance
    permissions = {"stop"}
    monkeypatch.setattr(service, "_can_control", lambda name, action: name == instance.name and action in permissions)
    monkeypatch.setattr(service, "_send_control", lambda *args: pytest.fail("A consulta não deve alterar o serviço"))
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.check_service_control(instance.root)
    assert error.value.code == "service_control_denied"
    permissions.add("start")
    assert service.check_service_control(instance.root) == "running"
    instance.file.unlink()
    assert service.check_service_control(instance.root) == "absent"


@pytest.fixture
def service_security_api(service_instance, monkeypatch):
    class Handle:
        def close(self):
            pass

    entries = [((0, 0), 64, "existing-user")]
    writes = []

    def add_grant(revision, rights, sid):
        assert revision == 2
        entries.append(((0, 0), rights, sid))

    acl = SimpleNamespace(
        GetAceCount=lambda: len(entries), GetAce=entries.__getitem__, GetAclRevision=lambda: 2,
        AddAccessAllowedAce=add_grant,
    )
    descriptor = SimpleNamespace(
        GetSecurityDescriptorDacl=lambda: acl, SetSecurityDescriptorDacl=lambda present, selected, defaulted: None,
    )

    def open_service(manager, name, rights):
        assert name == service_instance.name
        assert rights == 0x00060000
        return Handle()

    identity = SimpleNamespace(sid="panel-user", kind=1)

    def lookup_account(_host, account):
        assert account == r"host\painel"
        return identity.sid, "host", identity.kind

    installed = {
        "ntsecuritycon": SimpleNamespace(READ_CONTROL=0x00020000, WRITE_DAC=0x00040000),
        "pywintypes": SimpleNamespace(error=OSError),
        "win32api": SimpleNamespace(GetComputerName=lambda: "host"),
        "win32security": SimpleNamespace(
            LookupAccountName=lookup_account, SidTypeUser=1, DACL_SECURITY_INFORMATION=4,
            ACCESS_ALLOWED_ACE_TYPE=0, ACCESS_DENIED_ACE_TYPE=1, INHERIT_ONLY_ACE=8,
        ),
        "win32service": SimpleNamespace(
            OpenSCManager=lambda *args: Handle(), OpenService=open_service,
            QueryServiceObjectSecurity=lambda handle, information: descriptor,
            SetServiceObjectSecurity=lambda handle, information, value: writes.append((information, value)),
        ),
    }
    for module, implementation in installed.items():
        monkeypatch.setitem(sys.modules, module, implementation)
    return SimpleNamespace(identity=identity, entries=entries, writes=writes)


def test_provisioning_grants_only_start_and_stop_to_one_user(service_instance, service_security_api):
    security = service_security_api
    for _attempt in range(2):
        service.grant_service_control(service_instance.root, r".\painel")
    assert security.entries == [((0, 0), 64, "existing-user"), ((0, 0), 48, "panel-user")]
    assert len(security.writes) == 1 and security.writes[0][0] == 4


def test_provisioning_rejects_groups(service_instance, service_security_api):
    security = service_security_api
    security.identity.kind = 2
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.grant_service_control(service_instance.root, r".\painel")
    assert error.value.code == "service_account_invalid"
    assert not security.writes


def test_provisioning_preserves_existing_explicit_denial(service_instance, service_security_api):
    security = service_security_api
    denied = ((1, 0), service.SERVICE_STOP, security.identity.sid)
    security.entries.insert(0, denied)
    with pytest.raises(service.WindowsUpdateServiceError) as error:
        service.grant_service_control(service_instance.root, r".\painel")
    assert error.value.code == "service_permission_failed"
    assert security.entries == [denied, ((0, 0), 64, "existing-user")]
    assert not security.writes
