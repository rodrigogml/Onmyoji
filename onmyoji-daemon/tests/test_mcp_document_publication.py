"""Coordenação de perfis PDF, OCR e Excel entre o setup e o portal."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon import runtime
from onmyoji_daemon.mcp.configuration import McpConfiguration, ProfileCatalogConflict, profile_catalog_revision
from onmyoji_daemon.mcp.document_processing import configuration as documents, setup as document_setup
from onmyoji_daemon.mcp.excel.config import configuration as excel, setup as excel_setup
from onmyoji_daemon.mcp.reconciliation import McpReconciliation


@pytest.fixture(params=["pdf", "ocr", "excel"])
def catalog(tmp_path, request):
    root, work = tmp_path / "instance", tmp_path / "work"
    (root / "configs").mkdir(parents=True)
    work.mkdir()
    (root / "configs/onmyoji-system.toml").write_text(
        f'[codex]\nproject_directory = "{work.as_posix()}"\n', encoding="utf-8",
    )
    key = request.param
    config = McpConfiguration(root)
    profile = excel.profile_defaults(root) if key == "excel" else documents.profile_defaults(root, key)
    return SimpleNamespace(config=config, work=work, key=key, profile=profile,
                           load=getattr(config, key), save=getattr(config, "save_" + key))


def test_publication_checks_the_revision_before_preparing_any_path(catalog, monkeypatch):
    original = catalog.load()
    revision = profile_catalog_revision(original)
    edited = catalog.load()
    edited["defaults"]["max_queue"] = 7
    catalog.save(edited, expected_revision=revision)
    original["profiles"]["perfil"] = catalog.profile
    with pytest.raises(ProfileCatalogConflict):
        catalog.save(original, expected_revision=revision, prepare_profile="perfil")
    assert catalog.load() == edited
    assert not (catalog.work / ".onmyoji").exists()

    prepare = documents.prepare_profile_directories
    lock = McpReconciliation(catalog.config.root).lock_path

    def prepare_under_lock(root, data, name):
        assert lock.exists()
        prepare(root, data, name)

    monkeypatch.setattr(documents, "prepare_profile_directories", prepare_under_lock)
    revision = profile_catalog_revision(edited)
    edited["profiles"]["perfil"] = catalog.profile
    catalog.save(edited, expected_revision=revision, prepare_profile="perfil")
    assert catalog.load() == edited
    assert Path(catalog.profile["work_directory"]).is_dir()
    assert not lock.exists()


def test_prepares_only_selected_profile_and_uses_normalized_paths(catalog):
    data = catalog.load()
    revision = profile_catalog_revision(data)
    data["profiles"]["outro"] = dict(catalog.profile, work_directory=str(catalog.work / "outro"))
    catalog.profile["readable_roots"] = [str(catalog.work / "ignorada" / ".." / "entrada")]
    catalog.profile["writable_roots"] = [str(catalog.work / "saída")]
    data["profiles"]["perfil"] = catalog.profile
    catalog.save(data, expected_revision=revision, prepare_profile="perfil")
    assert catalog.load() == data
    assert (catalog.work / "entrada").is_dir()
    assert (catalog.work / "saída").is_dir()
    assert not (catalog.work / "ignorada").exists()
    assert not (catalog.work / "outro").exists()


def test_setup_prepares_missing_directories_when_enabling_but_not_when_disabling(catalog):
    catalog.save({**catalog.load(), "profiles": {"perfil": catalog.profile}})
    ui = Mock()
    ui.Ui.text.return_value = ""
    ui.prompt.side_effect = ["h", "x", "h", "x"]
    for enabled in (False, True):
        if catalog.key == "excel":
            excel_setup._edit(catalog.config, ui, "perfil")
        else:
            document_setup._edit(catalog.config, ui, catalog.key, "perfil")
        assert catalog.load()["profiles"]["perfil"]["enabled"] is enabled
        assert Path(catalog.profile["work_directory"]).is_dir() is enabled


def test_missing_profile_or_directory_collision_never_publishes(catalog):
    data = catalog.load()
    revision = profile_catalog_revision(data)
    with pytest.raises(ValueError, match="Perfil não encontrado"):
        catalog.save(data, expected_revision=revision, prepare_profile="ausente")
    source = catalog.work / "documento"
    source.write_bytes(b"original")
    data["profiles"]["colisao"] = dict(catalog.profile, work_directory=str(source))
    with pytest.raises(OSError):
        catalog.save(data, expected_revision=revision, prepare_profile="colisao")
    assert source.read_bytes() == b"original"
    assert not catalog.load()["profiles"]
    assert not McpReconciliation(catalog.config.root).lock_path.exists()
    assert not McpReconciliation(catalog.config.root).path.exists()


@pytest.mark.parametrize("operation", ["create", "edit", "toggle", "remove", "limits"])
def test_setup_preserves_a_newer_edit_from_the_panel(catalog, operation):
    if operation != "create":
        catalog.save({**catalog.load(), "profiles": {"perfil": catalog.profile}})
    web_edit = catalog.load()
    web_edit["defaults"]["max_queue"] = 8
    ui = Mock()
    ui.Ui.text.return_value = ""
    ui.ask_new_profile_name.return_value = "perfil"
    ui.flow_choice.side_effect = lambda label, values, default: default
    ui.ask.side_effect = lambda label, current="", required=False: (
        "REMOVER" if operation == "remove" else "60" if operation == "limits" else current
    )
    actions = iter([{"create": "1", "limits": "3", "edit": "1", "toggle": "h", "remove": "r"}[operation], "x"])

    def prompt(_):
        action = next(actions)
        if action != "x":
            catalog.save(web_edit)
        return action

    ui.prompt.side_effect = prompt
    if operation in {"create", "limits"}:
        if catalog.key == "excel":
            excel_setup.excel_menu(catalog.config, ui)
        else:
            document_setup.document_menu(catalog.config, ui, catalog.key)
    elif catalog.key == "excel":
        excel_setup._edit(catalog.config, ui, "perfil")
    else:
        document_setup._edit(catalog.config, ui, catalog.key, "perfil")

    assert catalog.load() == web_edit
    assert not (catalog.work / ".onmyoji").exists()
    ui.result.assert_called_once()
    assert ui.result.call_args.args[0] is False
    assert "catálogo de perfis mudou" in ui.result.call_args.args[1]


def test_excel_preparation_rejects_other_platforms_before_installing(tmp_path, monkeypatch):
    ensure = Mock()
    monkeypatch.setattr(runtime, "ensure", ensure)
    monkeypatch.setattr(excel_setup, "os", SimpleNamespace(name="posix"))
    with pytest.raises(ValueError, match="Windows"):
        excel_setup.prepare_components(tmp_path)
    ensure.assert_not_called()


def test_excel_preparation_only_reports_to_the_supplied_progress_handler(tmp_path, monkeypatch, capsys):
    ensure = Mock()
    monkeypatch.setattr(runtime, "ensure", ensure)
    monkeypatch.setattr(excel_setup, "os", SimpleNamespace(name="nt"))
    excel_setup.prepare_components(tmp_path)
    assert capsys.readouterr().out == ""
    assert ensure.call_args.args[0] == tmp_path
    assert ensure.call_args.args[1] == ["pywin32>=306", "jsonschema>=4,<5"]
    assert ensure.call_args.args[3] is None
    ui = Mock()
    excel_setup.install_components(McpConfiguration(tmp_path), ui)
    assert ensure.call_args.args[3] is ui.note
    ui.result.assert_called_once()
