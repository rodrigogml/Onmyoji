import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from onmyoji_daemon import state_layout
from onmyoji_daemon.cloudflare_tunnel.configuration import CloudflaredConfiguration
from onmyoji_daemon.state_layout import LAYOUT_VERSION, StateLayoutError, cloudflare_tunnel_state_path, cloudflared_bin_path, legacy_cloudflared_bin_path, migrate


def test_migrate_moves_legacy_operational_state_without_leaving_legacy_files(tmp_path: Path):
    legacy = tmp_path / "configs/daemon/services/telegram/state/gateway.sqlite3"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"sqlite")
    runtime = tmp_path / "configs/daemon/runtime/endpoint.json"
    runtime.parent.mkdir(parents=True)
    runtime.write_text("{}", encoding="utf-8")
    skills = tmp_path / "configs/shikigami/skills-runtime.json"
    skills.parent.mkdir(parents=True)
    skills.write_text("{}", encoding="utf-8")

    moved = migrate(tmp_path)

    assert str(Path("configs/daemon/services/telegram/state")) in moved
    assert not legacy.exists() and not runtime.exists() and not skills.exists()
    assert (tmp_path / "state/daemon/services/telegram/gateway.sqlite3").read_bytes() == b"sqlite"
    assert (tmp_path / "state/daemon/runtime/endpoint.json").read_text(encoding="utf-8") == "{}"
    assert json.loads((tmp_path / "state/onmyoji-state.json").read_text(encoding="utf-8"))["layout_version"] == LAYOUT_VERSION
    assert migrate(tmp_path) == []


@pytest.mark.parametrize("service", ["mini-apps", "callbacks"])
def test_migrates_existing_listener_tls_without_reissuing_material(tmp_path: Path, service: str):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 6}', encoding="utf-8")
    legacy = tmp_path / "configs" / "daemon" / "services" / service / "tls"
    legacy.mkdir(parents=True)
    names = ("ca.pem", "ca-key.pem", "gateway.pem", "gateway-key.pem")
    for name in names:
        (legacy / name).write_bytes(f"fixture {name}".encode())

    with pytest.raises(StateLayoutError, match="material TLS legado foi preservado"):
        state_layout.listener_tls_path(tmp_path, service)

    assert migrate(tmp_path) == [str(legacy.relative_to(tmp_path))]
    current = state_layout.listener_tls_path(tmp_path, service)
    expected = "shikigami-miniapps/.state/tls" if service == "mini-apps" else "state/daemon/services/callbacks/tls"
    assert current == tmp_path / expected
    assert not legacy.exists()
    assert all((current / name).read_bytes() == f"fixture {name}".encode() for name in names)
    assert migrate(tmp_path) == []


def test_v8_preserves_both_tls_directories_when_destination_exists(tmp_path: Path):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 6}', encoding="utf-8")
    relative = Path("daemon/services/mini-apps/tls/ca.pem")
    legacy = tmp_path / "configs" / relative
    current = tmp_path / "shikigami-miniapps/.state/tls/ca.pem"
    for path, content in ((legacy, b"CA original"), (current, b"outra CA")):
        path.parent.mkdir(parents=True)
        path.write_bytes(content)

    with pytest.raises(StateLayoutError, match="preservou os dois caminhos"):
        migrate(tmp_path)

    assert legacy.read_bytes() == b"CA original"
    assert current.read_bytes() == b"outra CA"
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == 6


