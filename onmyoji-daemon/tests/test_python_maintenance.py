"""O painel usa somente receitas conhecidas e compartilha a seleção e a reserva da instância."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tomllib
from unittest.mock import Mock

import pytest

from onmyoji_daemon import management, python_components as components, python_environment as environment, python_web, runtime
from onmyoji_daemon.mcp import runtime as mcp
from onmyoji_daemon.mcp.configuration import profile_catalog_revision
from onmyoji_daemon.mcp.document_processing import installation
from onmyoji_daemon.mcp.document_processing.contracts import DocumentError
from onmyoji_daemon.mcp.excel.config import setup as excel
from onmyoji_daemon.mcp.ocr import runtime as ocr
from onmyoji_daemon.mcp.reconciliation import mcp_reconciliation_path


def configured(root, *, mode="isolated"):
    path = runtime.system_path(root)
    path.parent.mkdir(exist_ok=True)
    key = "base_python" if mode == "isolated" else "executable"
    path.write_text('# comentário\nschema_version = 2\n[python]\n'
                    f'mode = "{mode}"\n{key} = {json.dumps(sys.executable)}\n'
                    'campo_extra = 7\n[codex]\nmodel = "preservar"\n# fim\n', encoding="utf-8")
    return path


def test_read_only_status_with_no_venv_and_missing_packages(tmp_path):
    configured(tmp_path)
    data = python_web.dispatch(tmp_path, "status", {})
    assert data["mode"] == "isolated" and data["creating"] and "venv" in data["actions"]
    assert {"daemon", "push", "mcp", "documents", "cpu", "gpu", "all"}.issubset(data["actions"])
    assert ("excel" in data["actions"]) == (os.name == "nt")
    assert {item["state"] for item in data["packages"]} == {"unknown"}
    assert data["installation"] is None and data["other_count"] == 0
    result = python_web.dispatch(tmp_path, "diagnose", {})
    assert result["checks"][0]["target"] == "venv"
    assert not (tmp_path / "state").exists() and not (tmp_path / "venv").exists()


def test_inventory_tracks_each_consumer_and_never_requires_both_paddle_variants():
    groups = components.specifications()
    details = {
        "installed": {"pillow": ["Pillow", "12.2.0"], "py-vapid": ["py_vapid", "1.9.6"],
                      "extra": ["extra", "1.0"]},
        "matches": {"Pillow>=12.1,<14": True, "Pillow==12.1.0": False, "py-vapid>=1.9,<2": True},
    }
    rows, extra = python_web._packages(groups, details)
    data = {r["name"]: r for r in rows}
    assert extra == [["extra", "1.0"]]
    assert data["py-vapid"]["state"] == "ready"
    assert data["Pillow"]["state"] == "incompatible"
    assert {rule["match"] for rule in data["Pillow"]["rules"]} == {False, True}
    assert data["pywebpush"]["state"] == "missing"
    assert {row["name"] for row in rows if row["optional"]} == {"paddlepaddle", "paddlepaddle-gpu", "paddleocr"}
    assert data["paddlepaddle-gpu"]["rules"][0]["requirement"] == ocr.GPU_REQUIREMENT
    coverage = python_web._coverage(groups, details)
    assert coverage["push"] == {"ready": 1, "total": 3}
    assert coverage["daemon"]["ready"] == 2
    assert coverage["all"]["ready"] == 1
    assert coverage["documents"]["ready"] == 0


def test_select_by_server_id_preserves_other_settings_venv_and_detects_changes(tmp_path, monkeypatch):
    path = configured(tmp_path)
    root = runtime.venv_path(tmp_path)
    root.mkdir()
    marker = root / "keep"
    marker.write_text("preservar")
    python = Path(sys._base_executable).resolve()
    monkeypatch.setattr(environment, "_locations", lambda settings: [python])
    discovery = python_web.dispatch(tmp_path, "discover", {})
    option, = discovery["candidates"]
    fields = {"mode": "global", "candidate": option["id"], "confirm": True, "revision": discovery["revision"]}
    original = path.read_bytes()
    with pytest.raises(DocumentError, match="Confirme"):
        python_web.dispatch(tmp_path, "select", fields)
    fields["global_ack"] = True
    for bad in ({"candidate": str(python)}, {"candidate": "desconhecido"}, {"mode": "virtual"}, {"path": str(python)}):
        with pytest.raises(DocumentError):
            python_web.dispatch(tmp_path, "select", fields | bad)
    assert path.read_bytes() == original
    assert python_web.dispatch(tmp_path, "select", fields) == {"saved": True}
    updated = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(updated)
    assert "# comentário" in updated and "# fim" in updated
    assert parsed["python"] == {"mode": "global", "executable": str(python), "base_python": "", "campo_extra": 7}
    assert parsed["codex"] == {"model": "preservar"}
    assert json.loads(mcp_reconciliation_path(tmp_path).read_text(encoding="utf-8"))["pending"]
    assert marker.read_text() == "preservar"
    with pytest.raises(DocumentError, match="mudou"):
        python_web.dispatch(tmp_path, "select", fields)
    assert path.read_text(encoding="utf-8") == updated


@pytest.mark.parametrize("original", [
    "", 'schema_version = 1\r\n[nome]\r\nvalor = "ação"\r\n',
    'schema_version = 2\n[python]', 'schema_version = 2\n[python] # selecao\nmode = "global"',
])
def test_toml_round_trip_and_missing_fields(original):
    fields = {"mode": "isolated", "base_python": 'diretório com espaços\\python.exe', "executable": ""}
    text = environment._render(original, fields)
    assert tomllib.loads(text)["python"] == fields
    if original:
        assert tomllib.loads(text)["schema_version"] == tomllib.loads(original)["schema_version"]
    if "\r\n" in original:
        assert "\n" not in text.replace("\r\n", "")


def test_invalid_config_is_preserved(tmp_path):
    path = configured(tmp_path)
    path.write_text('schema_version = 2\n[python]\nmode = "ambiente"\n', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(runtime.RuntimeError):
        python_web.dispatch(tmp_path, "status", {})
    assert path.read_bytes() == before


def test_server_does_not_offer_executables_under_instance(tmp_path, monkeypatch):
    placed = tmp_path / Path(sys.executable).name
    placed.write_bytes(b"not an interpreter")
    placed.chmod(0o700)
    monkeypatch.setattr(environment, "_locations", lambda settings: [placed, Path("python"), Path(sys.executable).parent])
    monkeypatch.setattr(environment, "probe", Mock(side_effect=AssertionError))
    assert python_web.dispatch(tmp_path, "discover", {})["candidates"] == []


def test_preparation_guardrails_and_repairing_only_missing_pip(tmp_path, monkeypatch):
    configured(tmp_path, mode="global")
    details = {"version": "3.12.0", "virtual": False, "supported": True, "pip": False,
               "writable": True, "ensurepip": True, "installed": {}, "matches": {}}
    monkeypatch.setattr(environment, "probe", lambda *args, **kwargs: details)
    start = Mock(return_value={"status": "queued"})
    monkeypatch.setattr(installation, "start", start)
    data = python_web.overview(tmp_path)
    assert data["actions"] == ["pip"]
    fields = {"revision": data["revision"], "target": "pip", "confirm": True, "global_ack": True}
    for bad in ({"target": "push"}, {"target": "nonexistent"}, {"target": []}, {"confirm": 1},
                {"global_ack": "true"}, {"arguments": ["--upgrade"]}, {"revision": "old"}):
        with pytest.raises(DocumentError):
            python_web.dispatch(tmp_path, "prepare", fields | bad)
    details["writable"] = False
    assert python_web.overview(tmp_path)["actions"] == []
    with pytest.raises(DocumentError, match="gravar"):
        python_web.dispatch(tmp_path, "prepare", fields)
    details["writable"] = True
    start.assert_not_called()
    result = python_web.dispatch(tmp_path, "prepare", fields)
    assert result["installation"]["status"] == "queued"
    start.assert_called_once_with(tmp_path, "python", "pip", "global",
                                  expected_runtime=profile_catalog_revision(runtime.configuration(tmp_path)))
    monkeypatch.setattr(environment, "operation_allowed", lambda root: False)
    with pytest.raises(DocumentError, match="conta operacional"):
        python_web.dispatch(tmp_path, "prepare", fields)
    assert not python_web.overview(tmp_path)["can_select"]


def test_push_recipe_uses_only_the_daemon_transport_requirements(tmp_path, monkeypatch):
    ensure = Mock()
    monkeypatch.setattr(runtime, "ensure", ensure)
    report = Mock()
    components.prepare(tmp_path, "push", report)
    report.assert_called_once_with("push")
    expected = [r for r in management.runtime_requirements()
                if components.package_name(r) in ("pywebpush", "py-vapid", "cryptography")]
    assert len(expected) == 3
    ensure.assert_called_once_with(tmp_path, expected, management.WEB_PUSH_PROBE)
    assert "WebPusher" in management.WEB_PUSH_PROBE and "Vapid02" in management.WEB_PUSH_PROBE
    with pytest.raises(ValueError):
        components.prepare(tmp_path, "pip install", report)


@pytest.mark.parametrize("target", ["all", "daemon", "mcp", "documents", "cpu", "gpu"])
def test_recipes_and_stages_do_not_depend_on_panel_pip(tmp_path, monkeypatch, target):
    daemon = Mock(return_value=(True, "ok"))
    base = Mock()
    models = Mock()
    commands, stages = [], []
    monkeypatch.setattr(management, "ensure_runtime", daemon)
    monkeypatch.setattr(mcp, "ensure_mcp_runtime", base)
    monkeypatch.setattr(ocr, "prepare_advanced_models", models)
    monkeypatch.setattr(ocr, "get_capabilities", lambda root: {})
    monkeypatch.setattr(ocr, "pip_command", Mock(side_effect=DocumentError("installation_failed", "sem pip")))
    monkeypatch.setattr(ocr, "_run_install", lambda command, **kwargs: commands.append((command, kwargs)))
    monkeypatch.setenv("PIP_BREAK_SYSTEM_PACKAGES", "1")
    components.prepare(tmp_path, target, stages.append)
    if target in {"daemon", "all"}:
        daemon.assert_called_once_with(tmp_path, repair=True)
    else:
        daemon.assert_not_called()
    if target != "daemon":
        base.assert_called_once_with(tmp_path)
    if target in {"all", "documents"}:
        assert stages == (["daemon"] if target == "all" else []) + ["mcp", "documents"]
        assert len(commands) == 1 and "Pillow==12.1.0" in commands[0][0]
    elif target in {"cpu", "gpu"}:
        assert stages == ["mcp", target, "models"]
        assert "uninstall" in commands[0][0]
        models.assert_called_once_with(tmp_path, device="gpu:0" if target == "gpu" else "cpu", progress=None)
        assert any(ocr.GPU_REQUIREMENT in cmd for cmd, _ in commands) == (target == "gpu")
    else:
        assert stages == [target] and not commands
    for cmd, kwargs in commands:
        assert cmd[0] == str(runtime.python(tmp_path))
        assert "PIP_BREAK_SYSTEM_PACKAGES" not in kwargs["environment"]
        assert kwargs["cwd"].is_relative_to(tmp_path / "tmp")


def test_excel_preparation_limited_to_windows(tmp_path, monkeypatch):
    prepare = Mock()
    monkeypatch.setattr(excel, "prepare_components", prepare)
    if os.name == "nt":
        components.prepare(tmp_path, "excel", Mock())
        prepare.assert_called_once_with(tmp_path)
    else:
        with pytest.raises(ValueError):
            components.prepare(tmp_path, "excel", Mock())
        prepare.assert_not_called()


def test_installer_holds_reservation_reports_only_safe_messages_and_rejects_changed_target(tmp_path, monkeypatch):
    path = configured(tmp_path)
    monkeypatch.setattr(installation.subprocess, "Popen", Mock())
    selection = environment.selection(tmp_path)
    with pytest.raises(DocumentError, match="mudou"):
        installation.start(tmp_path, "python", "all", "isolated", expected_runtime="stale")
    job = installation.start(tmp_path, "python", "all", "isolated")
    with pytest.raises(DocumentError, match="Outra preparação"):
        installation.start(tmp_path, "pdf", "base", "isolated")
    with pytest.raises(DocumentError, match="Outra preparação"):
        with installation.exclusive(tmp_path):
            pytest.fail("A configuração não pode ser alterada durante o preparo.")

    def simulate(root, target, report):
        report("daemon")
        assert "Daemon" in installation.status(root)["message"]
        report("mensagem privada")
        assert "privada" not in installation.status(root)["message"]
        with pytest.raises(DocumentError):
            installation.start(root, "ocr", "gpu", "isolated")
        raise RuntimeError("mensagem privada")

    monkeypatch.setattr(components, "prepare", simulate)
    assert installation._run(tmp_path, job["id"]) == 1
    assert installation.status(tmp_path)["status"] == "error"
    assert "privada" not in installation._path(tmp_path).read_text()
    job = installation.start(tmp_path, "python", "push", "isolated")
    path.write_text('[python]\nmode = "global"\n', encoding="utf-8")
    assert installation._run(tmp_path, job["id"]) == 1
    assert "mudou" in installation.status(tmp_path)["message"]
    assert installation.status(tmp_path, current_runtime=profile_catalog_revision(runtime.configuration(tmp_path))) is None
    assert installation.status(tmp_path, current_runtime=profile_catalog_revision(selection.config))["status"] == "error"


def test_repair_does_not_request_administrative_credentials(tmp_path, monkeypatch):
    configured(tmp_path, mode="global")
    monkeypatch.setattr(runtime, "installation_requires_sudo", lambda root: True)
    monkeypatch.setattr(runtime, "ensure", Mock(side_effect=AssertionError))
    with pytest.raises(PermissionError):
        components.prepare(tmp_path, "push", Mock())
