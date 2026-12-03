"""Verifica o vínculo entre o instalador externo e o executável selecionado."""

import os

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
