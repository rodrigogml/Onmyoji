import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from onmyoji_daemon.miniapp_catalog.store import CatalogError, CatalogStore, static_file


@pytest.fixture
def instance(tmp_path):
    root = tmp_path / "shikigami"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = workspace / "dashboard"
    (source / "public").mkdir(parents=True)
    (source / "public" / "index.html").write_text("versão 1", encoding="utf-8")
    data_dir = root / "configs" / "daemon" / "services" / "mini-apps"
    return root, data_dir, workspace, source


def test_private_catalog_publishes_to_one_active_directory(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)

    record = store.rpc("create", {
        "slug": "dashboard", "title": "Dashboard", "root_path": str(source), "confirm": True,
    })
    assert record["state"] == "draft"
    assert record["external_enabled"] is False
    assert "root_path" not in record
    assert store.rpc("list", {}) == [record]
    assert store.release("dashboard") is None

    params = {"slug": "dashboard", "confirm": True}
    store.rpc("publish", params)
    first = store.release("dashboard")
    assert first is not None
    canonical = root / "shikigami-miniapps" / "dashboard"
    assert first.path == canonical / "app" / "public"
    assert first.data_path == canonical / "data"
    assert first.tmp_path == canonical / "tmp"
    assert store.release("dashboard", external=True) is None

    (source / "public" / "index.html").write_text("versão 2", encoding="utf-8")
    assert (first.path / "index.html").read_text(encoding="utf-8") == "versão 1"
    store.rpc("update", {**params, "values": {"title": "Novo título"}})
    assert store.release("dashboard").revision == first.revision
    store.rpc("publish", {**params, "root_path": str(source), "expected_revision": first.revision})
    second = store.release("dashboard")
    assert second is not None and second.id != first.id
    assert second.path == first.path
    assert (second.path / "index.html").read_text(encoding="utf-8") == "versão 2"

    reopened = CatalogStore(root, data_dir, lambda: workspace)
    assert reopened.rpc("inspect", {"slug": "dashboard"})["title"] == "Novo título"
    assert reopened.rpc("inspect", {"slug": "dashboard"})["previous_release"] is None
    with pytest.raises(CatalogError) as rollback:
        reopened.rpc("rollback", params)
    assert rollback.value.code == "git_required"
    assert reopened.release("dashboard") == second
    assert {path.name for path in canonical.iterdir()} == {"app", "data", "tmp", "miniapp.toml"}


def test_external_is_explicit_and_unpublishing_revokes_it(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})

    with pytest.raises(CatalogError, match="Publique a Mini App"):
        store.rpc("set-external", {**params, "enabled": True})
    store.rpc("publish", params)
    with pytest.raises(CatalogError) as confirmation:
        store.rpc("set-external", {"slug": "dashboard", "enabled": True})
    assert confirmation.value.code == "confirmation_required"
    with pytest.raises(CatalogError, match="booleano"):
        store.rpc("set-external", {**params, "enabled": 1})

    assert store.rpc("set-external", {**params, "enabled": True})["external_enabled"] is True
    externally_visible = store.release("dashboard", external=True)
    assert externally_visible == store.release("dashboard")
    assert store.rpc("set-external", {**params, "enabled": False})["external_enabled"] is False
    assert store.release("dashboard", external=True) is None
    assert store.release("dashboard") == externally_visible

    store.rpc("set-external", {**params, "enabled": True})
    stopped = store.rpc("unpublish", params)
    assert stopped["state"] == "draft" and stopped["external_enabled"] is False
    assert store.release("dashboard") is None and store.release("dashboard", external=True) is None
    store.rpc("publish", {**params, "root_path": str(source), "expected_revision": stopped["revision"]})
    assert store.release("dashboard").id != externally_visible.id
    assert store.release("dashboard").revision > externally_visible.revision
    assert store.release("dashboard", external=True) is None


