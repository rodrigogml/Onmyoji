"""Contrato do portal de perfis documentais com catálogos locais isolados."""
import io
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import Mock

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration, ProfileCatalogConflict, profile_catalog_revision
from onmyoji_daemon.mcp.document_processing import configuration as documents, web
from onmyoji_daemon.mcp.document_processing.contracts import DocumentError
from onmyoji_daemon.mcp.excel.config import configuration as excel


@pytest.fixture
def config(tmp_path, monkeypatch):
    root, work = tmp_path / "instance", tmp_path / "work"
    (root / "configs").mkdir(parents=True)
    work.mkdir()
    (root / "configs/onmyoji-system.toml").write_text(
        f'[codex]\nproject_directory = "{work.as_posix()}"\n[python]\nmode = "global"\n', encoding="utf-8",
    )
    monkeypatch.setattr(web, "diagnose", Mock(return_value={"diagnostics": [], "guidance": []}))
    monkeypatch.setattr(web.installation, "start", Mock(return_value={"status": "queued", "message": "Preparando."}))
    monkeypatch.setattr(web.installation, "status", Mock(return_value=None))
    return McpConfiguration(root)


def _status(config, key):
    return web.dispatch(config, key, "status", {})


def _submit(config, key, action, **values):
    revision = profile_catalog_revision(getattr(config, key)())
    return web.dispatch(config, key, action, {"revision": revision, **values})


def _form(config, key, **changes):
    work = documents.workspace_for(config.root)
    fields = {
        "name": "default", "description": "  Documentos da equipe  ",
        "readable_roots": f" {work / 'entrada'} \r\n \r\n{work / 'arquivo'}\n",
        "writable_roots": f" {work / 'saída'} ", "work_directory": str(work / key / "work"),
    }
    if key == "ocr":
        fields.update(dpi="300", languages="por, eng; ita \n spa", rotate_pages="1", deskew="0")
    return {**fields, **changes}


@pytest.mark.parametrize("key", ["pdf", "ocr", "excel"])
def test_profile_lifecycle_preserves_enabled_state_and_user_files(config, key):
    work = documents.workspace_for(config.root)
    status = _status(config, key)
    source = excel if key == "excel" else documents
    assert status["defaults"] == source.DEFAULTS
    assert status["maximums"] == source.MAXIMUMS
    assert status["revision"] == profile_catalog_revision(getattr(config, key)())
    assert status["workspace"] == str(work) and status["workspace_error"] == ""
    assert status["template"]["enabled"] is False
    assert status["suggested_name"] == "default" and status["profiles"] == []
    assert status["installation"] is None
    assert status["install_available"] == web.installation.available(key)
    assert status["runtime_mode"] == "global"
    assert not list(work.iterdir())

    form = _form(config, key, enabled="1")
    assert _submit(config, key, "create", **form)["message"]
    created = _status(config, key)
    profile, = created["profiles"]
    assert created["revision"] != status["revision"] and created["suggested_name"] == ""
    assert profile["enabled"] is False and profile["description"] == "Documentos da equipe"
    assert profile["readable_roots"] == [str(work / "entrada"), str(work / "arquivo")]
    assert profile["writable_roots"] == [str(work / "saída")]
    directory = Path(profile["work_directory"])
    assert directory.is_dir() and all((work / name).is_dir() for name in ("entrada", "arquivo", "saída"))
    directory.rmdir()
    _submit(config, key, "enable", name="default")
    assert directory.is_dir()
    _submit(config, key, "edit", **dict(form, description="Revisado", enabled="0"))
    saved = getattr(config, key)()["profiles"]["default"]
    assert saved["enabled"] is True and saved["description"] == "Revisado"
    directory.rmdir()
    _submit(config, key, "disable", name="default")
    assert _status(config, key)["profiles"][0]["enabled"] is False
    assert not directory.exists()
    result = work / "saída/resultado"
    result.write_bytes(b"original")
    with pytest.raises(DocumentError) as exc:
        _submit(config, key, "remove", name="default", confirm="1")
    assert exc.value.code == "confirmation_required"
    _submit(config, key, "remove", name="default", confirm="Remover")
    assert not getattr(config, key)()["profiles"]
    assert result.read_bytes() == b"original"
    web.diagnose.assert_not_called()
    web.installation.start.assert_not_called()


