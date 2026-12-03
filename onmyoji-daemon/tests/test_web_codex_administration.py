"""Configuração autenticada das políticas e diagnóstico local do Codex."""
from __future__ import annotations

import threading
import tomllib
from types import SimpleNamespace

import pytest

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.codex_cli_configuration import CodexCliConfigurationError
from onmyoji_daemon.setup_initial import config_path, default_system, load_system, save_system
from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations import codex_diagnostics
from onmyoji_daemon.web_conversations.codex_configuration import WebCodexConfiguration


@pytest.fixture
def installation(tmp_path):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "relatórios").mkdir()
    telegram = root / "configs" / "daemon" / "services" / "telegram"
    telegram.mkdir(parents=True)
    (telegram / "config.toml").write_text("schema_version=1\n", encoding="utf-8")
    (root / "configs" / "daemon" / "daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    NotificationConfiguration(root).configure({"telegram_receiver_enabled": False})
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    data = {**default_system(), "executable": str(executable), "project_directory": str(workspace),
            "model": "fixture-model", "sandbox_mode": "read-only", "approval_policy": "never"}
    saved, message = save_system(root, data)
    assert saved, message
    gateway = Gateway(Settings.load(root, telegram))
    yield gateway, WebCodexConfiguration(gateway), executable, workspace
    gateway.stop_event.set()
    gateway.deliveries._executor.shutdown(wait=True)
    gateway.database.close()


def permission_request(configuration, **overrides):
    return {"action": "save_permissions", "revision": configuration._configuration()[1],
            "sandbox_mode": "workspace-write", "approval_policy": "on-request",
            "additional_writable_directories": ["relatórios"], **overrides}


def test_permissions_save_updates_gateway_and_instance_without_probing_cli(installation, monkeypatch):
    gateway, configuration, _, workspace = installation

    def unexpected_probe(*args, **kwargs):
        pytest.fail("Salvar permissões não consulta o executável nem o catálogo de modelos.")

    monkeypatch.setattr("onmyoji_daemon.web_conversations.codex_configuration.probe_executable", unexpected_probe)
    fields = permission_request(configuration)
    status, result = configuration.execute(fields)
    assert status == 200
    assert result["settings"]["revision"] != fields["revision"]
    permissions = result["settings"]["permissions"]
    assert permissions["sandbox_mode"] == gateway.settings.sandbox == "workspace-write"
    assert permissions["approval_policy"] == gateway.settings.approval == "on-request"
    assert permissions["additional_writable_directories"] == ["relatórios"]
    assert gateway._app_sandbox_policy()["writableRoots"] == [str(workspace), str(workspace / "relatórios")]
    published = load_system(configuration.root)
    assert published["project_directory"] == str(workspace)
    assert published["model"] == gateway.settings.model == "fixture-model"
    native = tomllib.loads(config_path(configuration.root).read_text(encoding="utf-8"))
    assert native["sandbox_mode"] == "workspace-write"
    assert native["approval_policy"] == "on-request"
    assert native["sandbox_workspace_write"]["writable_roots"] == ["relatórios"]

    with pytest.raises(CodexCliConfigurationError, match="configuração mudou") as caught:
        configuration.execute(fields)
    assert caught.value.code == "revision_conflict"


@pytest.mark.parametrize("overrides", [
    {"sandbox_mode": "custom"}, {"approval_policy": "custom"},
    {"additional_writable_directories": ["."]},
    {"additional_writable_directories": ["missing"]},
    {"additional_writable_directories": ["relatórios", "relatórios"]},
])
def test_permissions_reject_invalid_values_before_publication(installation, overrides):
    gateway, configuration, _, _ = installation
    request = permission_request(configuration, **overrides)
    with pytest.raises(CodexCliConfigurationError) as caught:
        configuration.execute(request)
    assert caught.value.code == "invalid_execution_permissions"
    assert configuration._configuration()[1] == request["revision"]
    assert gateway.settings.sandbox == "read-only"


def test_permissions_cannot_change_workspace_or_interrupt_a_reserved_turn(installation):
    gateway, configuration, _, _ = installation
    fields = permission_request(configuration)
    with pytest.raises(ValueError):
        configuration.execute({**fields, "workspace": "elsewhere"})
    gateway._slots["reserved"] = SimpleNamespace(done=threading.Event())
    with pytest.raises(CodexCliConfigurationError) as caught:
        configuration.execute(fields)
    assert caught.value.code == "configuration_busy"
    assert configuration._configuration()[1] == fields["revision"]
    gateway._slots["reserved"].done.set()
    assert configuration.execute(fields)[0] == 200


def test_default_service_tier_requires_model_support_and_falls_back_for_legacy_requests(installation, monkeypatch):
    gateway, configuration, executable, _ = installation
    chosen = {"id": "fixture-model", "label": "Test", "efforts": [{"id": "low", "label": "Low"}],
              "default_effort": "low", "is_default": True, "service_tiers": [{"id": "fast", "label": "Fast"}]}
    other = {**chosen, "id": "other-model", "is_default": False, "service_tiers": []}
    monkeypatch.setattr("onmyoji_daemon.web_conversations.codex_configuration.probe_executable",
                        lambda *args, **kwargs: {"path": str(executable), "version": "0.173.0"})
    monkeypatch.setattr("onmyoji_daemon.web_conversations.codex_configuration.cli_model_catalog",
                        lambda *args, **kwargs: [chosen, other])

    def request(model, **fields):
        return configuration.execute({"action": "save_defaults", "revision": configuration._configuration()[1],
                                      "model": model, "reasoning_effort": "low", **fields})[1]["settings"]

    assert request("fixture-model", service_tier="fast")["service_tier"] == "fast"
    assert gateway.settings.service_tier == load_system(configuration.root)["service_tier"] == "fast"
    assert request("fixture-model")["service_tier"] == "fast"
    with pytest.raises(CodexCliConfigurationError) as caught:
        request("other-model", service_tier="fast")
    assert caught.value.code == "invalid_execution_preferences"
    assert gateway.settings.service_tier == "fast"
    assert request("other-model")["service_tier"] == ""
    assert gateway.settings.service_tier == load_system(configuration.root)["service_tier"] == ""


@pytest.mark.parametrize("response,expected", [({"status": "ready"}, "ok"), ({"status": "notConfigured"}, "warning"),
                                               ({"status": "updateRequired"}, "warning"), ({"status": {"unknown": True}}, "unknown"),
                                               (CodexProtocolError("private probe output", rpc_code=-32601), "unknown")])
def test_diagnostics_use_only_bounded_read_only_rpcs_on_the_active_epoch(installation, monkeypatch, response, expected):
    gateway, configuration, executable, _ = installation
    monkeypatch.setattr(codex_diagnostics, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(codex_diagnostics, "probe_executable", lambda *args, **kwargs: {"path": str(executable), "version": "0.173.0"})
    calls = []

    def call(method, params=None, **kwargs):
        calls.append((method, params, kwargs))
        if method == "account/read":
            return {"account": {"type": "chatgpt", "email": "private@example.test"}, "requiresOpenaiAuth": True}
        if method == "model/list":
            return {"data": [{"model": "private-model-id"}], "nextCursor": "must-not-paginate"}
        if isinstance(response, Exception):
            raise response
        return response

    gateway.app_server = SimpleNamespace(running=lambda: True, launch_executable=str(executable),
                                         state="initialized", process_epoch="active", request=call)
    result = configuration.diagnostics()
    checks = {check["id"]: check for check in result["checks"]}
    metadata = {"timeout": 2, "process_epoch": "active"}
    assert calls == [("account/read", {"refreshToken": False}, metadata),
                     ("model/list", {"limit": 1, "includeHidden": False}, metadata),
                     ("windowsSandbox/readiness", None, metadata)]
    assert checks["executable"]["status"] == "ok"
    assert checks["compatibility"]["status"] == "warning"
    assert checks["app-server"]["status"] == "ok"
    assert checks["login"]["status"] == "ok"
    assert checks["model-catalog"]["status"] == "ok"
    assert checks["windows-sandbox"]["status"] == expected
    assert str(executable) in checks["executable"]["detail"]
    assert str(executable) in checks["app-server"]["detail"]
    assert "0.173.0" not in checks["app-server"]["detail"]
    assert all(value not in repr(result) for value in ("private probe output", "private@example.test", "private-model-id", "must-not-paginate"))

    gateway.app_server.launch_executable = "previous-executable"
    calls.clear()
    checks = {check["id"]: check for check in configuration.diagnostics()["checks"]}
    assert checks["app-server"]["status"] == "warning"
    assert "previous-executable" in checks["app-server"]["detail"]
    assert checks["login"]["status"] == checks["model-catalog"]["status"] == "unknown"
    assert checks["windows-sandbox"]["status"] == "unknown"
    assert calls == []


def test_diagnostics_report_account_requirement_and_empty_catalog(installation, monkeypatch):
    gateway, configuration, executable, _ = installation
    monkeypatch.setattr(codex_diagnostics, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(codex_diagnostics, "probe_executable", lambda *args, **kwargs: {"path": str(executable), "version": "0.173.0"})
    account = {"account": None, "requiresOpenaiAuth": True}

    def call(method, _params, **_kwargs):
        return account if method == "account/read" else {"data": [{"model": "hidden", "hidden": True}]}

    gateway.app_server = SimpleNamespace(running=lambda: True, launch_executable=str(executable),
                                         state="initialized", process_epoch="active", request=call)
    checks = {check["id"]: check for check in configuration.diagnostics()["checks"]}
    assert checks["login"]["status"] == checks["model-catalog"]["status"] == "warning"
    assert "windows-sandbox" not in checks

    account["requiresOpenaiAuth"] = False
    checks = {check["id"]: check for check in configuration.diagnostics()["checks"]}
    assert checks["login"]["status"] == "ok"

    gateway.app_server = None
    checks = {check["id"]: check for check in configuration.diagnostics()["checks"]}
    assert checks["app-server"]["status"] == checks["login"]["status"] == checks["model-catalog"]["status"] == "unknown"
