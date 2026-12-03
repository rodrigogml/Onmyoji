from pathlib import Path
import subprocess
import threading

import pytest

from onmyoji_daemon import codex_cli_configuration as configuration


def test_discovery_only_executes_trusted_candidates_and_lists_valid_versions(tmp_path, monkeypatch):
    active = tmp_path / "active" / "codex.exe"
    other = tmp_path / "other" / "codex.exe"
    spoof = tmp_path / "spoof" / "codex.exe"
    invalid = tmp_path / "invalid" / "codex.exe"
    candidates = [active, other, spoof, active, invalid, tmp_path / "missing.exe"]
    for path in (active, other, spoof, invalid):
        path.parent.mkdir()
        path.touch()
        path.chmod(0o700)

    monkeypatch.setattr(configuration, "_discovery_paths", lambda *_: iter(candidates))
    monkeypatch.setattr(configuration, "_trusted_executable", lambda path, trusted, _: path in trusted or path in (other, invalid))
    executions = []

    def run(args, **kwargs):
        path = Path(args[0])
        executions.append(path)
        assert args[1:] == ["--version"]
        assert kwargs["cwd"] == tmp_path / "tmp" / "codex-cli"
        assert kwargs["env"]["CODEX_HOME"] == str(kwargs["cwd"])
        output = {active: "codex-cli 1.0.0", other: "codex-cli 2.3.4-alpha.5+build", invalid: "foobar 1.0.0"}[path]
        return subprocess.CompletedProcess(args, 0, output)

    monkeypatch.setattr(configuration.subprocess, "run", run)

    progressive = []
    found = configuration.discover_executables(tmp_path, str(active), on_found=progressive.append)
    assert found == [
        {"path": str(active), "version": "1.0.0"},
        {"path": str(other), "version": "2.3.4-alpha.5+build"},
    ]
    assert progressive == found
    assert executions == [active, other, invalid]


def test_discovery_stops_before_probing_the_next_binary(tmp_path, monkeypatch):
    first = tmp_path / "first.exe"
    second = tmp_path / "second.exe"
    for path in (first, second):
        path.touch()
        path.chmod(0o700)

    stopped = threading.Event()
    monkeypatch.setattr(configuration, "_discovery_paths", lambda *_: iter((first, second)))
    monkeypatch.setattr(configuration, "_trusted_executable", lambda *_: True)
    executions = []

    def run(args, **kwargs):
        executions.append(Path(args[0]))
        stopped.set()
        return subprocess.CompletedProcess(args, 0, "codex-cli 1.2.3")

    monkeypatch.setattr(configuration.subprocess, "run", run)

    assert configuration.discover_executables(tmp_path, "", cancelled=stopped.is_set) == [
        {"path": str(first), "version": "1.2.3"},
    ]
    assert executions == [first]


@pytest.mark.parametrize("returncode,output", [
    (1, "codex-cli 1.2.3"),
    (0, ""),
    (0, "foo codex-cli 1.2.3"),
    (0, "codex-cli 1.2.3\nsegunda linha"),
])
def test_version_probe_rejects_non_codex_output(tmp_path, monkeypatch, returncode, output):
    executable = tmp_path / "codex.exe"
    executable.touch()
    executable.chmod(0o700)
    monkeypatch.setattr(configuration.subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, returncode, output))

    with pytest.raises(configuration.CodexCliConfigurationError, match="não confirmou uma versão"):
        configuration.probe_executable(tmp_path, str(executable), active=str(executable))


def test_catalog_projects_only_reported_efforts_and_service_tiers(tmp_path, monkeypatch):
    version = {"path": "selected", "version": "1.2.3"}
    catalog = [
        {
            "id": "catalog-record",
            "model": "chosen",
            "displayName": "Modelo anunciado",
            "supportedReasoningEfforts": [{"reasoningEffort": "medium"}, {"reasoningEffort": "future"}],
            "defaultReasoningEffort": "future",
            "isDefault": True,
            "serviceTiers": [{"id": "default", "name": "Padrão"}, {"id": "fast", "name": "Rápida"},
                             {"id": "fast", "name": "Duplicada"}, {"id": "invalid space", "name": "Inválida"}],
        },
        {
            "id": "other",
            "supportedReasoningEfforts": [{"reasoningEffort": "low"}],
        },
        {"model": "no-adjustment", "supportedReasoningEfforts": []},
    ]
    def fetch(root, executable, *, timeout, configurable_only):
        assert root == tmp_path
        assert executable == "selected"
        assert timeout > 0
        assert configurable_only is False
        return catalog, ""

    monkeypatch.setattr(configuration, "fetch_codex_model_catalog", fetch)

    models = configuration.cli_model_catalog(tmp_path, version)

    assert models == [
        {"id": "chosen", "label": "Modelo anunciado", "efforts": [{"id": "medium", "label": "Médio"}, {"id": "future", "label": "future"}],
         "default_effort": "future", "is_default": True, "service_tiers": [{"id": "fast", "label": "Rápida"}]},
        {"id": "other", "label": "other", "efforts": [{"id": "low", "label": "Baixo"}], "default_effort": "low", "is_default": False, "service_tiers": []},
        {"id": "no-adjustment", "label": "no-adjustment", "efforts": [], "default_effort": "", "is_default": False, "service_tiers": []},
    ]
    assert configuration.compatible_defaults(models, "other", "low") == ("other", "low")
    assert configuration.compatible_defaults(models, "other", "future") == ("other", "low")
    assert configuration.compatible_defaults(models, "removed", "medium") == ("chosen", "future")
    assert configuration.compatible_defaults(models, "", "") == ("chosen", "future")
    assert configuration.compatible_defaults(models, "no-adjustment", "medium") == ("no-adjustment", "")
    assert configuration.compatible_service_tier(models, "chosen", "fast") == "fast"
    assert configuration.compatible_service_tier(models, "other", "fast") == ""
    assert configuration.compatible_service_tier(models, "removed", "fast") == ""


def test_catalog_failure_does_not_hide_the_executable_version(tmp_path, monkeypatch):
    version = {"path": "selected", "version": "1.2.3"}
    monkeypatch.setattr(configuration, "probe_executable", lambda _, __, *, active: version)
    monkeypatch.setattr(configuration, "fetch_codex_model_catalog", lambda _, __, **kwargs: (None, "private details"))

    with pytest.raises(configuration.CodexCliConfigurationError, match="Não foi possível consultar os modelos") as error:
        configuration.cli_model_catalog(tmp_path, version)

    assert error.value.code == "catalog_unavailable"
    assert configuration.probe_executable(tmp_path, "selected", active="selected") == version
