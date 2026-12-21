"""Diagnóstico dos perfis e exclusão mútua do preparo de componentes pela WebUI."""
from __future__ import annotations

import json
import os
import runpy
import sys
from unittest.mock import Mock

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.document_processing import diagnostics, installation
from onmyoji_daemon.mcp.document_processing.contracts import DocumentError


@pytest.fixture
def installers(monkeypatch):
    popen = Mock()
    monkeypatch.setattr(installation.subprocess, "Popen", popen)
    monkeypatch.setattr(installation.ocr, "install_runtime", Mock())
    monkeypatch.setattr(installation.excel, "prepare_components", Mock())
    return popen


@pytest.mark.parametrize("namespace,tier,level,gpu", [
    ("pdf", "base", "base", False), ("ocr", "base", "base", False),
    ("ocr", "cpu", "advanced", False), ("ocr", "gpu", "advanced", True),
])
def test_job_uses_fixed_installer_and_keeps_one_lease(tmp_path, installers, namespace, tier, level, gpu):
    assert installation.status(tmp_path) is None
    assert not (tmp_path / "state").exists()
    job = installation.start(tmp_path, namespace, tier, "isolated")
    assert job["status"] == "queued" and installation.status(tmp_path) == job
    assert installers.call_args.args[0][-2:] == [str(tmp_path.resolve()), job["id"]]
    assert installers.call_args.kwargs["stdout"] == installation.subprocess.DEVNULL
    assert installation._run(tmp_path, "outra-reserva") == 1
    with pytest.raises(DocumentError, match="Outra preparação"):
        installation.start(tmp_path, "pdf", "base", "isolated")

    observations = []

    def install(root, *args, **kwargs):
        observations.append(installation.status(root))
        with pytest.raises(DocumentError, match="Outra preparação"):
            installation.start(root, "ocr", "cpu", "isolated")
        assert installation._run(root, job["id"]) == 1

    installation.ocr.install_runtime.side_effect = install
    assert installation._run(tmp_path, job["id"]) == 0
    assert observations[0]["status"] == "running"
    assert installation.status(tmp_path)["status"] == "success"
    assert installation._run(tmp_path, job["id"]) == 1
    installation.ocr.install_runtime.assert_called_once_with(tmp_path, level, gpu=gpu)
    installation.excel.prepare_components.assert_not_called()
    installers.assert_called_once()
    assert (tmp_path / "state/mcp/document-installation.json").is_file()
    assert not (tmp_path / "configs").exists()


def test_windows_preparation_retries_a_brief_lock_during_startup(tmp_path, monkeypatch, installers):
    assert installation.available("excel") == (os.name == "nt")
    monkeypatch.setattr(installation, "available", lambda namespace: namespace == "excel")
    job = installation.start(tmp_path, "excel", "base", "isolated")
    with installation._lease(tmp_path) as lease:
        monkeypatch.setattr(installation.time, "sleep", lambda _: lease.close())
        assert installation._run(tmp_path, job["id"]) == 0
    installation.excel.prepare_components.assert_called_once_with(tmp_path)
    installation.ocr.install_runtime.assert_not_called()


@pytest.mark.parametrize("namespace,tier,mode", [
    ("outro", "base", "isolated"), ("pdf", "gpu", "isolated"), ("excel", "cpu", "isolated"),
    ("ocr", "arbitrary", "isolated"), ("ocr", "base", "global"),
])
def test_rejects_unconfirmed_target(tmp_path, installers, namespace, tier, mode):
    with pytest.raises(DocumentError):
        installation.start(tmp_path, namespace, tier, mode)
    installers.assert_not_called()
    assert installation.status(tmp_path) is None


def test_runtime_changed_before_worker_started(tmp_path, installers):
    job = installation.start(tmp_path, "pdf", "base", "isolated")
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/onmyoji-system.toml").write_text('[python]\nmode = "global"\n', encoding="utf-8")
    assert installation._run(tmp_path, job["id"]) == 1
    assert installation.status(tmp_path)["status"] == "error"
    installation.ocr.install_runtime.assert_not_called()


def test_worker_entrypoint_rejects_unknown_job(tmp_path, monkeypatch, installers):
    monkeypatch.setattr(sys, "argv", ["installation", str(tmp_path), "desconhecido"])
    monkeypatch.delitem(sys.modules, installation.__name__)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module(installation.__name__, run_name="__main__")
    assert exc.value.code == 1
    installation.ocr.install_runtime.assert_not_called()
    installation.excel.prepare_components.assert_not_called()


def test_expired_or_bad_state_can_be_replaced_and_finished_jobs_are_preserved(tmp_path, installers, monkeypatch):
    state = installation._path(tmp_path)
    state.parent.mkdir(parents=True)
    for invalid in ("{", "[]", '{"id": "abc"}'):
        state.write_text(invalid, encoding="utf-8")
        assert installation.status(tmp_path) is None
    first = installation.start(tmp_path, "pdf", "base", "isolated")
    now = installation.time.time()
    monkeypatch.setattr(installation.time, "time", lambda: now + installation.START_TIMEOUT + 1)
    assert installation.status(tmp_path)["status"] == "error"
    assert installation._run(tmp_path, first["id"]) == 1
    second = installation.start(tmp_path, "ocr", "gpu", "isolated")
    assert first["id"] != second["id"]
    job = installation._read(tmp_path)
    installation._write(tmp_path, job, "running")
    assert installation.status(tmp_path)["status"] == "error"
    with installation._lease(tmp_path):
        assert installation.status(tmp_path)["status"] == "running"
    finished = dict(job, status="success")
    monkeypatch.setattr(installation, "_read", Mock(side_effect=[job, finished]))
    assert installation.status(tmp_path)["status"] == "success"
    installation.ocr.install_runtime.assert_not_called()


