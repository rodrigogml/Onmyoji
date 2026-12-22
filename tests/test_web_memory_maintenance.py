"""Migração administrada pelo painel em instâncias descartáveis."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import ssl
import subprocess
import sys
import time
from types import SimpleNamespace
import urllib.request

import pytest

from onmyoji_daemon import management, state_layout
from onmyoji_daemon.mcp.configuration import McpConfiguration, memory_configuration_revision
from onmyoji_daemon.mcp.memory import schema, vector_runtime
from onmyoji_daemon.mcp.memory.store import MemoryStore
from tests.test_web_conversations_http import request
from tests.test_web_mcp_memory_http import MEMORY_API, memory_panel
from tests.web_admin_http import csrf_from, new_browser, sign_in, tls_certificate
from webui import memory_maintenance as maintenance, start


def old_database(root: Path, *, old_folder=False, bad=False):
    path = root / "configs/mcp/memory/instructions.sqlite3" if old_folder else schema.database_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE instructions (
            id TEXT PRIMARY KEY, applies_when TEXT NOT NULL, instruction TEXT NOT NULL,
            keywords_json TEXT NOT NULL, applies_when_normalized TEXT NOT NULL UNIQUE)""")
        db.execute(schema.FTS)
        db.execute("INSERT INTO instructions VALUES (?,?,?,?,?)", (
            "private-id", "Ao revisar a agenda", "Consulte primeiro o calendário.",
            "{" if bad else '["revisão", "agenda", "calendário"]', "ao revisar a agenda"))
    return path


