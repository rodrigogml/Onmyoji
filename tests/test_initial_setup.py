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

@pytest.mark.parametrize("options", [[], ["--action", "menu"], ["--json"], ["--dedicated-menu", "mcp"],
                                      ["--action", "configure", "--skill", "demo"]])
def test_installed_console_redirects_without_touching_layout(tmp_path, monkeypatch, capsys, options):
    import setupOnmyoji as console

    path = console.system_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[shikigami]\nidentity="Example"\ninstalled=true\n', encoding="utf-8")
    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(console.sys, "argv", ["setupOnmyoji.py", *options])
    monkeypatch.setattr(console, "menu", lambda *_: pytest.fail("Menu administrativo legado"))
    monkeypatch.setattr(console, "_startup_layout", lambda *_args, **_kwargs: pytest.fail("Migração sem consentimento"))
    assert console.main() == 0
    text = capsys.readouterr().out
    assert "deprecado" in text and "webui/start.py" in text and "Memória" in text
    assert not (tmp_path / "state").exists()


def test_console_ends_at_installation_without_opening_legacy_admin(tmp_path, monkeypatch, capsys):
    import setupOnmyoji as console

    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(console.sys, "argv", ["setupOnmyoji.py"])
    monkeypatch.setattr(console, "opening_logo", lambda: None)
    monkeypatch.setattr(console, "menu", lambda *_: pytest.fail("Menu administrativo legado"))
    calls = []
    monkeypatch.setattr(console, "initial_installation_wizard",
                        lambda root, data, _skills: calls.append(root) or {**data, "shikigami_installed": True})
    assert console.main() == 0
    text = capsys.readouterr().out
    assert calls == [tmp_path] and "deprecado" in text and "webui/start.py" in text


@pytest.mark.parametrize("answer,expected", [("", []), ("x", []), ("s", [True])])
def test_console_keeps_only_explicit_daemon_installation(tmp_path, monkeypatch, answer, expected):
    import setupOnmyoji as console

    monkeypatch.setattr(console, "ROOT", tmp_path)
    monkeypatch.setattr(console.sys, "argv", ["setupOnmyoji.py", "--install-daemon"])
    monkeypatch.setattr(console, "load_system", lambda root: {"shikigami_installed": True})
    monkeypatch.setattr(console, "prompt", lambda prompt: answer)
    calls = []
    monkeypatch.setattr(console, "daemon_menu", lambda root, *, install_only: calls.append(install_only) or True)
    assert console.main() == 0
    assert calls == expected