def test_missing_workspace_allows_reading_defaults_but_blocks_profile_creation(config):
    form = _form(config, "pdf")
    (config.root / "configs/onmyoji-system.toml").unlink()
    status = _status(config, "pdf")
    assert status["workspace_error"] and not status["workspace"] and status["template"] == {}
    assert status["defaults"] == documents.DEFAULTS
    with pytest.raises(ValueError, match="workspace"):
        _submit(config, "pdf", "create", **form)
    assert not config.pdf()["profiles"]


@pytest.mark.parametrize("key,action,form", [
    ("email", "status", {}), ("pdf", "save", {}), ("ocr", "status", None), ("ocr", "status", []),
    ("excel", "create", {"name": 1}), ("pdf", "edit", {"description": "a\0b"}),
])
def test_invalid_requests_are_rejected_before_dispatch(config, key, action, form):
    with pytest.raises(DocumentError) as exc:
        web.dispatch(config, key, action, form)
    assert exc.value.code == "invalid_form"
    web.installation.status.assert_not_called()


@pytest.mark.parametrize("name", ["", "perfil.nome", "../perfil", " ", "a" * 101])
def test_invalid_names_never_create_directories(config, name):
    with pytest.raises(DocumentError) as exc:
        _submit(config, "pdf", "create", **_form(config, "pdf", name=name))
    assert exc.value.code == "invalid_name"
    assert not list(documents.workspace_for(config.root).iterdir())


def test_duplicate_and_missing_profiles_are_rejected(config):
    form = _form(config, "pdf", name="A-_" + "x" * 97)
    _submit(config, "pdf", "create", **form)
    saved = config.pdf()
    with pytest.raises(DocumentError) as exc:
        _submit(config, "pdf", "create", **dict(form, description="Duplicado"))
    assert exc.value.code == "profile_exists"
    for action in ("edit", "enable", "disable", "remove", "diagnose"):
        with pytest.raises(DocumentError) as exc:
            _submit(config, "pdf", action, name="ausente")
        assert exc.value.code == "profile_unavailable"
    assert config.pdf() == saved
    web.diagnose.assert_not_called()


@pytest.mark.parametrize("key", ["pdf", "ocr", "excel"])
def test_limit_updates_require_all_positive_integers_and_preserve_profiles(config, key):
    _submit(config, key, "create", **_form(config, key))
    before = getattr(config, key)()
    maximums = _status(config, key)["maximums"]
    form = {name: str(limit) for name, limit in maximums.items()}
    for invalid in ("", "1.0", "-2", "1" * 13):
        with pytest.raises(DocumentError) as exc:
            _submit(config, key, "limits", **dict(form, max_queue=invalid))
        assert exc.value.code == "invalid_number"
    for invalid in ("0", str(maximums["max_queue"] + 1)):
        with pytest.raises(ValueError, match="max_queue"):
            _submit(config, key, "limits", **dict(form, max_queue=invalid))
    assert getattr(config, key)() == before
    _submit(config, key, "limits", **form)
    assert getattr(config, key)() == {**before, "defaults": maximums}


def test_stale_revision_prevents_all_writes_diagnosis_and_installation(config):
    revision = _status(config, "ocr")["revision"]
    changed = config.ocr()
    changed["defaults"]["max_pages"] = 9
    config.save_ocr(changed)
    for action in ("create", "edit", "enable", "disable", "remove", "limits", "diagnose", "install"):
        with pytest.raises(ProfileCatalogConflict):
            web.dispatch(config, "ocr", action, {"revision": revision})
    assert config.ocr() == changed
    web.installation.start.assert_not_called()
    web.diagnose.assert_not_called()


def test_concurrent_setup_change_during_submission_is_preserved(config, monkeypatch):
    save = config.save_pdf
    changed = config.pdf()
    changed["defaults"]["max_queue"] = 3

    def save_after_setup(*args, **kwargs):
        save(changed)
        save(*args, **kwargs)

    monkeypatch.setattr(config, "save_pdf", save_after_setup)
    with pytest.raises(ProfileCatalogConflict):
        _submit(config, "pdf", "create", **_form(config, "pdf"))
    assert config.pdf() == changed
    assert not list(documents.workspace_for(config.root).iterdir())


@pytest.mark.parametrize("field", ["readable_roots", "writable_roots", "work_directory"])
def test_directories_must_stay_inside_the_workspace(config, field):
    outside = config.root / "fora"
    with pytest.raises(ValueError, match="workspace"):
        _submit(config, "pdf", "create", **_form(config, "pdf", **{field: str(outside)}))
    assert not outside.exists() and not config.pdf()["profiles"]
    assert not list(documents.workspace_for(config.root).iterdir())


