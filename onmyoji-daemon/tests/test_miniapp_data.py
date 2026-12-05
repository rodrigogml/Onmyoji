from contextlib import closing
import os
from pathlib import Path
import sqlite3

import pytest

from onmyoji_daemon.miniapp_catalog.data import AppDataTransfer, DataTransferError


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "shikigami"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    app_path = root / "shikigami-miniapps" / "relatorio"
    data = app_path / "data"
    data.mkdir(parents=True)
    (app_path / "app").mkdir()
    (app_path / "app" / "index.html").write_text("Código atual", encoding="utf-8")
    (app_path / "tmp").mkdir()
    (app_path / "tmp" / "cache").write_text("Temporário", encoding="utf-8")
    (app_path / "miniapp.toml").write_text('slug = "relatorio"\n', encoding="utf-8")
    (data / "uploads").mkdir()
    (data / "uploads" / "manual.txt").write_text("Original", encoding="utf-8")
    with closing(sqlite3.connect(data / "app.sqlite3")) as database, database:
        database.execute("CREATE TABLE relatorio (nome)")
        database.execute("INSERT INTO relatorio VALUES ('publicado')")
    return root, workspace, data, AppDataTransfer(root, lambda: workspace)


def _sqlite_records(path: Path) -> list[tuple]:
    with closing(sqlite3.connect(path)) as database:
        return database.execute("SELECT nome FROM relatorio").fetchall()


def test_copy_includes_sqlite_and_only_app_data(app):
    _root, workspace, data, transfer = app
    target = workspace / "dados-de-teste"
    copied = transfer.copy("relatorio", data, str(target))

    assert copied["data_path"] == str(target)
    assert len(copied["data_revision"]) == 64
    assert _sqlite_records(target / "app.sqlite3") == [("publicado",)]
    assert (target / "uploads" / "manual.txt").read_text(encoding="utf-8") == "Original"
    assert sorted(child.name for child in target.iterdir()) == ["app.sqlite3", "uploads"]
    another = transfer.copy("relatorio", data, str(workspace / "outra"))
    assert another["data_revision"] == copied["data_revision"]
    with pytest.raises(DataTransferError) as occupied:
        transfer.copy("relatorio", data, str(target))
    assert occupied.value.code == "data_target_exists"


def test_copy_preserves_sqlite_writes_present_in_wal(app):
    _root, workspace, data, transfer = app
    target = workspace / "dados-de-teste"
    with closing(sqlite3.connect(data / "app.sqlite3")) as database:
        assert database.execute("PRAGMA journal_mode=wal").fetchone() == ("wal",)
        database.execute("PRAGMA wal_autocheckpoint=0")
        with database:
            database.execute("INSERT INTO relatorio VALUES ('no wal')")
        assert (data / "app.sqlite3-wal").stat().st_size > 0
        transfer.copy("relatorio", data, str(target))

    assert _sqlite_records(target / "app.sqlite3") == [("publicado",), ("no wal",)]


def test_restore_keeps_app_manifest_and_previous_data_in_backup(app):
    root, workspace, data, transfer = app
    target = workspace / "copia"
    base = transfer.copy("relatorio", data, str(target))
    with closing(sqlite3.connect(target / "app.sqlite3")) as database, database:
        database.execute("INSERT INTO relatorio VALUES ('corrigido')")
    (target / "uploads" / "manual.txt").unlink()
    (target / "metadados.json").write_text("{}", encoding="utf-8")

    applied = transfer.restore("relatorio", data, str(target), base["data_revision"])

    assert applied["data_revision"] != base["data_revision"]
    backup = root / "state/daemon/services/mini-apps/data-backups/relatorio" / applied["backup_id"] / "data"
    assert _sqlite_records(data / "app.sqlite3") == [("publicado",), ("corrigido",)]
    assert _sqlite_records(backup / "app.sqlite3") == [("publicado",)]
    assert not (data / "uploads" / "manual.txt").exists()
    assert (backup / "uploads" / "manual.txt").read_text(encoding="utf-8") == "Original"
    assert (data.parent / "app" / "index.html").read_text(encoding="utf-8") == "Código atual"
    assert (data.parent / "miniapp.toml").read_text(encoding="utf-8") == 'slug = "relatorio"\n'
    assert (data.parent / "tmp" / "cache").read_text(encoding="utf-8") == "Temporário"
    assert not transfer.needs_recovery("relatorio")


