"""Contrato do catálogo sem dependência de uma instalação BigHeads."""
from __future__ import annotations

from pathlib import Path
import tomllib

from PIL import Image
import pytest

from onmyoji_daemon.specialists import SpecialistCatalog, SpecialistError
from onmyoji_daemon.state_layout import specialists_path


def _package(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "specialist.toml").write_text(f"""
[specialist]
id = "{path.name}"
name = "Revisão técnica"
short_description = "Revisa textos."
version = 1
""" + """
[[works]]
id = "review"
category = "audit"
description = "Rever texto"
startup_prompt = "  Texto {{workflow.subject}} em {{workflow.project_root}}. {{workflow.extra}} {{other.keep}}\\n"
[[works.outcomes]]
id = "approved"
description = "Texto aprovado."
""", encoding="utf-8")
    (path / "specialist.md").write_text(
        f"Assuma o papel do especialista Revisão técnica ({path.name}).\n\nFaça a revisão.\n", encoding="utf-8")
    (path / "input-schema.review.json").write_text(
        '{"type":"object","required":["project_root","subject"],"properties":{"subject":{"type":"string"}}}',
        encoding="utf-8")
    (path / "output-schema.json").write_text('{"type":"object"}', encoding="utf-8")
    Image.new("RGB", (300, 300), "blue").save(path / "profile.png")
    return path


def _publish(catalog: SpecialistCatalog, *roots: Path, enabled=True) -> dict:
    return catalog.save({"enabled": enabled, "roots": [str(root) for root in roots],
                         "revision": catalog.settings()["revision"]})


def test_settings_preview_optimistic_publication_and_restart(tmp_path):
    root, source = tmp_path / "daemon", tmp_path / "catálogo"
    _package(source / "TLF" / "reviewer")
    catalog = SpecialistCatalog(root)
    initial = catalog.settings()
    assert not initial["enabled"] and not initial["roots"]
    assert catalog.list() == {"enabled": False, "specialists": []}
    preview = catalog.validate({"enabled": True, "roots": [str(source)]})
    assert preview["specialist_count"] == preview["work_count"] == 1
    assert not root.exists()
    saved = _publish(catalog, source, source)
    assert saved["roots"] == [str(source)] and saved["revision"] != initial["revision"]
    assert tomllib.loads(specialists_path(root).read_text(encoding="utf-8")) == {
        "schema_version": 1, "enabled": True, "roots": [str(source)]}
    with pytest.raises(SpecialistError) as error:
        catalog.save({"enabled": False, "roots": [], "revision": initial["revision"]})
    assert error.value.code == "revision_conflict"
    assert SpecialistCatalog(root).settings() == saved
    source.rename(tmp_path / "moved")
    assert catalog.settings()["diagnostics"][0]["code"] == "invalid_specialist_root"
    assert not _publish(catalog, source, enabled=False)["enabled"]
    assert catalog.refresh() == {"enabled": False, "specialists": []}