def test_v8_moves_miniapps_state_from_existing_installation(tmp_path: Path):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 7}', encoding="utf-8")
    moves = {
        "state/daemon/services/mini-apps/tls/ca.pem": "shikigami-miniapps/.state/tls/ca.pem",
        "state/daemon/services/mini-apps/catalog.sqlite3": "shikigami-miniapps/.state/catalog.sqlite3",
        "state/daemon/services/mini-apps/catalog.sqlite3-wal": "shikigami-miniapps/.state/catalog.sqlite3-wal",
        "configs/daemon/services/mini-apps/registry.sqlite3": "shikigami-miniapps/.state/registry.sqlite3",
        "configs/daemon/services/mini-apps/catalog.sqlite3": "shikigami-miniapps/.state/legacy-catalog/catalog.sqlite3",
        "configs/daemon/services/mini-apps/backend-images.toml": "shikigami-miniapps/.state/backend-images.toml",
        "configs/daemon/services/mini-apps/file-reviews/index.json": "shikigami-miniapps/.state/file-reviews/index.json",
        "state/daemon/services/mini-apps/data-backups/painel/pending.json": "shikigami-miniapps/painel/state/backups/pending.json",
        "tmp/daemon/mini-apps/publish/a/publication.json": "shikigami-miniapps/.tmp/publish/a/publication.json",
    }
    for source in moves:
        path = tmp_path / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    data = tmp_path / "shikigami-miniapps/painel/data/dados.sqlite3"
    data.parent.mkdir(parents=True)
    data.write_bytes(b"dados ativos")

    migrate(tmp_path)

    for source, destination in moves.items():
        assert not (tmp_path / source).exists()
        assert (tmp_path / destination).read_text(encoding="utf-8") == source
    assert data.read_bytes() == b"dados ativos"
    assert migrate(tmp_path) == []


def test_migrate_refuses_active_supervisor_and_conflicting_destination(tmp_path: Path):
    lock = tmp_path / "configs/daemon/runtime/supervisor.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(json.dumps({"pid": os.getpid(), "root": str(tmp_path.resolve())}), encoding="utf-8")
    with pytest.raises(StateLayoutError, match="Pare o daemon"):
        migrate(tmp_path)

    lock.unlink()
    source = tmp_path / "configs/shikigami/skills-runtime.json"
    source.parent.mkdir(parents=True)
    source.write_text("old", encoding="utf-8")
    destination = tmp_path / "state/shikigami/skills-runtime.json"
    destination.parent.mkdir(parents=True)
    destination.write_text("new", encoding="utf-8")
    with pytest.raises(StateLayoutError, match="não pode escolher"):
        migrate(tmp_path)


def test_migrate_accepts_orphaned_lock(tmp_path: Path):
    lock = tmp_path / "configs/daemon/runtime/supervisor.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("incompleto", encoding="utf-8")

    migrate(tmp_path)

    assert (tmp_path / "state/daemon/runtime/supervisor.lock").exists()


def test_v9_moves_packages_and_service_data_and_keeps_declarative_configuration(tmp_path):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 8}', encoding="utf-8")
    moves = {
        "configs/mcp/browser-runtime/packages-example/package.py": "state/mcp/browser-runtime/packages-example/package.py",
        "configs/web-runtime/php/8.5.11-x64/php.exe": "state/web-runtime/php/8.5.11-x64/php.exe",
        "configs/mcp/memory/instructions.sqlite3": "state/mcp/memory/instructions.sqlite3",
        "configs/mcp/memory/instructions.sqlite3-wal": "state/mcp/memory/instructions.sqlite3-wal",
        "configs/mcp/data-tables/table.sqlite3": "state/mcp/data-tables/table.sqlite3",
        "configs/mcp/btg-empresas/memory/payments.sqlite3": "state/mcp/btg-empresas/memory/payments.sqlite3",
        "configs/mcp/codex-registration.json": "state/mcp/codex-registration.json",
        "configs/daemon/services/telegram/contacts.json": "state/daemon/services/telegram/contacts.json",
        "configs/daemon/services/gateway/listeners.sqlite3": "state/daemon/services/gateway/listeners.sqlite3",
        "configs/daemon/services/gateway/listeners.sqlite3-shm": "state/daemon/services/gateway/listeners.sqlite3-shm",
        "configs/daemon/services/callbacks/oauth/sessions.sqlite3": "state/daemon/services/callbacks/oauth/sessions.sqlite3",
        "configs/daemon/services/mini-apps/oauth/sessions.sqlite3": "state/daemon/services/callbacks/oauth/mini-apps-legacy.sqlite3",
    }
    for relative in moves:
        source = tmp_path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(relative.encode())
    configurations = (tmp_path / "configs/mcp/browser.json", tmp_path / "configs/mcp/memory.toml")
    for configuration in configurations:
        configuration.write_bytes(b"config declarativa")
    schedule = tmp_path / "configs/daemon/services/task-scheduler/schedules/onmyoji-email-conta.toml"
    schedule.parent.mkdir(parents=True)
    content = b'managed_by = "onmyoji.email-monitor"\n[action]\ntype = "email_check"\naccount = "conta"\n'
    schedule.write_bytes(content)
    manual = schedule.with_name("manual.toml")
    manual.write_bytes(b"manual")

    migrate(tmp_path)

    for source, destination in moves.items():
        assert not (tmp_path / source).exists()
        assert (tmp_path / destination).read_bytes() == source.encode()
    assert not schedule.exists()
    assert (tmp_path / "state/daemon/services/tasks/schedules" / schedule.name).read_bytes() == content
    assert manual.read_bytes() == b"manual"
    assert all(configuration.read_bytes() == b"config declarativa" for configuration in configurations)
    assert migrate(tmp_path) == []