@pytest.mark.parametrize("key,field", [
    ("pdf", "ghostscript_path"), ("pdf", "verapdf_path"), ("ocr", "tesseract_path"),
])
def test_executable_choices_limited_to_setup_path_or_default(config, key, field):
    local = str(config.root / "bin" / "local")
    default = documents.profile_defaults(config.root, key)
    profile = {**default, field: local}
    config.save_document_profiles(key, {**getattr(config, key)(), "profiles": {"default": profile}})
    for path in (local, default[field]):
        _submit(config, key, "edit", **_form(config, key, **{field: path}))
        assert getattr(config, key)()["profiles"]["default"][field] == path
    with pytest.raises(DocumentError) as exc:
        _submit(config, key, "edit", **_form(config, key, **{field: "outro-programa"}))
    assert exc.value.code == "invalid_executable"


def test_pdf_icc_requires_an_existing_file_in_an_authorized_directory(config):
    icc = config.root / "configs/mcp/pdf/resources/color.icc"
    icc.parent.mkdir(parents=True)
    for path in (icc, config.root / "configs/onmyoji-system.toml"):
        with pytest.raises(ValueError):
            _submit(config, "pdf", "create", **_form(config, "pdf", icc_profile_path=str(path)))
    icc.write_bytes(b"icc")
    _submit(config, "pdf", "create", **_form(config, "pdf", icc_profile_path=f" {icc} "))
    assert config.pdf()["profiles"]["default"]["icc_profile_path"] == str(icc)


def test_pdf_links_only_active_ocr_profiles_and_preserves_an_existing_unavailable_link(config):
    _submit(config, "ocr", "create", **_form(config, "ocr", name="scanner"))
    assert not _status(config, "pdf")["ocr_profiles"]
    linked = _form(config, "pdf", ocr_profile="scanner")
    with pytest.raises(DocumentError) as exc:
        _submit(config, "pdf", "create", **linked)
    assert exc.value.code == "ocr_profile_unavailable"
    _submit(config, "ocr", "enable", name="scanner")
    assert _status(config, "pdf")["ocr_profiles"] == ["scanner"]
    _submit(config, "pdf", "create", **linked)
    _submit(config, "pdf", "create", **dict(linked, name="a"))
    _submit(config, "pdf", "create", **_form(config, "pdf", name="sem_ocr"))
    assert _status(config, "ocr")["ocr_references"] == {"scanner": ["a", "default"]}
    _submit(config, "ocr", "disable", name="scanner")
    _submit(config, "pdf", "edit", **dict(linked, description="Revisado"))
    assert config.pdf()["profiles"]["default"]["ocr_profile"] == "scanner"
    _submit(config, "pdf", "edit", **dict(linked, ocr_profile=""))
    assert _status(config, "ocr")["ocr_references"] == {"scanner": ["a"]}


@pytest.mark.parametrize("key,related", [("pdf", "ocr"), ("ocr", "pdf")])
def test_broken_related_catalog_does_not_block_independent_profiles(config, key, related):
    path = config.root / f"configs/mcp/{related}.toml"
    path.parent.mkdir(parents=True)
    path.write_text("inválido", encoding="utf-8")
    _submit(config, key, "create", **_form(config, key))
    status = _status(config, key)
    assert status["profiles"] and not status["ocr_profiles"] and not status["ocr_references"]
    assert path.read_text(encoding="utf-8") == "inválido"


def test_ocr_languages_preprocessing_and_runtime_paths(config):
    tessdata = config.root / "tessdata"
    models = config.root / "state/mcp/ocr/models/local"
    form = _form(config, "ocr", engine="paddleocr", dpi="600", tessdata_dir=f" {tessdata} ",
                 advanced_model_directory=str(models))
    _submit(config, "ocr", "create", **form)
    saved = config.ocr()["profiles"]["default"]
    assert saved["engine"] == "paddleocr" and saved["dpi"] == 600
    assert saved["languages"] == ["por", "eng", "ita", "spa"]
    assert saved["rotate_pages"] is True and saved["deskew"] is False
    assert saved["tessdata_dir"] == str(tessdata) and saved["advanced_model_directory"] == str(models)
    assert not tessdata.exists() and not models.exists()
    _submit(config, "ocr", "edit", **dict(form, engine="tesseract", dpi="72"))
    assert config.ocr()["profiles"]["default"]["dpi"] == 72


