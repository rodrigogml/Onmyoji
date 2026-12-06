"""Verifica o vínculo entre o instalador externo e o executável selecionado."""

import os

import pytest

from onmyoji_daemon import codex_external_update


def test_npm_targets_the_original_global_prefix_and_the_confirmed_release(tmp_path, monkeypatch):
    prefix = tmp_path / "codex externo"
    modules = prefix / "node_modules" if os.name == "nt" else prefix / "lib" / "node_modules"
    package = modules / "@openai" / "codex"
    entrypoint = package / "bin" / "codex.js"
    entrypoint.parent.mkdir(parents=True)
    entrypoint.touch()
    (package / "package.json").write_text('{"name":"@openai/codex"}', encoding="utf-8")
    if os.name == "nt":
        configured = prefix / "codex.cmd"
        configured.write_bytes(b'node "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*')
    else:
        configured = prefix / "bin" / "codex"
        configured.parent.mkdir()
        configured.symlink_to(entrypoint)
    manager = str(tmp_path / "npm")
    monkeypatch.setattr(codex_external_update, "_npm_command", lambda: (manager,))

    update = codex_external_update.external_codex_updater(str(configured), configured.resolve(), "2.0.0")

    assert update is not None
    assert update.executable == str(configured)
    assert update.command == (
        manager, "install", "--global", "--prefix", str(prefix), "--registry=https://registry.npmjs.org/", "@openai/codex@2.0.0",
    )


def test_project_local_npm_installation_is_not_treated_as_a_global_prefix(tmp_path):
    package = tmp_path / "node_modules" / "@openai" / "codex"
    executable = package / "bin" / "codex.js"
    executable.parent.mkdir(parents=True)
    executable.touch()
    (package / "package.json").write_text('{"name":"@openai/codex"}', encoding="utf-8")

    assert codex_external_update.external_codex_updater(str(executable), executable, "2.0.0") is None


def _link_directory(link, target):
    if os.name == "nt":
        from _winapi import CreateJunction

        CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _standalone_paths(tmp_path, *, launcher_follows_current):
    home = tmp_path / "Codex CLI"
    standalone = home / "packages" / "standalone"
    release = standalone / "releases" / "1.0.0-platform"
    name = "codex.exe" if os.name == "nt" else "codex"
    active = release / "bin" / name
    active.parent.mkdir(parents=True)
    active.touch()
    (release / "codex-package.json").touch()
    current = standalone / "current"
    _link_directory(current, release)
    launcher = home / "bin" / name
    target = current / "bin" if launcher_follows_current else active.parent
    if os.name == "nt":
        _link_directory(launcher.parent, target)
    else:
        launcher.parent.mkdir()
        launcher.symlink_to(target / name)
    return home, active, current / "bin" / name, launcher


@pytest.mark.parametrize("selection", ["current", "launcher", "PATH", "release"])
def test_standalone_updates_its_own_installation_and_preserves_stable_selection(tmp_path, monkeypatch, selection):
    home, active, current, launcher = _standalone_paths(tmp_path, launcher_follows_current=True)
    monkeypatch.setattr(codex_external_update.shutil, "which", lambda name: str(launcher) if name == "codex" else None)
    configured = str({"current": current, "launcher": launcher, "PATH": "codex", "release": active}[selection])

    update = codex_external_update.external_codex_updater(configured, active, "2.0.0")

    assert update is not None
    assert update.executable == (str(current) if selection == "release" else configured)
    assert update.command == (str(active), "update")
    assert dict(update.environment) == {
        "CODEX_HOME": str(home), "CODEX_INSTALL_DIR": str(launcher.parent), "CODEX_RELEASE": "2.0.0",
        "CODEX_INSTALL_DAEMON_ONLY": "0", "CODEX_INSTALL_DEFER_SELECTION": "0",
    }


def test_standalone_requires_a_launcher_that_tracks_the_current_release(tmp_path, monkeypatch):
    _, active, current, launcher = _standalone_paths(tmp_path, launcher_follows_current=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))

    assert launcher.resolve(strict=True) == active
    assert codex_external_update.external_codex_updater(str(current), active, "2.0.0") is None