def test_current_layout_detects_returned_legacy_data_and_preflights_all_collisions(tmp_path):
    migrate(tmp_path)
    first = tmp_path / "configs/mcp/browser-runtime/installed.json"
    first.parent.mkdir(parents=True)
    first.write_text("browser", encoding="utf-8")
    legacy = tmp_path / "configs/mcp/memory/instructions.sqlite3"
    current = tmp_path / "state/mcp/memory/instructions.sqlite3"
    for path, content in ((legacy, b"legacy"), (current, b"current")):
        path.parent.mkdir(parents=True)
        path.write_bytes(content)

    with pytest.raises(StateLayoutError, match="preservou os dois caminhos"):
        migrate(tmp_path)

    assert first.read_bytes() == b"browser"
    assert legacy.read_bytes() == b"legacy"
    assert current.read_bytes() == b"current"


def test_current_layout_repairs_reintroduced_browser_packages(tmp_path):
    from onmyoji_daemon.mcp.browser.dependencies import BrowserDependencies

    migrate(tmp_path)
    legacy = tmp_path / "configs/mcp/browser-runtime/installed.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"{}")
    with pytest.raises(StateLayoutError, match="Conclua a migração"):
        BrowserDependencies(tmp_path)

    assert migrate(tmp_path) == [str(legacy.parent.relative_to(tmp_path))]
    dependencies = BrowserDependencies(tmp_path)
    assert dependencies.record == tmp_path / "state/mcp/browser-runtime/installed.json"
    assert dependencies.record.read_bytes() == b"{}"
    assert not legacy.exists()


@pytest.mark.parametrize("previous_version", [0, 1])
def test_migrate_preserves_tunnel_operations_and_configuration(tmp_path: Path, previous_version: int):
    source = tmp_path / "configs/daemon/services/cloudflare-tunnel/operations.json"
    source.parent.mkdir(parents=True)
    history = b'{"schema_version":1,"operations":{"old":{"state":"running"}}}\r\n'
    source.write_bytes(history)
    configuration = source.with_name("tunnel.toml")
    settings = b'schema_version = 1\r\nhostname = "apps.example.com"\r\n'
    configuration.write_bytes(settings)
    marker = tmp_path / "state/onmyoji-state.json"
    if previous_version:
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({"layout_version": previous_version}), encoding="utf-8")

    moved = migrate(tmp_path)

    destination = cloudflare_tunnel_state_path(tmp_path) / "operations.json"
    assert moved == [str(source.relative_to(tmp_path))]
    assert destination == tmp_path / "state/daemon/services/cloudflare-tunnel/operations.json"
    assert destination.read_bytes() == history
    assert not source.exists()
    assert configuration.read_bytes() == settings
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == LAYOUT_VERSION
    assert migrate(tmp_path) == []
    assert destination.read_bytes() == history


