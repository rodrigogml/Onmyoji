from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import setupInitial
from onmyoji_daemon import setup_initial as setup


def pending_configuration(root: Path) -> dict[str, object]:
    workspace = root / "workspace"
    workspace.mkdir()
    data = {
        **setup.default_system(),
        "shikigami_identity": "Tsuki",
        "project_directory": str(workspace),
        "executable": sys.executable,
    }
    configuration = setup.system_path(root)
    configuration.parent.mkdir()
    configuration.write_text(setup.render_system(data), encoding="utf-8")
    return data


def test_complete_rejects_outdated_revision_before_running_codex(tmp_path, monkeypatch):
    pending_configuration(tmp_path)
    revision = setup.initial_revision(tmp_path)
    codex_config = setup.config_path(tmp_path)
    codex_config.parent.mkdir(parents=True, exist_ok=True)
    codex_config.write_text('custom = "new"\n', encoding="utf-8")

    def unexpected():
        pytest.fail("a descoberta não pode começar após uma mudança de revisão")

    monkeypatch.setattr(setupInitial, "discovered_codex", unexpected)
    with pytest.raises(setup.InitialSetupError) as error:
        setupInitial.complete(tmp_path, {"revision": revision, "codex_id": "outdated"})
    assert error.value.code == "setup_changed"
    assert not setup.load_system(tmp_path)["shikigami_installed"]


def test_failed_skill_preparation_keeps_configuration_pending(tmp_path):
    data = pending_configuration(tmp_path)
    catalog = setup.skill_state_path(tmp_path)
    catalog.parent.mkdir()
    catalog.write_text('schema_version = 1\n[skills.demo]\nenabled = "yes"\n', encoding="utf-8")

    with pytest.raises(setup.InitialSetupError) as error:
        setup.complete_initial_installation(tmp_path, setup.initial_revision(tmp_path), data, setup.discover)

    assert error.value.code == "skill_state_failed"
    assert not setup.load_system(tmp_path)["shikigami_installed"]
    assert not setup.config_path(tmp_path).exists()
    assert 'enabled = "yes"' in catalog.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="a conta dedicada é um recurso Linux")
def test_pending_dedicated_profile_remains_a_console_operation(tmp_path):
    data = pending_configuration(tmp_path)
    setup.save_execution_profile(tmp_path, {"mode": "dedicated", "validated": False})
    state = setupInitial.inspect(tmp_path)
    assert state["status"] == "terminal_required"
    assert state["workspace"] == data["project_directory"]
    assert "dedicada" in state["message"]


def test_json_entrypoint_rejects_a_request_supplied_root(tmp_path):
    script = Path(setupInitial.__file__).resolve()
    response = subprocess.run(
        [sys.executable, "-B", str(script), "inspect"],
        cwd=tmp_path, input=b'{"root":"other-instance"}', capture_output=True, timeout=10, check=True,
    )
    assert not response.stderr
    assert json.loads(response.stdout)["error"]["code"] == "invalid_request"