@pytest.mark.parametrize("field,value", [
    ("dpi", "71"), ("dpi", "601"), ("dpi", ""), ("engine", "externo"), ("languages", ""),
    ("languages", "por+eng"), ("advanced_model_directory", "../outro"),
])
def test_ocr_rejects_invalid_options(config, field, value):
    with pytest.raises(ValueError):
        _submit(config, "ocr", "create", **_form(config, "ocr", **{field: value}))
    assert not config.ocr()["profiles"]


def test_tessdata_requires_an_absolute_path_without_shell_characters(config):
    for path in ("relativo", str(config.root / "a&b"), str(config.root / "a\nb")):
        with pytest.raises(DocumentError) as exc:
            _submit(config, "ocr", "create", **_form(config, "ocr", tessdata_dir=path))
        assert exc.value.code == "invalid_path"


def test_excel_policies_require_explicit_trust_and_unchecked_fields_are_disabled(config):
    for policy in ("allow_macros", "allow_addins", "allow_unverified_active_content"):
        with pytest.raises(ValueError, match="confiável"):
            _submit(config, "excel", "create", **_form(config, "excel", **{policy: "1"}))
    policies = dict.fromkeys(excel.POLICIES, "1")
    _submit(config, "excel", "create", **_form(config, "excel", **policies))
    saved = config.excel()["profiles"]["default"]
    assert all(saved[policy] is True for policy in policies)
    _submit(config, "excel", "edit", **_form(config, "excel"))
    saved = config.excel()["profiles"]["default"]
    assert all(saved[policy] is False for policy in policies)


@pytest.mark.parametrize("key,field", [("ocr", "rotate_pages"), ("excel", "allow_macros")])
def test_checkboxes_only_accept_binary_flags(config, key, field):
    with pytest.raises(DocumentError) as exc:
        _submit(config, key, "create", **_form(config, key, **{field: "yes"}))
    assert exc.value.code == "invalid_option"


def test_diagnosis_uses_saved_inactive_profile_or_environment(config):
    assert _submit(config, "ocr", "diagnose") == web.diagnose.return_value
    web.diagnose.assert_called_once_with(config, "ocr", None)
    _submit(config, "ocr", "create", **_form(config, "ocr"))
    _submit(config, "ocr", "diagnose", name="default", tesseract_path="outro")
    web.diagnose.assert_called_with(config, "ocr", config.ocr()["profiles"]["default"])


def test_install_requires_confirmation_and_passes_the_selected_runtime_and_tier(config):
    mode = _status(config, "ocr")["runtime_mode"]
    with pytest.raises(DocumentError) as exc:
        _submit(config, "ocr", "install", runtime_mode=mode)
    assert exc.value.code == "confirmation_required"
    web.installation.start.assert_not_called()
    result = _submit(config, "ocr", "install", confirm="1", tier="cpu", runtime_mode=mode)
    web.installation.start.assert_called_once_with(config.root, "ocr", "cpu", mode)
    assert result == {"installation": web.installation.start.return_value, "message": "Preparando."}
    _submit(config, "pdf", "install", confirm="1", runtime_mode=mode)
    web.installation.start.assert_called_with(config.root, "pdf", "base", mode)


def test_polling_does_not_require_a_valid_catalog_or_revision(config, monkeypatch):
    monkeypatch.setattr(config, "excel", Mock(side_effect=ValueError("indisponível")))
    job = {"namespace": "ocr", "status": "running", "message": "Preparando."}
    web.installation.status.return_value = job
    assert web.dispatch(config, "excel", "installation", {}) == {"installation": job}
    config.excel.assert_not_called()
    web.installation.status.assert_called_once_with(config.root)
    web.installation.start.assert_not_called()


@pytest.mark.parametrize("operation,payload,code", [
    ("pdf:edit", "{}", "stale_revision"), ("ocr:create", "[]", "invalid_form"),
    ("excel:status", "{", "invalid_config"),
])
def test_cli_reports_stable_error_codes(config, monkeypatch, capsys, operation, payload, code):
    monkeypatch.setattr(sys, "argv", ["web", "--home", str(config.root), operation])
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    assert web.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and result["error"]["code"] == code and result["error"]["message"]


def test_cli_masks_private_details_from_operational_failures(config, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["web", "--home", str(config.root), "excel:status"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    web.installation.status.side_effect = OSError("detalhe privado")
    assert web.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and result["error"]["code"] == "config_unavailable"
    assert "Excel" in result["error"]["message"] and "privado" not in result["error"]["message"]


def test_module_entrypoint_emits_one_json_result(config, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["web", "--home", str(config.root), "pdf:status"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    monkeypatch.delitem(sys.modules, web.__name__)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module(web.__name__, run_name="__main__")
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "data": _status(config, "pdf")}