def test_migrate_version_one_does_not_repeat_legacy_moves(tmp_path: Path):
    marker = tmp_path / "state/onmyoji-state.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"layout_version": 1}', encoding="utf-8")
    legacy = tmp_path / "configs/shikigami/skills-runtime.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy")
    current = tmp_path / "state/shikigami/skills-runtime.json"
    current.parent.mkdir(parents=True)
    current.write_bytes(b"current")

    assert migrate(tmp_path) == []

    assert legacy.read_bytes() == b"legacy"
    assert current.read_bytes() == b"current"
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == LAYOUT_VERSION


def test_migrate_version_five_moves_skill_review_indexes_together(tmp_path: Path):
    root = tmp_path / "instance"
    marker = state_layout.version_path(root)
    marker.parent.mkdir(parents=True)
    marker.write_text('{"layout_version": 5}', encoding="utf-8")
    legacy = root / "configs/shikigami/skill-editor-reviews"
    legacy.mkdir(parents=True)
    legacy_indexes = {"pair-example.json": b'{"review_id":"example"}', "example.json": b'{"directory":"workspace"}'}
    for name, content in legacy_indexes.items():
        (legacy / name).write_bytes(content)
    settings = legacy.parent / "skills.toml"
    settings.write_text("schema_version = 1\n", encoding="utf-8")

    assert migrate(root) == [str(legacy.relative_to(root))]

    target = root / "state/shikigami/skill-editor-reviews"
    assert {file.name: file.read_bytes() for file in target.iterdir()} == legacy_indexes
    assert not legacy.exists()
    assert settings.read_text(encoding="utf-8") == "schema_version = 1\n"
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == LAYOUT_VERSION
    assert migrate(root) == []


def test_migrate_skill_review_indexes_preserves_both_directories_on_collision(tmp_path: Path):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 5}', encoding="utf-8")
    legacy = tmp_path / "configs/shikigami/skill-editor-reviews"
    target = tmp_path / "state/shikigami/skill-editor-reviews"
    for directory, content in ((legacy, b"legacy"), (target, b"current")):
        directory.mkdir(parents=True)
        (directory / "pair-example.json").write_bytes(content)

    with pytest.raises(StateLayoutError, match="preservou os dois caminhos"):
        migrate(tmp_path)

    assert (legacy / "pair-example.json").read_bytes() == b"legacy"
    assert (target / "pair-example.json").read_bytes() == b"current"
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == 5


@pytest.mark.parametrize("config_stashed", [False, True])
def test_migrate_cloudflared_versions_and_restore_legacy_references(tmp_path, config_stashed):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 2}', encoding="utf-8")
    legacy = legacy_cloudflared_bin_path(tmp_path)
    active = legacy / "versions/2026.11.2/cloudflared.exe"
    previous = legacy / "versions/2026.11.1/cloudflared.exe"
    for path in (active, previous):
        path.parent.mkdir(parents=True)
        path.write_bytes(path.parent.name.encode())
    old_operations = legacy.parent / "operations.json"
    old_operations.write_bytes(b"legacy operations")
    current_operations = cloudflare_tunnel_state_path(tmp_path) / "operations.json"
    current_operations.parent.mkdir(parents=True)
    current_operations.write_bytes(b"current operations")
    config = CloudflaredConfiguration(tmp_path)
    old_config = tmp_path / "configs/daemon/services/cloudflare-tunnel/tunnel.toml"
    content = {
        "schema_version": 1, "cloudflared_executable": str(active), "previous_executable": str(previous),
        "install_directory": str(legacy), "managed_version": "2026.11.2", "previous_version": "2026.11.1",
    }
    original = "\r\n".join(f"{key} = {json.dumps(value)}" for key, value in content.items()).encode()
    if not config_stashed:
        old_config.write_bytes(original)
        assert config.settings()["cloudflared_executable"] == str(active)

    assert migrate(tmp_path) == [str(legacy.relative_to(tmp_path))]
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == LAYOUT_VERSION
    assert not legacy.exists()
    assert old_operations.read_bytes() == b"legacy operations"
    assert current_operations.read_bytes() == b"current operations"
    if config_stashed:
        assert not config.path.exists()
        old_config.write_bytes(original)

    destination = cloudflared_bin_path(tmp_path)
    settings = config.settings()
    for key, path in (("cloudflared_executable", active), ("previous_executable", previous)):
        moved = destination / path.relative_to(legacy)
        assert settings[key] == str(moved)
        assert moved.read_bytes() == path.parent.name.encode()
    assert settings["install_directory"] == str(destination)
    assert settings["managed_version"] == "2026.11.2" and settings["previous_version"] == "2026.11.1"
    assert old_config.read_bytes() == original
    assert migrate(tmp_path) == []