def test_restore_rejects_live_changes_even_with_same_file_size_and_timestamp(app):
    root, workspace, data, transfer = app
    source = workspace / "copia"
    base = transfer.copy("relatorio", data, str(source))
    live = data / "uploads" / "manual.txt"
    before = live.stat()
    live.write_text("Outro!!!", encoding="utf-8")
    os.utime(live, ns=(before.st_atime_ns, before.st_mtime_ns))
    (source / "uploads" / "manual.txt").write_text("Mudança proposta", encoding="utf-8")

    with pytest.raises(DataTransferError) as conflict:
        transfer.restore("relatorio", data, str(source), base["data_revision"])

    assert conflict.value.code == "data_changed"
    assert live.read_text(encoding="utf-8") == "Outro!!!"
    assert not (root / "state/daemon/services/mini-apps/data-backups").exists()


def test_transfer_rejects_data_from_outside_workspace_and_hard_links(app):
    root, workspace, data, transfer = app
    source = workspace / "copia"
    base = transfer.copy("relatorio", data, str(source))
    with pytest.raises(DataTransferError) as untrusted_source:
        transfer.restore("relatorio", data, str(root), base["data_revision"])
    assert untrusted_source.value.code == "invalid_data_path"

    target = workspace / "segunda"
    (root / "segredo").write_text("não deve sair", encoding="utf-8")
    os.link(root / "segredo", data / "link")
    with pytest.raises(DataTransferError) as linked_data:
        transfer.copy("relatorio", data, str(target))
    assert linked_data.value.code == "invalid_data_path"
    assert not target.exists()


def test_recovery_restores_original_when_interrupted_between_swaps(app, monkeypatch):
    root, workspace, data, transfer = app
    source = workspace / "copia"
    base = transfer.copy("relatorio", data, str(source))
    (source / "uploads" / "manual.txt").write_text("Destino", encoding="utf-8")
    rename = Path.rename

    def interrupt_install(path, target):
        if path.is_relative_to(root / "tmp") and target == data:
            raise KeyboardInterrupt
        return rename(path, target)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(Path, "rename", interrupt_install)
        with pytest.raises(KeyboardInterrupt):
            transfer.restore("relatorio", data, str(source), base["data_revision"])
    assert not data.exists()
    recovery = AppDataTransfer(root, lambda: workspace)
    assert recovery.needs_recovery("relatorio")

    assert recovery.recover("relatorio", data) is False
    assert (data / "uploads" / "manual.txt").read_text(encoding="utf-8") == "Original"
    assert not recovery.needs_recovery("relatorio")


def test_recovery_preserves_installed_data_when_interrupted_before_receipt(app, monkeypatch):
    root, workspace, data, transfer = app
    source = workspace / "copia"
    base = transfer.copy("relatorio", data, str(source))
    (source / "uploads" / "manual.txt").write_text("Destino", encoding="utf-8")
    unlink = Path.unlink

    def interrupt_receipt(path, *args, **kwargs):
        if path.name == "pending.json":
            raise KeyboardInterrupt
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(Path, "unlink", interrupt_receipt)
        with pytest.raises(KeyboardInterrupt):
            transfer.restore("relatorio", data, str(source), base["data_revision"])
    recovery = AppDataTransfer(root, lambda: workspace)

    assert recovery.recover("relatorio", data) is True
    assert (data / "uploads" / "manual.txt").read_text(encoding="utf-8") == "Destino"
    backups = list((root / "state/daemon/services/mini-apps/data-backups/relatorio").glob("*/data"))
    assert len(backups) == 1
    assert (backups[0] / "uploads" / "manual.txt").read_text(encoding="utf-8") == "Original"
    assert not recovery.needs_recovery("relatorio")
