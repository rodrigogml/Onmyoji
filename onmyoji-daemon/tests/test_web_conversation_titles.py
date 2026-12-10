"""Exercita a execução isolada e a validação do título gerado pelo Codex."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.web_conversations import titles


@pytest.mark.parametrize(("catalogue", "expected"), [
    ({}, None),
    ({"fixture-mini": (("medium", "low"), "medium", []),
      "fixture-nano": (("medium", "minimal"), "medium", [])}, ("fixture-nano", "minimal")),
    ({"fixture-other": (("none",), "none", []),
      "fixture-mini": ((), "", [])}, ("fixture-mini", "")),
    ({"gpt-6.2-sol": (("low", "medium"), "medium", []),
      "gpt-6.2-astra": (("low", "medium"), "medium", []),
      "gpt-6-luna": (("medium", "low"), "medium", []),
      "gpt-5.6-luna": (("low", "medium"), "medium", [])}, ("gpt-5.6-luna", "low")),
    ({"other": (("high",), "high", []),
      "fixture-z": (("low", "high"), "high", []),
      "fixture-a": (("low", "high"), "high", [])}, ("fixture-a", "low")),
])
def test_title_model_prefers_light_family_and_lowest_supported_effort(catalogue, expected):
    assert titles._title_model(catalogue) == expected


@pytest.mark.parametrize(("value", "status", "expected"), [
    ('{"title":"  Revisão   de cobranças "}', 0, "Revisão de cobranças"),
    ('{"title":"#BIS — Conta de R$ 147,44"}', 0, "#BIS — Conta de R$ 147,44"),
    ('{"title":"**Fatura Claro** com vencimento hoje"}', 0, None),
    ('{"title":"Fatura _Claro_"}', 0, None),
    ('{"title":"# Fatura Claro"}', 0, None),
    ('{"title":"- Fatura Claro"}', 0, None),
    ('{"title":"Fatura [Claro](https://example.test)"}', 0, None),
    ('{"title":"`Fatura Claro`"}', 0, None),
    ('{"title":"<b>Fatura Claro</b>"}', 0, None),
    ('{"title":"Chamado"}', 1, None),
    ('{"title":"Linha 1\\nLinha 2"}', 0, None),
    (json.dumps({"title": "a" * (titles.MAX_AUTO_TITLE + 1)}), 0, None),
    ('{"title":"Exemplo","extra":"inválido"}', 0, None),
    ('{"title": null}', 0, None),
    ("JSON inválido", 0, None),
])
def test_title_uses_ephemeral_cli_with_same_codex_home(tmp_path, monkeypatch, value, status, expected):
    (tmp_path / "tmp/web-ui").mkdir(parents=True)
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text('[codex]\nexecutable="codex-fixture"\nproject_directory="."\n', encoding="utf-8")
    text = "Finanças " * 1_000
    workspace = None

    def run(command, *, cwd, env, input, **kwargs):
        nonlocal workspace
        workspace = cwd
        assert cwd.parent == tmp_path / "tmp/web-ui"
        assert env["CODEX_HOME"] == str(codex_home(tmp_path))
        assert "--ephemeral" in command and "--ignore-user-config" in command
        assert "read-only" in command and 'approval_policy="never"' in command
        assert 'model_reasoning_effort="low"' in command and "fixture-mini" in command
        assert json.loads(input) == {"mensagem": text[:titles._MAX_PROMPT]}
        assert command[-1] == "-" and all(text not in item for item in command)
        schema = Path(command[command.index("--output-schema") + 1])
        assert json.loads(schema.read_text(encoding="utf-8"))["required"] == ["title"]
        assert kwargs["timeout"] == titles._TITLE_TIMEOUT
        output = Path(command[command.index("--output-last-message") + 1])
        output.write_text(value, encoding="utf-8")
        return SimpleNamespace(returncode=status)

    monkeypatch.setattr(titles.subprocess, "run", run)
    assert titles.generate_title(tmp_path, text, "fixture-mini", "low") == expected
    assert workspace is not None and not workspace.exists()