def test_resolve_separates_public_card_history_developer_and_draft(tmp_path):
    source = tmp_path / "catalog"
    directory = _package(source / "BH" / "reviewer")
    catalog = SpecialistCatalog(tmp_path / "instance")
    _publish(catalog, source, source / "BH")
    card, = catalog.list()["specialists"]
    assert card == catalog.detail("reviewer")
    assert card["category"] == "BH"
    assert card["works"] == [{"work_id": "review", "category": "audit", "description": "Rever texto",
                             "prompt": "  Texto NULL em .. NULL {{other.keep}}\n", "missing": ["subject"]}]
    assert str(directory) not in str(card) and "Faça a revisão" not in str(card)
    assert catalog.profile("reviewer") == (directory / "profile.png").read_bytes()
    invocation = catalog.resolve("reviewer", "review")
    assert invocation.metadata() == {"specialist_id": "reviewer", "work_id": "review", "name": "Revisão técnica",
                                     "version": 1, "revision": card["revision"]}
    original = (directory / "specialist.md").read_bytes().decode("utf-8")
    assert invocation.instructions.startswith(original)
    assert "ID exato): review" in invocation.instructions and str(directory) in invocation.instructions
    assert "Texto NULL" not in invocation.instructions
    assert invocation.contract.input_schema == (directory / "input-schema.review.json").read_bytes()
    assert invocation.contract.output_schema == (directory / "output-schema.json").read_bytes()
    assert invocation.contract.outcomes == (("approved", "Texto aprovado."),)
    assert not invocation.contract.outputs
    with pytest.raises(SpecialistError) as error:
        catalog.resolve("reviewer", "missing")
    assert error.value.code == "specialist_work_unavailable"
    free = catalog.resolve("reviewer")
    assert free == catalog.resolve("reviewer", None)
    assert free.metadata() == {**invocation.metadata(), "work_id": None}
    assert free.contract is None
    assert free.instructions.startswith(original)
    assert str(directory) in free.instructions and "Nenhum trabalho do catálogo" in free.instructions
    assert "ID exato" not in free.instructions and "Texto NULL" not in free.instructions
    for invalid in ("", " ", False, 0, []):
        with pytest.raises(SpecialistError, match="trabalho"):
            catalog.resolve("reviewer", invalid)
    for identifier in (None, "", "../reviewer", "absent"):
        with pytest.raises(SpecialistError):
            catalog.profile(identifier)
    _publish(catalog, source, enabled=False)
    with pytest.raises(SpecialistError, match="indisponível"):
        catalog.resolve("reviewer", "review")


def test_edit_reload_same_version_and_independent_profile(tmp_path):
    source = tmp_path / "catalog"
    first = _package(source / "a")
    second = _package(source / "b")
    reference = second / "help.md"
    reference.write_text("Etapa A", encoding="utf-8")
    with (first / "specialist.md").open("a", encoding="utf-8") as stream:
        stream.write("[fonte](../b/help.md#metodo)")
    catalog = SpecialistCatalog(tmp_path / "instance")
    _publish(catalog, source)
    original = catalog.detail("a")
    Image.new("RGB", (300, 300), "red").save(first / "profile.png")
    edited = catalog.detail("a")
    assert edited["profile_revision"] != original["profile_revision"]
    assert edited["revision"] == original["revision"]
    reference.write_text("Etapa B", encoding="utf-8")
    invocation = catalog.resolve("a", "review")
    assert invocation.revision != original["revision"]
    with (first / "specialist.md").open("a", encoding="utf-8") as stream:
        stream.write("\nEtapa C.")
    updated = catalog.resolve("a", "review")
    assert updated.revision != invocation.revision and "Etapa C." in updated.instructions
    (second / "unlinked.md").write_text("Recurso citado fora de um link Markdown.", encoding="utf-8")
    assert catalog.resolve("a", "review").revision != updated.revision
    (first / "specialist.md").unlink()
    with pytest.raises(SpecialistError):
        catalog.resolve("a", "review")


def test_only_two_levels_package_boundary_collisions_and_independent_errors(tmp_path):
    source = tmp_path / "catalog"
    _package(source / "a" / "duplicate")
    _package(source / "b" / "duplicate")
    _package(source / ".proposed" / "pending")
    _package(source / "c" / "d" / "too-deep")
    _package(source / "direct" / "hidden")
    _package(source / "direct-real")
    _package(source / "direct-real" / "nested")
    (_package(source / "invalid") / "profile.png").unlink()
    catalog = SpecialistCatalog(tmp_path / "instance")
    report = _publish(catalog, source)
    assert sorted(item["code"] for item in report["diagnostics"]) == [
        "duplicate_specialist", "duplicate_specialist", "invalid_package", "manual_only", "manual_only"]
    assert {item["specialist_id"] for item in catalog.list()["specialists"]} == {"direct-real", "hidden"}
    assert catalog.detail("direct-real")["category"] == ""
    with pytest.raises(SpecialistError):
        catalog.resolve("duplicate", "review")