def test_enabling_external_exposure_checks_the_reviewed_release(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    initial = store.rpc("publish", params)
    first = initial["active_release"]
    latest = store.rpc("publish", {**params, "root_path": str(source), "expected_revision": initial["revision"]})["active_release"]

    with pytest.raises(CatalogError) as stale:
        store.rpc("set-external", {**params, "enabled": True, "expected_release": first})
    assert stale.value.code == "release_changed"
    assert store.release("dashboard", external=True) is None

    store.rpc("set-external", {**params, "enabled": True, "expected_release": latest})
    assert store.release("dashboard", external=True).id == latest
    store.rpc("set-external", {**params, "enabled": False, "expected_release": first})
    assert store.release("dashboard", external=True) is None


def test_path_inputs_and_slug_conflicts_fail_before_publication(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "title": "Dashboard", "root_path": str(source), "confirm": True}
    for changes in (
        {"slug": "a/../dashboard"}, {"root_path": str(root)}, {"root_path": str(workspace)},
        {"source_path": "../dashboard"}, {"source_path": "/absolute"}, {"source_path": ".private"},
    ):
        with pytest.raises(CatalogError):
            store.rpc("create", {**params, **changes})
    store.rpc("create", params)
    with pytest.raises(CatalogError) as duplicate:
        store.rpc("create", params)
    assert duplicate.value.code == "slug_in_use"


def test_a_failed_snapshot_keeps_the_current_version(instance, monkeypatch):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    store.rpc("publish", params)
    active = store.release("dashboard")
    assert active is not None
    params.update(root_path=str(source), expected_revision=active.revision)

    paths = [source / "public" / ".env", source / "public" / "app.py"]
    for path in paths:
        path.write_text("fora da publicação", encoding="utf-8")
        with pytest.raises(CatalogError) as error:
            store.rpc("publish", params)
        assert error.value.code == "invalid_source"
        path.unlink()

    monkeypatch.setattr("onmyoji_daemon.miniapp_catalog.store.MAX_FILE_BYTES", 1)
    with pytest.raises(CatalogError) as too_large:
        store.rpc("publish", params)
    assert too_large.value.code == "release_too_large"
    assert store.release("dashboard") == active
    assert list(active.path.parent.iterdir()) == [active.path]


def test_hardlinks_do_not_expose_files_outside_the_selected_output(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    outside = workspace / "not-in-output.txt"
    outside.write_text("reservado", encoding="utf-8")
    (source / "public" / "alias.txt").hardlink_to(outside)
    with pytest.raises(CatalogError):
        store.rpc("publish", params)
    assert store.release("dashboard") is None


def test_static_serving_filters_new_files_and_precompressed_sidecars(instance):
    root, data_dir, workspace, source = instance
    assets = source / "public" / "assets"
    assets.mkdir()
    (assets / "index.html").write_text("índice", encoding="utf-8")
    (assets / "app.js").write_text("run()", encoding="utf-8")
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    store.rpc("publish", params)
    published = store.release("dashboard").path

    assert static_file(published, "") == (published / "index.html", True)
    assert static_file(published, "assets/") == (published / "assets" / "index.html", True)
    assert static_file(published, "assets/app.js") == (published / "assets" / "app.js", False)
    (published / ".env").write_text("reservado", encoding="utf-8")
    (published / "app.py").write_text("reservado", encoding="utf-8")
    (published / "linked.txt").hardlink_to(published / "app.py")
    for tail in (".env", "app.py", "../not-in-output.txt", "assets//app.js", "assets/app.js/", "linked.txt"):
        with pytest.raises(CatalogError):
            static_file(published, tail)

    (published / "assets" / "app.js.br").write_bytes(b"incompatible")
    with pytest.raises(CatalogError, match="comprimida"):
        static_file(published, "assets/app.js")


def test_workspace_changes_and_other_instances_keep_catalogs_independent(instance):
    root, data_dir, workspace, source = instance
    alternate_workspace = workspace.parent / "other-workspace"
    alternate_workspace.mkdir()
    workspace_path = Mock(return_value=workspace)
    store = CatalogStore(root, data_dir, workspace_path)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    store.rpc("publish", params)
    assert store.release("dashboard") is not None
    workspace_path.return_value = alternate_workspace
    assert store.release("dashboard").path == root / "shikigami-miniapps" / "dashboard" / "app" / "public"

    other_root = root.with_name("other-instance")
    other = CatalogStore(other_root, other_root / "configs" / "mini-apps", lambda: workspace)
    assert other.rpc("list", {}) == []
    other.rpc("create", {**params, "title": "Outro dashboard", "root_path": str(source)})
    assert other.rpc("list", {})[0]["title"] == "Outro dashboard"
    assert store.rpc("list", {})[0]["title"] == "Dashboard"


def test_backend_release_preserves_approved_runtime_metadata(instance):
    root, data_dir, workspace, source = instance
    digest = "sha256:" + "2" * 64
    authorize = Mock(return_value=digest)
    store = CatalogStore(root, data_dir, lambda: workspace, authorize_image=authorize)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {
        **params, "title": "Dashboard", "root_path": str(source),
        "kind": "backend", "image": "python", "command": ["python3", "server.py"],
    })
    (source / "server.py").write_text("serve()", encoding="utf-8")
    store.rpc("publish", params)
    release = store.release("dashboard")
    assert release is not None
    assert release.kind == "backend"
    assert release.image == "python"
    assert release.image_id == digest
    assert release.command == ("python3", "server.py")
    assert (release.path / "server.py").is_file()
    authorize.assert_called_once_with("python")

    authorize.return_value = "sha256:" + "3" * 64
    store.rpc("publish", {**params, "root_path": str(source), "expected_revision": release.revision})
    with pytest.raises(CatalogError, match="Git"):
        store.rpc("rollback", params)
    assert store.release("dashboard").image_id == authorize.return_value


def test_backend_approval_failure_keeps_the_app_private_draft(instance):
    root, data_dir, workspace, source = instance
    authorize = Mock(side_effect=ValueError("Imagem indisponível."))
    store = CatalogStore(root, data_dir, lambda: workspace, authorize_image=authorize)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {
        **params, "title": "Dashboard", "root_path": str(source),
        "kind": "backend", "image": "python", "command": ["python3", "server.py"],
    })

    with pytest.raises(CatalogError) as error:
        store.rpc("publish", params)
    assert error.value.code == "backend_unavailable"
    assert store.rpc("inspect", {"slug": "dashboard"})["state"] == "draft"
    assert store.release("dashboard", external=True) is None