def test_failed_installation_never_publishes_pip_details(tmp_path, installers):
    installers.side_effect = OSError("informação privada")
    with pytest.raises(DocumentError, match="iniciar"):
        installation.start(tmp_path, "pdf", "base", "isolated")
    assert installation.status(tmp_path)["status"] == "error"
    installers.side_effect = None
    installation.ocr.install_runtime.side_effect = RuntimeError("informação privada")
    job = installation.start(tmp_path, "ocr", "base", "isolated")
    assert installation._run(tmp_path, job["id"]) == 1
    assert installation.status(tmp_path)["status"] == "error"
    assert "privada" not in json.dumps(installation.status(tmp_path))
    assert "privada" not in installation._path(tmp_path).read_text(encoding="utf-8")


@pytest.fixture
def capabilities(monkeypatch):
    probe = Mock(return_value={
        "runtime_ready": True,
        "packages": {"a": {"installed": "1", "supported": "a==1"},
                     "b": {"installed": None, "supported": "b==2"},
                     "c": {"installed": "2", "supported": "c==3"}},
        "tesseract": {"available": True, "languages": ["eng"]},
        "advanced": {"available": False}, "searchable_pdf": True,
        "pdfa": {"ghostscript": True, "verapdf": False},
    })
    monkeypatch.setattr(diagnostics.ocr, "get_capabilities", probe)
    return probe


def test_pdf_diagnosis_uses_linked_profile_without_changing_pdf(tmp_path, capabilities, monkeypatch):
    config = McpConfiguration(tmp_path)
    pdf = {"ocr_profile": "texto", "icc_profile_path": "perfil.icc"}
    ocr = {"enabled": True, "engine": "tesseract", "languages": ["por", "eng"], "tessdata_dir": "idiomas"}
    monkeypatch.setattr(config, "ocr", lambda: {"profiles": {"texto": ocr}})
    report = diagnostics.diagnose(config, "pdf", pdf)
    capabilities.assert_called_once_with(config.root, {**pdf, **ocr})
    rows = {row["label"]: row for row in report["diagnostics"]}
    assert rows["Perfil OCR"]["ok"] and rows["Perfil ICC"]["value"] == "Configurado"
    assert rows["a"]["ok"] and not rows["b"]["ok"] and not rows["c"]["ok"]
    assert rows["Idiomas ausentes no perfil"]["value"] == "por"
    assert rows["Ghostscript"]["ok"] and not rows["veraPDF"]["ok"]
    assert "tesseract" in report["links"] and report["guidance"]
    assert "languages" not in pdf


@pytest.mark.parametrize("catalog", [{"profiles": {}}, {"profiles": {"texto": {"enabled": False}}}, ValueError()])
def test_missing_ocr_does_not_prevent_pdf_diagnostics(tmp_path, capabilities, monkeypatch, catalog):
    config = McpConfiguration(tmp_path)
    monkeypatch.setattr(config, "ocr", Mock(side_effect=[catalog]))
    profile = {"ocr_profile": "texto"}
    report = diagnostics.diagnose(config, "pdf", profile)
    capabilities.assert_called_once_with(config.root, profile)
    assert report["diagnostics"][0]["ok"] is False
    assert "vínculo" in report["guidance"][0]


@pytest.mark.parametrize("namespace,profile", [
    ("ocr", None), ("pdf", None), ("ocr", {"engine": "tesseract", "languages": ["eng"]}),
])
def test_diagnosis_does_not_report_absent_issues_or_modify_files(tmp_path, capabilities, namespace, profile):
    report = diagnostics.diagnose(McpConfiguration(tmp_path), namespace, profile)
    labels = {row["label"] for row in report["diagnostics"]}
    assert not labels.intersection({"Perfil OCR", "Perfil ICC", "Idiomas ausentes no perfil"})
    assert ("Ghostscript" in labels) == (namespace == "pdf")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("windows,build", [(False, None), (True, None), (True, "16.01")])
def test_excel_probe_reports_prerequisites_only(tmp_path, monkeypatch, windows, build):
    native = {"supported": windows, "available": False, "pywin32": windows, "registered": windows,
              "session_id": 0, "architecture": "x64", "installed_build": build}
    probe = Mock(return_value={"native": native, "platform": "win32" if windows else "linux",
                               "python": "3.11", "direct": {"available": True}})
    monkeypatch.setattr(diagnostics.execution, "get_capabilities", probe)
    profile = {"allow_write": False}
    report = diagnostics.diagnose(McpConfiguration(tmp_path), "excel", profile)
    probe.assert_called_once_with(profile)
    rows = {row["label"]: row for row in report["diagnostics"]}
    assert rows["Leitura direta OOXML"]["ok"] and not rows["Requisitos do Excel nativo"]["ok"]
    if windows:
        assert not rows["Sessão de usuário"]["ok"] and ("Office" in rows) == bool(build)
        if build:
            assert rows["Office"]["value"] == "16.01 · x64"
    else:
        assert "Office" not in rows and "Windows" in report["guidance"][-1]
    assert not report["links"] and "excel.native_probe" in report["guidance"][0]
