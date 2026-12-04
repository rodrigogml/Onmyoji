"""Exercita a configuração do Codex pela sessão administrativa do painel."""

from contextlib import closing
from pathlib import Path
import shutil
import ssl
import threading
import time
import tomllib
from urllib.request import HTTPSHandler

import pytest

from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.web_conversations import codex_configuration
from onmyoji_daemon.web_conversations.service import CODEX_SETTINGS_PATH, start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in, tls_certificate
from webui import start


def test_settings_require_authenticated_discovery_and_save_compatible_defaults(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    old = tmp_path / "old" / "codex.exe"
    new = tmp_path / "new" / "codex.exe"
    for binary in (old, new):
        binary.parent.mkdir()
        binary.touch()
    system_path = tmp_path / "configs" / "onmyoji-system.toml"
    with system_path.open("a", encoding="utf-8") as system:
        system.write(f"executable = '{old.as_posix()}'\nmodel_reasoning_effort = 'medium'\n")
    codex_path = codex_home(tmp_path) / "config.toml"
    codex_path.parent.mkdir(parents=True)
    codex_path.write_text('[mcp_servers.fixture]\ncommand = "fixture"\n', encoding="utf-8")
    workspace = gateway.settings.project
    discovered = {"path": str(new), "version": "2.0.0"}
    versions = {str(old): "1.0.0", str(new): "2.0.0"}
    probed = []
    finish_discovery = threading.Event()

    def probe(_root, path, *, active):
        probed.append(path)
        return {"path": str(Path(path)), "version": versions[str(Path(path))]}

    def model(identifier, efforts, default, *, is_default=False):
        return {"id": identifier, "label": identifier, "efforts": [{"id": effort, "label": effort} for effort in efforts],
                "default_effort": default, "is_default": is_default}

    def catalog(_root, candidate):
        if Path(candidate["path"]) == old:
            return [model("fixture", ["medium"], "medium", is_default=True)]
        return [model("quick", ["low"], "low"), model("new-default", ["high", "low"], "high", is_default=True),
                model("automatic", [], "")]

    def discover(_root, _active, *, cancelled, on_found):
        on_found(discovered)
        finish_discovery.wait(10)
        return [discovered]

    monkeypatch.setattr(codex_configuration, "probe_executable", probe)
    monkeypatch.setattr(codex_configuration, "cli_model_catalog", catalog)
    monkeypatch.setattr(codex_configuration, "discover_executables", discover)
    certificate, key = tls_certificate(tmp_path)
    client_context = ssl.create_default_context(cafile=str(certificate))
    browser, _ = new_browser(HTTPSHandler(context=client_context))
    guest, _ = new_browser(HTTPSHandler(context=client_context))
    api = start_web_conversations(gateway)
    assert api is not None
    report = {"ok": True, "checks": [{"id": "binary", "label": "Executável", "status": "ok", "detail": "1.0.0"}]}
    monkeypatch.setattr(api.server.codex_configuration, "diagnostics", lambda: report)
    with (closing(gateway.database), closing(api),
          panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, process)):
        assert request(guest, url, CODEX_SETTINGS_PATH)[0] == 401
        diagnostic_path = CODEX_SETTINGS_PATH + "?diagnostics=1"
        assert request(guest, url, diagnostic_path)[0] == 401
        csrf = csrf_from(sign_in(browser, url, server=process))
        assert request(browser, url, diagnostic_path) == (200, report)
        assert request(browser, url, diagnostic_path, {}, csrf=csrf)[0] == 400
        assert request(browser, url, CODEX_SETTINGS_PATH + "?extra=1")[0] == 400
        assert request(browser, url, CODEX_SETTINGS_PATH, {}, method="PATCH", csrf=csrf)[0] == 405
        status, result = request(browser, url, CODEX_SETTINGS_PATH)
        assert status == 200, result
        settings = result["settings"]
        assert (settings["version"], settings["default_model"]) == ("1.0.0", "fixture")
        revision = settings["revision"]

        def act(action, **fields):
            return request(browser, url, CODEX_SETTINGS_PATH, {"action": action, "revision": revision, **fields},
                           method="POST", csrf=csrf)

        assert request(browser, url, CODEX_SETTINGS_PATH, {"action": "discover", "revision": revision})[0] == 403
        assert act("validate", path=str(new))[0] == 409
        status, result = act("discover")
        assert status == 202
        job = result["job"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, result = act("discover", job=job)
            if result.get("candidates"):
                break
            time.sleep(.02)
        assert (status, result) == (202, {"ok": True, "job": job, "candidates": [discovered]})
        assert act("validate", path=str(tmp_path / "other.exe"))[0] == 409
        assert act("validate", path=str(new)) == (200, {"ok": True, "candidate": discovered})
        finish_discovery.set()
        assert act("save_executable", path=str(new), version="1.0.0")[0] == 409
        status, result = act("save_executable", **discovered)
        assert status == 200, result
        settings = result["settings"]
        assert (settings["executable"], settings["version"]) == (str(new), "2.0.0")
        assert (settings["model"], settings["reasoning_effort"]) == ("new-default", "high")
        assert [model["id"] for model in settings["models"]] == ["quick", "new-default", "automatic"]
        assert act("save_defaults", model="quick", reasoning_effort="low")[0] == 409
        revision = settings["revision"]
        assert act("save_defaults", model="quick", reasoning_effort="high")[0] == 400
        status, result = act("save_defaults", model="quick", reasoning_effort="")
        assert status == 200, result
        assert result["settings"]["reasoning_effort"] == "low"
        revision = result["settings"]["revision"]
        status, result = act("save_defaults", model="automatic", reasoning_effort="")
        assert status == 200, result
        assert result["settings"]["reasoning_effort"] == ""
        revision = result["settings"]["revision"]
        assert act("save_defaults", show_comments="true")[0] == 400
        assert act("save_defaults", reasoning_summary="raw")[0] == 400
        before = probed[:]
        status, result = act("save_defaults", show_comments=True, reasoning_summary="detailed", show_execution=True)
        assert status == 200, result
        assert probed == before
        revision = result["settings"]["revision"]
        assert result["settings"] == {"revision": revision, "show_comments": True, "reasoning_summary": "detailed",
                                      "show_execution": True}
        changes = {"sandbox_mode": "read-only", "approval_policy": "never", "additional_writable_directories": []}
        assert act("save_permissions", **{**changes, "sandbox_mode": "unknown"})[0] == 400
        status, result = act("save_permissions", **changes)
        assert status == 200, result
        assert all(result["settings"]["permissions"][key] == value for key, value in changes.items())

    system = tomllib.loads(system_path.read_text(encoding="utf-8"))["codex"]
    codex = tomllib.loads(codex_path.read_text(encoding="utf-8"))
    assert system["executable"] == str(new) and Path(system["project_directory"]) == workspace
    assert system["model"] == codex["model"] == "automatic"
    assert system["model_reasoning_effort"] == ""
    assert (system["show_comments"], system["model_reasoning_summary"], system["show_execution"]) == (True, "detailed", True)
    assert "model_reasoning_effort" not in codex
    assert system["sandbox_mode"] == codex["sandbox_mode"] == "read-only"
    assert system["approval_policy"] == codex["approval_policy"] == "never"
    assert codex["mcp_servers"] == {"fixture": {"command": "fixture"}}
    assert all(Path(path) in (old, new) for path in probed)