def test_copy_source_and_publish_preserve_operational_directories(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "title": "Dashboard", "root_path": str(source), "confirm": True}
    store.rpc("create", params)
    workspace_data = source / "data"
    workspace_data.mkdir()
    (workspace_data / "test.sqlite3").write_bytes(b"work")
    workspace_tmp = source / "tmp"
    workspace_tmp.mkdir()
    (workspace_tmp / "preview.txt").write_text("preview", encoding="utf-8")
    workspace_state = source / "state"
    workspace_state.mkdir()
    (workspace_state / "private.txt").write_text("privado", encoding="utf-8")
    store.rpc("publish", params)
    release = store.release("dashboard")
    assert release is not None
    assert not (release.data_path.parent / "app/state").exists()
    assert list(release.data_path.iterdir()) == []
    (release.data_path / "production.sqlite3").write_bytes(b"production")
    (release.tmp_path / "active.txt").write_text("ativo", encoding="utf-8")
    active_backup = release.data_path.parent / "state/backups/pending.json"
    active_backup.parent.mkdir(parents=True)
    active_backup.write_text("backup", encoding="utf-8")

    target = workspace / "edicao"
    copy = store.rpc("copy-source", {**params, "target_path": str(target)})
    assert copy["root_path"] == str(target)
    assert {path.name for path in target.iterdir()} == {"app", "miniapp.toml"}
    (target / "app" / "public" / "index.html").write_text("edicao", encoding="utf-8")
    manifest = target / "miniapp.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"Dashboard"', '"Editado"'), encoding="utf-8")

    activated = store.rpc("publish", {**params, "root_path": str(target), "expected_revision": copy["revision"]})
    assert store.rpc("inspect", params)["title"] == "Editado"
    assert (release.path / "index.html").read_text(encoding="utf-8") == "edicao"
    assert (release.data_path / "production.sqlite3").read_bytes() == b"production"
    assert (release.tmp_path / "active.txt").read_text(encoding="utf-8") == "ativo"
    assert active_backup.read_text(encoding="utf-8") == "backup"

    with pytest.raises(CatalogError) as existing:
        store.rpc("copy-source", {**params, "target_path": str(target)})
    assert existing.value.code == "target_exists"
    manifest.write_text('title = "Outro"\nslug = "other"\n', encoding="utf-8")
    with pytest.raises(CatalogError, match="Slug e tipo"):
        store.rpc("publish", {**params, "root_path": str(target), "expected_revision": activated["revision"]})
    assert store.rpc("inspect", params)["title"] == "Editado"
    assert (release.path / "index.html").read_text(encoding="utf-8") == "edicao"