def test_migrate_preserves_cloudflared_directories_on_collision(tmp_path):
    legacy, destination = legacy_cloudflared_bin_path(tmp_path), cloudflared_bin_path(tmp_path)
    for directory, content in ((legacy, b"legacy"), (destination, b"current")):
        directory.mkdir(parents=True)
        (directory / "cloudflared.exe").write_bytes(content)

    with pytest.raises(StateLayoutError, match="preservou os dois caminhos"):
        migrate(tmp_path)

    assert (legacy / "cloudflared.exe").read_bytes() == b"legacy"
    assert (destination / "cloudflared.exe").read_bytes() == b"current"
    assert not state_layout.version_path(tmp_path).exists()


def test_migrate_tunnel_operations_refuses_conflicting_destination(tmp_path: Path):
    marker = tmp_path / "state/onmyoji-state.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"layout_version": 1}', encoding="utf-8")
    source = tmp_path / "configs/daemon/services/cloudflare-tunnel/operations.json"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"old history")
    destination = cloudflare_tunnel_state_path(tmp_path) / "operations.json"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"current history")

    with pytest.raises(StateLayoutError, match="não pode escolher"):
        migrate(tmp_path)

    assert source.read_bytes() == b"old history"
    assert destination.read_bytes() == b"current history"
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == 1


def test_migrate_tunnel_operations_refuses_active_version_one_supervisor(tmp_path: Path):
    marker = tmp_path / "state/onmyoji-state.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"layout_version": 1}', encoding="utf-8")
    source = tmp_path / "configs/daemon/services/cloudflare-tunnel/operations.json"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"history")
    lock = tmp_path / "state/daemon/runtime/supervisor.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(json.dumps({"pid": os.getpid(), "root": str(tmp_path.resolve())}), encoding="utf-8")

    with pytest.raises(StateLayoutError, match="Pare o daemon"):
        migrate(tmp_path)

    assert source.read_bytes() == b"history"
    assert not (cloudflare_tunnel_state_path(tmp_path) / "operations.json").exists()
    assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == 1


