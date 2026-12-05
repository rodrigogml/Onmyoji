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


def test_private_catalog_publishes_snapshots_and_rolls_back(instance):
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
    assert first.path.is_relative_to(workspace)
    assert not first.path.is_relative_to(source)
    assert store.release("dashboard", external=True) is None

    (source / "public" / "index.html").write_text("versão 2", encoding="utf-8")
    assert (first.path / "index.html").read_text(encoding="utf-8") == "versão 1"
    store.rpc("update", {**params, "values": {"title": "Novo título"}})
    assert store.release("dashboard").revision == first.revision
    store.rpc("publish", params)
    second = store.release("dashboard")
    assert second is not None and second.id != first.id
    assert (second.path / "index.html").read_text(encoding="utf-8") == "versão 2"

    reopened = CatalogStore(root, data_dir, lambda: workspace)
    assert reopened.rpc("inspect", {"slug": "dashboard"})["title"] == "Novo título"
    assert reopened.rpc("inspect", {"slug": "dashboard"})["previous_release"] == first.id
    reopened.rpc("rollback", params)
    restored = reopened.release("dashboard")
    assert restored is not None
    assert restored.id == first.id
    assert restored.revision > second.revision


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
    store.rpc("rollback", params)
    assert store.release("dashboard").id == externally_visible.id
    assert store.release("dashboard").revision > externally_visible.revision
    assert store.release("dashboard", external=True) is None


def test_enabling_external_exposure_checks_the_reviewed_release(instance):
    root, data_dir, workspace, source = instance
    store = CatalogStore(root, data_dir, lambda: workspace)
    params = {"slug": "dashboard", "confirm": True}
    store.rpc("create", {**params, "title": "Dashboard", "root_path": str(source)})
    first = store.rpc("publish", params)["active_release"]
    latest = store.rpc("publish", params)["active_release"]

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
    assert store.release("dashboard") is None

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
    store.rpc("publish", params)
    with pytest.raises(CatalogError, match="imagem aprovada mudou"):
        store.rpc("rollback", params)
    assert store.release("dashboard").image_id == authorize.return_value

    authorize.return_value = digest
    store.rpc("rollback", params)
    assert store.release("dashboard").id == release.id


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