def test_republication_requires_explicit_source_and_rejects_stale_copies(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    original = store.rpc("publish", params)
    copies = []
    for name in ("edicao-a", "edicao-b"):
        path = workspace / name
        sources = store.rpc("copy-source", {**params, "target_path": str(path)})
        assert sources["revision"] == original["revision"]
        (path / "app/public/index.html").write_text(name, encoding="utf-8")
        copies.append({**params, "root_path": sources["root_path"], "expected_revision": sources["revision"]})

    failures = [
        (params, "publication_source_required"),
        ({**params, "root_path": copies[0]["root_path"]}, "publication_revision_required"),
        ({**copies[0], "expected_revision": True}, "invalid_revision"),
    ]
    for arguments, code in failures:
        with pytest.raises(CatalogError) as error:
            store.rpc("publish", arguments)
        assert error.value.code == code

    activated = store.rpc("publish", copies[0])
    assert activated["revision"] > original["revision"]
    with pytest.raises(CatalogError) as stale:
        store.rpc("publish", copies[1])
    assert stale.value.code == "release_changed"
    assert (store.release("dashboard").path / "index.html").read_text(encoding="utf-8") == "edicao-a"


@pytest.mark.parametrize("name", ["app.sqlite3", "app.db-wal", "renomeado.txt"])
def test_backend_rejects_runtime_database_in_code(instance, name):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace, authorize_image=lambda _: "sha256:" + "2" * 64)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {
        **params, "title": "Dashboard", "root_path": str(source),
        "kind": "backend", "image": "python", "command": ["python3", "server.py"],
    })
    (source / name).write_bytes(b"SQLite format 3\0test")
    with pytest.raises(CatalogError) as result:
        store.rpc("publish", params)
    assert result.value.code == "invalid_source"
    assert store.release("dashboard") is None


def test_failed_manifest_activation_restores_previous_code(instance, monkeypatch):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "title": "Dashboard", "root_path": str(source), "confirm": True}
    store.rpc("create", params)
    store.rpc("publish", params)
    release = store.release("dashboard")
    (source / "public" / "index.html").write_text("nova versão", encoding="utf-8")
    replace = Path.replace

    def fail_manifest(path, target):
        if path.name == "next-miniapp.toml":
            raise OSError("Falha simulada durante a troca.")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_manifest)
    with pytest.raises(OSError, match="Falha simulada"):
        store.rpc("publish", {**params, "expected_revision": release.revision})
    assert store.release("dashboard") == release
    assert (release.path / "index.html").read_text(encoding="utf-8") == "versão 1"


def test_legacy_catalog_keeps_ids_and_reads_active_until_republished(instance):
    root, data_dir, workspace, source = instance
    legacy_id, active_id = "a" * 32, "b" * 32
    data_dir.mkdir(parents=True)
    legacy_path = workspace / ".onmyoji" / "mini-apps" / "releases" / legacy_id / active_id
    legacy_path.mkdir(parents=True)
    (legacy_path / "index.html").write_text("legado", encoding="utf-8")
    db = sqlite3.connect(data_dir / "catalog.sqlite3")
    try:
        db.executescript("""
            CREATE TABLE catalog (
                id TEXT PRIMARY KEY, slug TEXT, title TEXT, description TEXT, kind TEXT, root_path TEXT,
                source_path TEXT, image TEXT, command TEXT, external_enabled INTEGER, active_release TEXT,
                previous_release TEXT, revision INTEGER
            );
            CREATE TABLE releases (
                id TEXT PRIMARY KEY, app_id TEXT, workspace TEXT, kind TEXT, image TEXT, image_id TEXT,
                command TEXT, published_at REAL
            );
        """)
        db.execute("INSERT INTO catalog VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            legacy_id, "dashboard", "Dashboard", "", "static", str(source), "public", None, "null",
            0, active_id, None, 1,
        ))
        db.execute("INSERT INTO releases VALUES (?,?,?,?,?,?,?,?)", (active_id, legacy_id, str(workspace), "static", None, None, "null", 1))
        db.commit()
    finally:
        db.close()
    store = CatalogStore(root, data_dir, lambda: workspace)
    assert store.db_path == root / "shikigami-miniapps/.state/catalog.sqlite3"
    assert store.release("dashboard").path == legacy_path
    assert store.release("dashboard").data_path is None
    store.rpc("publish", {"slug": "dashboard", "root_path": str(source), "expected_revision": 1, "confirm": True})
    activated = store.release("dashboard")
    assert activated.app_id == legacy_id
    assert activated.id != active_id
    assert activated.data_path == root / "shikigami-miniapps" / "dashboard" / "data"
    assert not legacy_path.exists()