def test_migrate_codex_and_tls_from_version_three(tmp_path: Path):
    marker = state_layout.version_path(tmp_path)
    marker.parent.mkdir()
    marker.write_text('{"layout_version": 3}', encoding="utf-8")
    active = tmp_path / "sessions/2026/12/03/rollout-a.jsonl"
    archived = tmp_path / "archived_sessions/rollout-b.jsonl"
    authority = tmp_path / "configs/daemon/services/gateway/tls/ca.pem"
    declarative = tmp_path / "configs/onmyoji-system.toml"
    for file in (active, archived, authority, declarative, tmp_path / "auth.json", tmp_path / "config.toml"):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(file.name, encoding="utf-8")

    unrelated = str(tmp_path / "work/rollout-unrelated.jsonl")
    indexed_active = str(active)
    if os.name == "nt":
        indexed_active = "\\\\?\\" + indexed_active
    database = tmp_path / "state_5.sqlite"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE threads(rollout_path TEXT)")
        db.execute("CREATE TABLE rollout_migration_skipped_rollouts(rollout_path TEXT PRIMARY KEY)")
        db.executemany("INSERT INTO threads VALUES (?)", [(indexed_active,), (str(archived),), (unrelated,)])
        db.execute("INSERT INTO rollout_migration_skipped_rollouts VALUES (?)", (str(archived),))

    moved = migrate(tmp_path)

    home = state_layout.codex_home(tmp_path)
    assert home == tmp_path / "state/sessions/codex"
    assert {"sessions", "archived_sessions", "config.toml", "auth.json", "state_5.sqlite"}.issubset(moved)
    for original in (active, archived, tmp_path / "auth.json", tmp_path / "config.toml"):
        assert not original.exists()
        assert (home / original.relative_to(tmp_path)).read_text(encoding="utf-8") == original.name
    assert not database.exists()
    current_active = str(home / active.relative_to(tmp_path))
    if os.name == "nt":
        current_active = "\\\\?\\" + current_active
    current_archived = str(home / archived.relative_to(tmp_path))
    with closing(sqlite3.connect(home / database.name)) as db:
        assert db.execute("SELECT rollout_path FROM threads ORDER BY rowid").fetchall() == [
            (current_active,), (current_archived,), (unrelated,),
        ]
        assert db.execute("SELECT rollout_path FROM rollout_migration_skipped_rollouts").fetchall() == [(current_archived,)]
    assert not authority.exists()
    assert (state_layout.gateway_tls_path(tmp_path) / authority.name).read_text(encoding="utf-8") == authority.name
    assert declarative.read_text(encoding="utf-8") == declarative.name
    assert migrate(tmp_path) == []


def test_migrate_refuses_codex_layout_collision_without_moving_other_sessions(tmp_path: Path):
    source = tmp_path / "archived_sessions"
    source.mkdir()
    active = tmp_path / "sessions"
    active.mkdir()
    destination = state_layout.codex_home(tmp_path) / "archived_sessions"
    destination.mkdir(parents=True)

    with pytest.raises(StateLayoutError, match="preservou os dois caminhos"):
        migrate(tmp_path)

    assert source.is_dir() and active.is_dir() and destination.is_dir()
    assert not (destination.parent / "sessions").exists()
    assert not state_layout.version_path(tmp_path).exists()


@pytest.mark.parametrize("previous_version, lock_directory", [
    (0, "configs/daemon/runtime"),
    (1, "state/daemon/runtime"),
])
def test_migrate_preserves_state_when_another_accounts_supervisor_cannot_be_signalled(tmp_path, monkeypatch, previous_version, lock_directory):
    marker = tmp_path / "state/onmyoji-state.json"
    if previous_version:
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({"layout_version": previous_version}), encoding="utf-8")
    source = tmp_path / "configs/daemon/services/cloudflare-tunnel/operations.json"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"history")
    lock = tmp_path / lock_directory / "supervisor.lock"
    lock.parent.mkdir(parents=True)
    previous = json.dumps({"pid": 42, "root": str(tmp_path.resolve())}).encode("utf-8")
    lock.write_bytes(previous)
    platform = SimpleNamespace(**vars(state_layout.os))
    platform.name = "posix"

    def denied(pid, signal):
        assert (pid, signal) == (42, 0)
        raise PermissionError("Supervisor belongs to another account")

    platform.kill = denied
    monkeypatch.setattr(state_layout, "os", platform)

    with pytest.raises(StateLayoutError, match="Pare o daemon"):
        migrate(tmp_path)

    assert source.read_bytes() == b"history"
    assert lock.read_bytes() == previous
    assert not (cloudflare_tunnel_state_path(tmp_path) / "operations.json").exists()
    if previous_version:
        assert json.loads(marker.read_text(encoding="utf-8"))["layout_version"] == previous_version
    else:
        assert not marker.exists()