@pytest.mark.parametrize(("filename", "content"), [
    ("specialist.md", b"\xff"), ("specialist.md", b"Papel errado"),
    ("specialist.toml", b"malformed"), ("specialist.toml", b"[specialist]\nid='other'"),
    ("input-schema.review.json", b"{}"), ("output-schema.json", b'{"type":"object","required":1}'),
    ("profile.png", b"corrupt"),
])
def test_invalid_contract_never_available(tmp_path, filename, content):
    path = _package(tmp_path / "source" / "specialist")
    (path / filename).write_bytes(content)
    report = SpecialistCatalog(tmp_path / "instance").validate({"roots": [str(path.parent)]})
    assert report["specialist_count"] == 0 and report["diagnostics"][0]["code"] == "invalid_package"


@pytest.mark.parametrize(("search", "replacement"), [
    ("version = 1", "version = true"), ("version = 1", "version = 0"),
    ("category = \"audit\"", ""), ("[[works.outcomes]]", "[[works.outputs]]"),
    ("short_description", "wrong_key"), ("startup_prompt", "prompt"),
    ("[[works.outcomes]]", "[[works.outcomes]]\nid = 'approved'\ndescription = 'ok'\n[[works.outcomes]]"),
])
def test_manifest_fields(tmp_path, search, replacement):
    path = _package(tmp_path / "catalog" / "reviewer") / "specialist.toml"
    path.write_text(path.read_text(encoding="utf-8").replace(search, replacement), encoding="utf-8")
    report = SpecialistCatalog(tmp_path / "instance").validate({"roots": [str(path.parent.parent)]})
    assert report["diagnostics"][0]["code"] == "invalid_package"


def test_browse_private_directories_links_and_invalid_requests(tmp_path):
    root, source = tmp_path / "instance", tmp_path / "catalog"
    package = _package(source / "reviewer")
    (root / "configs").mkdir(parents=True)
    catalog = SpecialistCatalog(root)
    page = catalog.browse({"path": str(source)})
    assert page == {"path": str(source), "parent": str(tmp_path), "selectable": True,
                    "next_cursor": None, "directories": [{"name": "reviewer", "path": str(package)}]}
    assert catalog.browse({})["directories"]
    for path in (str(root), str(root / "configs"), str(root / "tmp"), str(source / ".."), "relative", r"\\remote\share"):
        with pytest.raises(SpecialistError):
            _publish(catalog, Path(path))
    for data in (None, {"unexpected": True}, {"path": str(root / "configs")}, {"path": str(source), "after": 123}):
        with pytest.raises(SpecialistError):
            catalog.browse(data)
    for data in (None, {}, {"enabled": 1, "roots": []},
                 {"enabled": True, "roots": [False]}, {"enabled": True, "roots": ["x"], "paths": []}):
        with pytest.raises(SpecialistError):
            catalog.save(data)
    original = package / "specialist.md"
    external = tmp_path / "private"
    original.rename(external)
    original.hardlink_to(external)
    assert _publish(catalog, source)["specialist_count"] == 0


def test_project_only_catalog_and_general_switch(tmp_path):
    workspace = tmp_path / "work"
    folder = workspace / "team" / "specialists"
    directory = _package(folder / "Arquitetura" / "review")
    _package(folder / "editor")
    project = {"id": "p" * 16, "workspace": str(workspace), "specialists_folder": "team/specialists"}
    catalog = SpecialistCatalog(tmp_path / "instance")
    report = catalog.inspect_project(workspace, "team/specialists")
    manual = report.pop("diagnostics")
    assert {item["path"] for item in manual if item["code"] == "manual_only"} == {str(directory), str(folder / "editor")}
    assert report == {
        "specialist_count": 2, "work_count": 2, "categories": ["Arquitetura", "Sem categoria"],
        "specialists": [{"name": "Revisão técnica", "specialist_id": "review", "category": "Arquitetura"},
                        {"name": "Revisão técnica", "specialist_id": "editor", "category": "Sem categoria"}]}
    assert catalog.list(project) == {"enabled": False, "specialists": []}
    assert _publish(catalog)["enabled"]
    assert catalog.list() == {"enabled": True, "specialists": []}
    assert not catalog.list({**project, "specialists_folder": None})["specialists"]
    cards = catalog.list(project)["specialists"]
    assert [card["specialist_id"] for card in cards] == ["editor", "review"]
    assert cards[1] == catalog.detail("review", project)
    assert cards[1]["category"] == "Arquitetura"
    assert cards[1]["specialist_project_id"] == project["id"]
    assert catalog.profile("review", project) == (directory / "profile.png").read_bytes()
    invocation = catalog.resolve("review", project=project)
    assert invocation.metadata()["specialist_project_id"] == project["id"]
    assert invocation.work_id is None
    with pytest.raises(SpecialistError):
        catalog.resolve("review")
    _publish(catalog, enabled=False)
    assert not catalog.list(project)["specialists"]
    with pytest.raises(SpecialistError):
        catalog.resolve("review", "review", project)


