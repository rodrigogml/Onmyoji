"""Valida a autorização do painel nos fluxos de cadastro e reparo do serviço."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from onmyoji_daemon import cli, management, windows_update_service


OPERATOR_SID = "S-1-5-21-1-2-3-1001"
OTHER_SID = "S-1-5-21-1-2-3-1002"


@pytest.fixture
def windows_install(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    record = management.service_path(root)
    record.parent.mkdir(parents=True)
    events = []

    def run(arguments, **_options):
        assert arguments[-1] in {"install", "remove"}
        events.append((arguments[-1], arguments[arguments.index("--service-name") + 1]))
        return subprocess.CompletedProcess(arguments, 0, stdout="", stderr="")

    def configure_account(name, account, password):
        assert name == "Shikigami-Lab"
        assert password == "senha da fixture"
        events.append(("logon", account))
        return True, account

    def provision(instance, account="", *, registered_name=None):
        assert instance == root
        events.append(("grant", account, registered_name))
        return OPERATOR_SID

    def resolve(account):
        events.append(("resolve", account))
        return OTHER_SID if account else OPERATOR_SID

    monkeypatch.setattr(management, "os", SimpleNamespace(name="nt", environ=os.environ, pathsep=os.pathsep))
    monkeypatch.setattr(management, "platform", SimpleNamespace(system=lambda: "Windows"))
    monkeypatch.setattr(management, "subprocess", SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr(management, "is_installed", lambda _root: True)
    monkeypatch.setattr(management, "running_process", lambda _root: None)
    monkeypatch.setattr(management, "ensure_runtime", lambda _root, *, allow_install: (True, ""))
    monkeypatch.setattr(management, "daemon_python", lambda _root: root / "venv/Scripts/python.exe")
    monkeypatch.setattr(management, "prepare_windows_service_host", lambda _root: (True, ""))
    monkeypatch.setattr(management, "_set_windows_service_account", configure_account)
    monkeypatch.setattr(windows_update_service, "provision_service_control", provision)
    monkeypatch.setattr(windows_update_service, "resolve_service_operator", resolve)
    return SimpleNamespace(root=root, record=record, events=events)


def test_windows_install_enrols_panel_operator_without_a_separate_action(windows_install):
    instance = windows_install

    ok, message = management.install_service(instance.root, "Shikigami-Lab", "Serviço de teste")

    assert ok, message
    assert instance.events == [
        ("resolve", ""),
        ("install", "Shikigami-Lab"),
        ("grant", OPERATOR_SID, "Shikigami-Lab"),
    ]
    assert json.loads(instance.record.read_text(encoding="utf-8"))["run_as_user"] == "LocalSystem"


def test_windows_install_accepts_panel_account_separately_from_service_logon(windows_install):
    instance = windows_install
    runtime_account = r"LAB\servico"
    panel_account = r"LAB\operador"

    ok, message = management.install_service(
        instance.root,
        "Shikigami-Lab",
        "Serviço de teste",
        windows_account=runtime_account,
        windows_password="senha da fixture",
        windows_update_account=panel_account,
    )

    assert ok, message
    assert instance.events[:2] == [("resolve", panel_account), ("install", "Shikigami-Lab")]
    assert set(instance.events[2:]) == {
        ("logon", runtime_account),
        ("grant", OTHER_SID, "Shikigami-Lab"),
    }
    published = instance.record.read_text(encoding="utf-8")
    assert json.loads(published)["run_as_user"] == runtime_account
    assert "senha da fixture" not in published


def test_windows_install_removes_new_service_if_panel_permission_fails(windows_install, monkeypatch):
    instance = windows_install

    def deny(root, account="", *, registered_name=None):
        assert root == instance.root
        instance.events.append(("grant", account, registered_name))
        raise windows_update_service.WindowsUpdateServiceError(
            "service_permission_failed", "ACL do serviço indisponível.",
        )

    monkeypatch.setattr(windows_update_service, "provision_service_control", deny)

    ok, message = management.install_service(instance.root, "Shikigami-Lab", "Serviço de teste")

    assert not ok
    assert "ACL do serviço indisponível." in message
    assert instance.events == [
        ("resolve", ""),
        ("install", "Shikigami-Lab"),
        ("grant", OPERATOR_SID, "Shikigami-Lab"),
        ("remove", "Shikigami-Lab"),
    ]
    assert not instance.record.exists()


def test_windows_install_does_not_repair_or_remove_a_service_it_did_not_create(windows_install, monkeypatch):
    instance = windows_install

    def duplicate(arguments, **_options):
        assert arguments[-1] == "install"
        instance.events.append(("install", "Shikigami-Lab"))
        return subprocess.CompletedProcess(arguments, 1, stdout="", stderr="O nome já está em uso no SCM.")

    monkeypatch.setattr(management.subprocess, "run", duplicate)

    ok, message = management.install_service(instance.root, "Shikigami-Lab", "Serviço de teste")

    assert not ok and "já está em uso" in message
    assert instance.events == [("resolve", ""), ("install", "Shikigami-Lab")]
    assert not instance.record.exists()


def test_windows_install_validates_panel_account_before_registering_service(windows_install, monkeypatch):
    instance = windows_install

    def invalid_account(_account):
        raise windows_update_service.WindowsUpdateServiceError(
            "service_account_invalid", "Conta inválida.",
        )

    monkeypatch.setattr(windows_update_service, "resolve_service_operator", invalid_account)

    ok, message = management.install_service(
        instance.root, "Shikigami-Lab", "Serviço de teste", windows_update_account="conta inválida",
    )

    assert not ok and "Conta inválida." in message
    assert not instance.events
    assert not instance.record.exists()


@pytest.mark.parametrize("operator", ["", r"LAB\outro-operador"])
def test_windows_repair_applies_permissions_without_reinstalling(windows_install, operator):
    instance = windows_install
    assert management.install_service(instance.root, "Shikigami-Lab", "Serviço de teste")[0]
    instance.events.clear()
    before = instance.record.read_bytes()

    ok, message = management.repair_service_permissions(instance.root, windows_update_account=operator)

    assert ok, message
    assert instance.events == [("grant", operator, None)]
    assert instance.record.read_bytes() == before


def test_windows_repair_reports_permission_failure_and_preserves_service(windows_install, monkeypatch):
    instance = windows_install
    assert management.install_service(instance.root, "Shikigami-Lab", "Serviço de teste")[0]
    instance.events.clear()
    before = instance.record.read_bytes()

    def deny(root, account="", *, registered_name=None):
        assert root == instance.root and not account and registered_name is None
        raise windows_update_service.WindowsUpdateServiceError(
            "service_permission_failed", "ACL do serviço indisponível.",
        )

    monkeypatch.setattr(windows_update_service, "provision_service_control", deny)

    ok, message = management.repair_service_permissions(instance.root)

    assert not ok
    assert "ACL do serviço indisponível." in message
    assert not instance.events
    assert instance.record.read_bytes() == before


@pytest.fixture
def protected_operator(tmp_path, monkeypatch):
    instance = SimpleNamespace(root=tmp_path.resolve(), name="Shikigami-Lab", token_sid=OPERATOR_SID, value=None,
                               grants=[], writes=[])
    record = management.service_path(instance.root)
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "name": instance.name, "root": str(instance.root), "platform": "Windows",
        "windows_update_account": r"LAB\conta-na-configuracao",
    }), encoding="utf-8")

    def open_key(hive, path, *, access):
        assert hive == "machine"
        assert path == f"SYSTEM\\CurrentControlSet\\Services\\{instance.name}"
        return nullcontext(access)

    def query_value(right, name):
        assert right == 1 and name == "OnmyojiWebUpdateOperatorSid"
        if instance.value is None:
            raise FileNotFoundError(name)
        return instance.value

    def set_value(right, name, reserved, kind, value):
        assert right == 2 and name == "OnmyojiWebUpdateOperatorSid"
        assert reserved == 0 and kind == 1
        instance.value = value, kind
        instance.writes.append(value)

    def verify_registration(root, name):
        assert (root, name) == (instance.root, instance.name)

    def grant(name, sid):
        assert name == instance.name
        instance.grants.append(sid)

    token = SimpleNamespace(close=lambda: None)
    fakes = {
        "winreg": SimpleNamespace(
            HKEY_LOCAL_MACHINE="machine", KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=1,
            OpenKey=open_key, QueryValueEx=query_value, SetValueEx=set_value,
        ),
        "ntsecuritycon": SimpleNamespace(TOKEN_QUERY=8),
        "pywintypes": SimpleNamespace(error=OSError),
        "win32api": SimpleNamespace(GetCurrentProcess=lambda: "setup"),
        "win32security": SimpleNamespace(
            TokenUser=1, SidTypeUser=1, OpenProcessToken=lambda _process, _access: token,
            GetTokenInformation=lambda _token, _kind: (instance.token_sid, 0),
            LookupAccountSid=lambda _host, _sid: ("operador", "LAB", 1),
            ConvertStringSidToSid=lambda sid: sid, ConvertSidToStringSid=lambda sid: sid,
        ),
    }
    for name, implementation in fakes.items():
        monkeypatch.setitem(sys.modules, name, implementation)
    monkeypatch.setattr(windows_update_service, "os", SimpleNamespace(name="nt", path=os.path))
    monkeypatch.setattr(windows_update_service, "_validate_registration", verify_registration)
    monkeypatch.setattr(windows_update_service, "_grant_service_rights", grant)
    return instance


def test_windows_provisioning_repairs_the_protected_operator_with_another_token(protected_operator):
    instance = protected_operator

    assert windows_update_service.provision_service_control(instance.root) == OPERATOR_SID
    assert instance.value == (OPERATOR_SID, 1)
    assert instance.writes == [OPERATOR_SID]

    instance.token_sid = OTHER_SID
    assert windows_update_service.provision_service_control(instance.root) == OPERATOR_SID
    assert instance.grants == [OPERATOR_SID, OPERATOR_SID]
    assert instance.writes == [OPERATOR_SID]


def test_windows_provisioning_rejects_a_corrupt_protected_operator(protected_operator):
    instance = protected_operator
    instance.value = (r"LAB\operador", 1)

    with pytest.raises(windows_update_service.WindowsUpdateServiceError) as error:
        windows_update_service.provision_service_control(instance.root)

    assert error.value.code == "service_account_invalid"
    assert not instance.grants
    assert not instance.writes


@pytest.mark.parametrize(("command", "extras", "operation"), [
    ("install-service", ["--name", "Shikigami-Lab", "--description", "Serviço de teste"], "install_service"),
    ("repair-service-permissions", [], "repair_service_permissions"),
])
def test_cli_passes_an_explicit_windows_panel_account(tmp_path, monkeypatch, command, extras, operation):
    calls = []

    def mocked_operation(root, *_args, windows_update_account, **_kwargs):
        calls.append((root, windows_update_account))
        return True, "Conta configurada."

    monkeypatch.setattr(cli, "os", SimpleNamespace(_exit=lambda _code: None))
    monkeypatch.setattr(cli.management, operation, mocked_operation)

    assert cli.main([
        "--onmyoji-root", str(tmp_path), command, *extras, "--windows-update-account", r"LAB\painel",
    ]) == 0
    assert calls == [(tmp_path.resolve(), r"LAB\painel")]