def version(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def wait_job(post, *, timeout=20, interval=.12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, reply = post("maintenance")
        assert status == 200, reply
        data = reply["data"]
        if data.get("job", {}).get("status") in ("success", "error"):
            return data
        time.sleep(interval)
    pytest.fail("A manutenção não terminou.")


def test_migration_http_authenticated_explicit_and_idempotent(tmp_path, monkeypatch):
    path = old_database(tmp_path)
    with memory_panel(tmp_path, monkeypatch) as (base, server, _):
        browser, _ = new_browser()
        assert request(browser, base, MEMORY_API, {"action": "maintenance"})[0] == 401
        csrf = csrf_from(sign_in(browser, base, server=server))

        def post(action, **params):
            return request(browser, base, MEMORY_API, {"csrf": csrf, "action": action, **params})

        status, reply = post("maintenance")
        assert status == 200, reply
        data = reply["data"]
        assert data["pending"] and data["total"] == 1 and data["daemon"] == "absent"
        assert all(private not in json.dumps(data) for private in ("private-id", "agenda", "sqlite3"))
        for action in ("list", "vectors"):
            status, conflict = post(action)
            assert status == 409 and conflict["code"] == "migration_required"
        accepted = {"confirm": True, "revision": data["revision"]}
        assert post("migrate", csrf="invalid", **accepted)[0] == 403
        assert request(browser, base, MEMORY_API, {"csrf": csrf, "action": "migrate", **accepted},
                       headers={"Origin": "https://external.invalid"})[0] == 403
        assert post("migrate", revision=data["revision"])[0] == 400
        assert post("migrate", **{**accepted, "confirm": 1})[0] == 400
        assert post("migrate", path="other", **accepted)[0] == 400
        assert post("migrate", revision="0" * 64, confirm=True)[0] == 409
        assert post("prepare", **accepted)[0] == 409
        assert version(path) == 0 and not list(path.parent.glob("*before*"))
        status, reply = post("migrate", **accepted)
        assert status == 202, reply
        assert reply["data"]["job"]["status"] == "queued"
        done = wait_job(post)
        assert done["job"]["status"] == "success", done
        assert done["schema"] == "current" and not done["pending"]
        assert post("migrate", **accepted)[0] == 409
        assert post("rebuild", confirm=True, revision=done["revision"])[0] == 409
        assert post("status")[1]["data"]["enabled"] is False
        assert post("list")[1]["data"]["total"] == 1
        assert version(path) == 1
        backup, = path.parent.glob("*before*")
        assert version(backup) == 0


def test_assisted_migration_reconnects_over_authenticated_https(tmp_path, monkeypatch):
    path = old_database(tmp_path)
    certificate, key = tls_certificate(tmp_path)
    context = ssl.create_default_context(cafile=str(certificate))
    with memory_panel(tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (base, server, _):
        def session():
            browser, _ = new_browser(urllib.request.HTTPSHandler(context=context))
            csrf = csrf_from(sign_in(browser, base, server=server))

            def post(action, *, origin=base, **fields):
                return request(browser, base, MEMORY_API, {"csrf": csrf, "action": action, **fields},
                               headers={"Origin": origin})

            return post

        first = session()
        plan = first("maintenance")[1]["data"]
        accepted = {"confirm": True, "revision": plan["revision"]}
        assert first("migrate", origin=base.replace("https:", "http:"), **accepted)[0] == 403
        assert first("migrate", **accepted)[0] == 202
        second = session()
        result = wait_job(second)
        assert result["job"]["status"] == "success" and version(path) == 1
        assert second("list")[1]["data"]["total"] == 1
        assert len(list(path.parent.glob("*before*"))) == 1


@pytest.mark.parametrize("old_folder", [False, True])
@pytest.mark.parametrize("active", [False, True])
def test_preview_and_verified_migration(tmp_path, monkeypatch, active, old_folder):
    path = old_database(tmp_path, old_folder=old_folder)
    daemons = [maintenance.Daemon("running", True, "before") if active else maintenance.Daemon("stopped", True)]
    monkeypatch.setattr(maintenance, "inspect_daemon", lambda root: daemons[-1])
    events = []

    def action(root, daemon, verb):
        events.append(verb)
        if verb == "stop":
            assert version(path) == 0
            daemons.append(maintenance.Daemon("stopped", True))
        else:
            assert version(schema.database_path(root)) == 1
            daemons.append(maintenance.Daemon("running", True, "after"))

    monkeypatch.setattr(maintenance, "control", action)
    plan, _, _ = maintenance.preview(tmp_path)
    assert plan["relocate"] is old_folder and plan["pending"]
    assert version(path) == 0 and not list(path.parent.glob("*before*"))
    maintenance.execute(tmp_path, "memory_migrate", plan["revision"], events.append)
    expected = (["move"] if old_folder else []) + ["backup", "convert", "verify"]
    assert events == (["stop", "stop", *expected, "start", "start"] if active else expected)
    store = MemoryStore(tmp_path, project=None)
    assert store.inspect("private-id")["instruction"]["instruction"] == "Consulte primeiro o calendário."
    assert store.search_page("calendário", 10, 0)["total"] == 1
    assert not (tmp_path / "configs/mcp/memory").exists()
    assert not maintenance.preview(tmp_path)[0]["pending"]


@pytest.mark.parametrize("change", ["daemon", "data", "stop", "ignored", "convert", "start", "no_restart"])
def test_recheck_and_fail_closed(tmp_path, monkeypatch, change):
    path = old_database(tmp_path)
    if change == "convert":
        def fail_insert(*args):
            raise sqlite3.OperationalError("private-data")
        monkeypatch.setattr(schema, "snapshot", fail_insert)
    daemons = [maintenance.Daemon("running", False, "one")]
    monkeypatch.setattr(maintenance, "inspect_daemon", lambda root: daemons[-1])
    actions = []

    def action(root, daemon, verb):
        actions.append(verb)
        if change == verb:
            raise OSError("private-data")
        if change == "ignored":
            return
        if verb == "stop":
            daemons.append(maintenance.Daemon("stopped"))
        elif change != "no_restart":
            daemons.append(maintenance.Daemon("running", False, "two"))

    monkeypatch.setattr(maintenance, "control", action)
    plan = maintenance.preview(tmp_path)[0]
    if change == "daemon":
        daemons.append(maintenance.Daemon("running", False, "other"))
    if change == "data":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE instructions SET instruction='Nova instrução sobre o calendário'")
    with pytest.raises(maintenance.MaintenanceError) as error:
        maintenance.execute(tmp_path, "memory_migrate", plan["revision"], lambda stage: None)
    assert "private-data" not in str(error.value)
    if change in ("start", "no_restart"):
        assert version(path) == 1 and actions == ["stop", "start"]
        assert "Retomada" in str(error.value)
    else:
        assert version(path) == 0
        assert actions == ([] if change in ("daemon", "data") else ["stop"])


def test_preview_refuses_malformed_data_before_considering_a_stop(tmp_path, monkeypatch):
    path = old_database(tmp_path, bad=True)
    monkeypatch.setattr(maintenance, "inspect_daemon", lambda root: pytest.fail("Supervisor consultado sem necessidade"))
    with pytest.raises(maintenance.MaintenanceError, match="formato"):
        maintenance.preview(tmp_path)
    assert version(path) == 0 and not list(path.parent.glob("*before*"))


def test_preview_of_old_layout_uses_wal_without_creating_files_in_configs(tmp_path):
    path = old_database(tmp_path, old_folder=True)
    assert schema.inspect_memory(tmp_path).total == 1
    assert list(path.parent.iterdir()) == [path]
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("""INSERT INTO instructions VALUES ('second','Outra condição','Instrução do WAL','[]','outra')""")
        db.commit()
        before = {file.name: file.read_bytes() for file in path.parent.iterdir()}
        assert schema.inspect_memory(tmp_path).total == 2
        assert {file.name: file.read_bytes() for file in path.parent.iterdir()} == before
    assert not list((tmp_path / "tmp").glob("memory-preview-*"))


def test_layout_only_rechecks_rule_state_and_preserves_history(tmp_path, monkeypatch):
    original = MemoryStore(tmp_path / "source", project=None)
    created = original.learn("Ao conferir a agenda", "Confira também o calendário", ["agenda", "calendário", "data"])
    identifier = created["instruction"]["id"]
    legacy = tmp_path / "configs/mcp/memory/instructions.sqlite3"
    legacy.parent.mkdir(parents=True)
    shutil.copyfile(original.path, legacy)
    monkeypatch.setattr(maintenance, "inspect_daemon", lambda root: maintenance.Daemon("stopped"))
    plan = maintenance.preview(tmp_path)[0]
    assert plan["relocate"] and plan["schema"] == "current" and plan["total"] == 1
    original.revoke(identifier, expected_revision=created["revision"])
    shutil.copyfile(original.path, legacy)
    with pytest.raises(maintenance.MaintenanceError, match="prévia"):
        maintenance.execute(tmp_path, "memory_migrate", plan["revision"], lambda stage: None)
    assert legacy.exists() and not (tmp_path / "state/mcp/memory").exists()
    phases = []
    updated = maintenance.preview(tmp_path)[0]
    maintenance.execute(tmp_path, "memory_migrate", updated["revision"], phases.append)
    store = MemoryStore(tmp_path, project=None)
    assert phases == ["move"] and not legacy.parent.exists()
    assert store.inspect(identifier) == original.inspect(identifier)
    assert store.history(identifier) == original.history(identifier)
    assert not list(store.path.parent.glob("*before*"))


def test_collision_unknown_version_and_no_implicit_creation(tmp_path):
    assert maintenance.preview(tmp_path)[0]["schema"] == "empty"
    assert not (tmp_path / "state").exists()
    path = old_database(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version=888")
    with pytest.raises(maintenance.MaintenanceError, match="formato"):
        maintenance.preview(tmp_path)
    other = old_database(tmp_path, old_folder=True)
    with pytest.raises(maintenance.MaintenanceError, match="duas pastas"):
        maintenance.preview(tmp_path)
    assert version(path) == 888 and version(other) == 0


def test_activation_preserves_mcp_settings_and_validates_revision(tmp_path, monkeypatch):
    config = McpConfiguration(tmp_path)
    config.save_memory({"enabled": False, "max_results": 8, "schema_version": 1, "learning_epoch": "e" * 32})
    store = MemoryStore(tmp_path, project=None)
    store.learn("Ao conferir a agenda", "Confira também o calendário", ["agenda", "calendário", "data"])
    bundle = []
    monkeypatch.setattr(vector_runtime, "installed", lambda root: bundle[0] if bundle else None)
    monkeypatch.setattr(maintenance.vectors, "installed", vector_runtime.installed)
    monkeypatch.setattr(vector_runtime, "install", lambda root, announce: bundle.append(root / "bundle"))
    monkeypatch.setattr(vector_runtime, "encoder", lambda root: type("Encoder", (), {
        "encode": lambda self, text: bytes(vector_runtime.DIMENSIONS * 4)})())
    before = config.memory()
    first = maintenance.preview(tmp_path)[0]
    assert first["config_revision"] == memory_configuration_revision(before)
    maintenance.execute(tmp_path, "memory_prepare", first["revision"], lambda stage: None)
    assert config.memory() == {**before, "hybrid": True}
    second = maintenance.preview(tmp_path)[0]
    assert second["indexed"] == 1 and second["hybrid"]
    maintenance.execute(tmp_path, "memory_rebuild", second["revision"], lambda stage: None)
    assert len(bundle) == 1
    with pytest.raises(maintenance.MaintenanceError):
        maintenance.execute(tmp_path, "memory_prepare", first["revision"], lambda stage: None)


def test_web_migration_stops_and_resumes_real_local_supervisor(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    processes = []
    launcher = SimpleNamespace(**vars(subprocess))

    def spawn(*args, **kwargs):
        process = subprocess.Popen(*args, **kwargs)
        processes.append(process)
        return process

    launcher.Popen = spawn
    monkeypatch.setattr(management, "subprocess", launcher)
    monkeypatch.setattr(management, "ensure_runtime", lambda *_args, **_kwargs: (True, "Runtime do teste"))
    monkeypatch.setattr(management, "daemon_python", lambda _root: sys.executable)
    assert management.prepare_instance(tmp_path)[0]
    try:
        assert management.daemon_action(tmp_path, "start")[0]
        before = management._confirmed_daemon(tmp_path)
        path = old_database(tmp_path)
        preview = maintenance.preview(tmp_path)[0]
        assert preview["pending"] and preview["daemon"] == "running"
        phases = []
        maintenance.execute(tmp_path, "memory_migrate", preview["revision"], phases.append)
        assert phases == ["stop", "backup", "convert", "verify", "start"]
        assert version(path) == 1 and processes[0].wait(timeout=5) == 0
        after = management._confirmed_daemon(tmp_path)
        assert after and after["instance"] != before["instance"] and after["pid"] != before["pid"]
        assert management.daemon_action(tmp_path, "stop")[0]
        assert processes[1].wait(timeout=5) == 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


@pytest.mark.skipif(os.environ.get("ONMYOJI_TEST_VECTORS") != "1", reason="Requer download explícito do modelo local")
def test_authenticated_vector_preparation_and_rebuild(tmp_path, monkeypatch):
    with memory_panel(tmp_path, monkeypatch) as (base, server, memory):
        memory.invoke("learn_instruction", {
            "applies_when": "Quando revisar a agenda de amanhã.",
            "instruction": "Apresente os horários em ordem crescente.",
            "keywords": ["calendário", "agenda", "horário"], "confirm": True})
        browser, _ = new_browser()
        csrf = csrf_from(sign_in(browser, base, server=server))

        def post(action, **params):
            return request(browser, base, MEMORY_API, {"csrf": csrf, "action": action, **params})

        plan = post("maintenance")[1]["data"]
        assert not plan["installed"] and not plan["hybrid"] and plan["active"] == 1
        for action in ("prepare", "rebuild"):
            status, reply = post(action, confirm=True, revision=plan["revision"])
            assert status == 202, reply
            plan = wait_job(post, timeout=2800, interval=1)
            assert plan["job"]["status"] == "success", plan
            assert plan["installed"] and plan["hybrid"] and plan["indexed"] == 1
            assert post("status")[1]["data"]["enabled"] is False


def test_memory_job_excludes_daemon_updates_and_pending_recovery(tmp_path, monkeypatch):
    path = old_database(tmp_path)
    with memory_panel(tmp_path, monkeypatch) as (base, server, _):
        browser, _ = new_browser()
        csrf = csrf_from(sign_in(browser, base, server=server))

        def post(action, **params):
            return request(browser, base, MEMORY_API, {"csrf": csrf, "action": action, **params})

        plan = post("maintenance")[1]["data"]
        accepted = {"confirm": True, "revision": plan["revision"]}
        folder = tmp_path / "tmp/web-ui/update"
        update = folder / "job.json"
        data = {"id": "b" * 32, "status": "running", "created": int(time.time()), "message": "Atualizando"}
        update.write_text(json.dumps(data))
        assert post("migrate", **accepted)[0] == 409
        update.unlink()
        recovery = tmp_path / "state/web-ui/local-preservation.json"
        recovery.parent.mkdir(exist_ok=True, parents=True)
        recovery.write_text("{}")
        assert post("maintenance")[1]["data"]["recovery"]
        assert post("migrate", **accepted)[0] == 409
        recovery.unlink()
        # Uma indexação longa excede o prazo curto do controle start/stop.
        job = folder / "daemon-job.json"
        job.write_text(json.dumps({**data, "created": int(time.time()) - 300, "action": "memory_prepare",
                                   "revision": plan["revision"]}))
        assert post("maintenance")[1]["data"] == {"job": {
            "action": "memory_prepare", "status": "running", "message": "Atualizando"}}
        assert post("migrate", **accepted)[0] == 409
        status, reply = request(browser, base, "/?section=daemon&api=daemon",
                                {"action": "start", "confirm": True}, csrf=csrf)
        assert status == 409 and "em andamento" in reply["message"]
        assert version(path) == 0 and not list(path.parent.glob("*before*"))


def test_legacy_status_command_does_not_confirm_migration(tmp_path, monkeypatch, capsys):
    import setupOnmyoji as console

    path = old_database(tmp_path)
    system = console.system_path(tmp_path)
    system.parent.mkdir(parents=True, exist_ok=True)
    system.write_text('[shikigami]\nidentity="Example"\ninstalled=true\n[python]\nmode="global"\n', encoding="utf-8")
    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["setupOnmyoji.py", "--action", "status", "--json"])
    assert console.main() == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    assert version(path) == 0 and not list(path.parent.glob("*before*"))


@pytest.mark.parametrize("host", ["nt", "posix"])
@pytest.mark.parametrize("change", ["none", "switch", "denied"])
def test_assisted_migration_uses_registered_manager_and_rechecks_owner(tmp_path, monkeypatch, host, change):
    from onmyoji_daemon import windows_update_service as windows
    from webui import linux_update

    path = old_database(tmp_path)
    registration = management.service_path(tmp_path)
    registration.parent.mkdir(parents=True, exist_ok=True)
    registration.write_text('{"name": "original"}', encoding="utf-8")
    monkeypatch.setattr(maintenance, "os", SimpleNamespace(name=host, path=os.path))
    events = []
    state = {"active": True}

    def identity(_root):
        if state["active"]:
            return {"pid": 123 + len(events), "instance": "new" if events else "old"}
        return None

    def inspect(_root):
        return "running" if state["active"] else "stopped"

    def can_control(_root):
        if change == "denied":
            raise PermissionError("private account")
        return inspect(_root)

    def control(_root, action):
        events.append(action)
        state["active"] = action == "start"
        if change == "switch":
            registration.write_text('{"name":"other"}', encoding="utf-8")

    class Systemd:
        def __init__(self, root, _management):
            assert host == "posix"
            self.root = root

        def inspect(self):
            return SimpleNamespace(status=can_control(self.root), unit="fixture.service")

        def control(self, action):
            control(self.root, action)

    monkeypatch.setattr(linux_update, "LinuxLifecycle", Systemd)
    monkeypatch.setattr(windows, "inspect_service", inspect)
    monkeypatch.setattr(windows, "check_service_control", can_control)
    monkeypatch.setattr(windows, "control_service", control)
    monkeypatch.setattr(management, "_confirmed_daemon", identity)
    monkeypatch.setattr(management, "daemon_action", lambda *_: pytest.fail("Não troque o serviço por processo local."))
    if change == "denied":
        with pytest.raises(maintenance.MaintenanceError) as error:
            maintenance.preview(tmp_path)
        assert "private account" not in str(error.value)
        assert not events and version(path) == 0
        return
    plan = maintenance.preview(tmp_path)[0]
    assert plan["daemon"] == "running" and "original" not in json.dumps(plan)
    if change == "switch":
        with pytest.raises(maintenance.MaintenanceError):
            maintenance.execute(tmp_path, "memory_migrate", plan["revision"], lambda phase: None)
        assert events == ["stop"] and version(path) == 0
        return
    maintenance.execute(tmp_path, "memory_migrate", plan["revision"], lambda phase: None)
    assert events == ["stop", "start"] and version(path) == 1