def test_distinct_project_origin_never_falls_back_to_global(tmp_path):
    catalog = SpecialistCatalog(tmp_path / "instance")
    global_root, local = tmp_path / "global", tmp_path / "local"
    _package(global_root / "review")
    _package(local / "review")
    project = {"id": "p" * 16, "workspace": str(tmp_path), "specialists_folder": "local"}
    _publish(catalog, global_root)
    global_card, local_card = catalog.list(project)["specialists"]
    assert "specialist_project_id" not in global_card and local_card["specialist_project_id"] == project["id"]
    assert local_card["specialist_id"] == global_card["specialist_id"] == "review"
    assert catalog.list({**project, "specialists_folder": "global"})["specialists"] == [global_card]
    local.rename(tmp_path / "moved")
    assert catalog.list(project)["specialists"] == [global_card]
    with pytest.raises(SpecialistError) as unavailable:
        catalog.resolve("review", "review", project)
    assert unavailable.value.code == "specialist_unavailable"
    for folder in (None, "", ".", "..", "../global", r"..\global", str(global_root), "C:relative", "//remote/folder"):
        with pytest.raises(SpecialistError) as invalid:
            catalog.project_root(tmp_path, folder)
        assert invalid.value.code == "invalid_specialist_root"


def test_corrupt_preferences_fail_closed(tmp_path):
    catalog = SpecialistCatalog(tmp_path)
    catalog.path.parent.mkdir(parents=True)
    catalog.path.write_text("enabled = true\nroots = []", encoding="utf-8")
    with pytest.raises(SpecialistError) as failure:
        catalog.list()
    assert failure.value.code == "invalid_specialist_settings"


def test_non_table_work_is_an_invalid_package(tmp_path):
    package = _package(tmp_path / "catalog" / "reviewer")
    catalog = SpecialistCatalog(tmp_path / "instance")
    manifest = package / "specialist.toml"
    original = manifest.read_text(encoding="utf-8")
    manifest.write_text('works = [1]\n' + original.replace("[[works]]", "[[other]]")
                        .replace("[[works.outcomes]]", "[[other.outcomes]]"), encoding="utf-8")
    assert catalog.validate({"roots": [str(package.parent)]})["diagnostics"][0]["code"] == "invalid_package"


def test_non_square_profile_is_an_invalid_package(tmp_path):
    package = _package(tmp_path / "catalog" / "reviewer")
    catalog = SpecialistCatalog(tmp_path / "instance")
    Image.new("RGB", (300, 200), "black").save(package / "profile.png")
    assert catalog.validate({"roots": [str(package.parent)]})["diagnostics"][0]["code"] == "invalid_package"


def test_project_catalog_cannot_resolve_outside_workspace(tmp_path, monkeypatch):
    catalog = SpecialistCatalog(tmp_path / "instance")
    monkeypatch.setattr("onmyoji_daemon.specialists.catalog.CatalogDirectories.root",
                        lambda self, value: tmp_path / "outside")
    with pytest.raises(SpecialistError) as caught:
        catalog.project_root(tmp_path / "workspace", "experts")
    assert caught.value.code == "invalid_specialist_root"
