"""Verifica a atualização do executável configurado pela API administrativa."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import shutil
import sys
import threading
import time
import tomllib
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_external_update import ExternalCodexUpdater
from onmyoji_daemon import codex_external_package
from onmyoji_daemon.setup_codex_install import CodexRelease
from onmyoji_daemon.web_conversations import codex_configuration, codex_updates
from onmyoji_daemon.web_conversations.service import CODEX_SETTINGS_PATH, start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in


@pytest.mark.parametrize("method, changed", [("external", True), ("manual", True), ("managed", True), ("external", False)],
                         ids=["external", "manual", "managed", "external-unchanged"])
def test_updates_the_configured_installation_and_reports_the_effective_version(tmp_path, monkeypatch, method, changed):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    gateway = gateway_for(tmp_path)
    create_admin(php, tmp_path)
    managed = method == "managed"
    prefix = tmp_path / ("state/codex-cli/bin/versions" if managed else "opt/codex")
    active = prefix / "original" / "codex.exe"
    selected = prefix / "current" / "codex.exe" if managed else active
    active.parent.mkdir(parents=True)
    active.write_text("1.0.0", encoding="utf-8")
    system = tmp_path / "configs/onmyoji-system.toml"
    with system.open("a", encoding="utf-8") as file:
        file.write(f"executable = {json.dumps(str(active))}\nmodel_reasoning_effort = 'medium'\n")

    release = CodexRelease("2.0.0", "test-target", "a" * 64, None, ())
    begin = threading.Event()
    finish = threading.Event()
    external_run = ExternalCodexUpdater.run
    calls = []

    def probe(root, path, *, active):
        binary = Path(path).resolve(strict=True)
        return {"path": str(binary), "version": binary.read_text(encoding="utf-8")}

    def catalog(root, candidate):
        identifier, effort = ("fixture", "medium") if candidate["version"] == "1.0.0" else ("new-model", "low")
        return [{"id": identifier, "label": identifier, "efforts": [{"id": effort, "label": effort}],
                 "default_effort": effort, "is_default": True}]

    def install(root, report, cancelled, *, release):
        calls.append(release)
        begin.set()
        assert finish.wait(10)
        selected.parent.mkdir()
        selected.write_text(release.version, encoding="utf-8")
        return selected

    def run(updater, root, cancelled):
        calls.append(updater.executable)
        assert gateway._codex_update_mutating.is_set()
        begin.set()
        assert finish.wait(10)
        external_run(updater, root, cancelled)

    def updater(configured, path, version):
        assert Path(configured) == path == active
        assert version in ("latest", release.version)
        if method == "manual":
            return None
        script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_text(sys.argv[2], encoding='utf-8')"
        command = (sys.executable, "-B", "-c", script, str(path), release.version if changed else "1.0.0")
        return ExternalCodexUpdater(configured, command)

    package = codex_external_package.ExternalCodexPackage(active, active, "1.0.0", release.target)

    @contextmanager
    def publish_manual():
        calls.append(str(active))
        assert gateway._codex_update_mutating.is_set()
        begin.set()
        assert finish.wait(10)
        active.write_text(release.version, encoding="utf-8")
        yield active

    @contextmanager
    def prepare_manual(root, installed, confirmed, report, cancelled):
        assert installed == package and confirmed == release
        yield SimpleNamespace(replace=publish_manual)

    for module in (codex_configuration, codex_updates):
        monkeypatch.setattr(module, "probe_executable", probe)
        monkeypatch.setattr(module, "cli_model_catalog", catalog)
    monkeypatch.setattr(codex_updates, "managed_codex_executables", lambda _root: [active] if managed else [])
    monkeypatch.setattr(codex_updates, "latest_codex_release", lambda _: release)
    monkeypatch.setattr(codex_updates, "managed_codex_release_executable", lambda *_: selected)
    monkeypatch.setattr(codex_updates, "install_codex", install)
    monkeypatch.setattr(codex_updates, "external_codex_updater", updater)
    monkeypatch.setattr(codex_external_package, "external_codex_package", lambda *_: package)
    monkeypatch.setattr(codex_external_package, "latest_external_codex_release", lambda *_: release)
    monkeypatch.setattr(codex_external_package, "prepare_external_codex_package", prepare_manual)
    monkeypatch.setattr(ExternalCodexUpdater, "run", run)

    browser, _ = new_browser()
    api = start_web_conversations(gateway)
    assert api is not None
    with closing(gateway.database), closing(api), panel(php, tmp_path, monkeypatch) as (url, process):
        csrf = csrf_from(sign_in(browser, url, server=process))
        status, before = request(browser, url, CODEX_SETTINGS_PATH)
        assert status == 200
        revision = before["settings"]["revision"]

        def act(action, **fields):
            return request(browser, url, CODEX_SETTINGS_PATH, {"action": action, "revision": revision, **fields}, csrf=csrf)

        assert act("update_start", plan="unconfirmed")[0] == 409
        assert act("update_plan", path=str(tmp_path / "other.exe"))[0] == 400
        status, result = act("update_plan")
        assert status == 200, result
        plan = result["plan"]
        assert plan["can_update"] and plan["current_path"] == str(active) and plan["target_path"] == str(selected)
        assert plan["target_version"] == release.version
        assert calls == []

        status, operation = act("update_start", plan=plan["id"])
        assert status == 202 and begin.wait(4), operation
        try:
            assert act("update_start", plan=plan["id"])[0] == 409
            status, pending = request(browser, url, CODEX_SETTINGS_PATH)
            assert status == 200 and pending["settings"]["update_job"]["job"] == operation["job"]
            assert act("update_status", job=operation["job"])[0] == 202
        finally:
            finish.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status, result = act("update_status", job=operation["job"])
            if status != 202:
                break
            time.sleep(0.05)
        assert status == 200, result
        if not changed:
            assert result["state"] == "failed" and "1.0.0" in result["message"]
            assert request(browser, url, CODEX_SETTINGS_PATH) == (200, before)
            assert calls == [str(active)]
            return
        assert result["state"] == "succeeded", result
        assert result["settings"]["version"] == "2.0.0"
        assert result["settings"]["executable"] == str(selected)
        assert result["settings"]["model"] == "new-model"
        assert result["settings"]["reasoning_effort"] == "low"
        assert calls == ([release] if managed else [str(active)])
        assert active.read_text(encoding="utf-8") == ("1.0.0" if managed else "2.0.0")
        if not managed:
            assert not (tmp_path / "state/codex-cli").exists()
        data = tomllib.loads(system.read_text(encoding="utf-8"))["codex"]
        assert data["executable"] == str(selected)
