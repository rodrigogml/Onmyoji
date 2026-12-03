"""Catálogo real do workspace e referências explícitas no turno Web."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.skills import selected_skill_inputs, web_skill_catalog


class SkillClient:
    def __init__(self, workspace):
        self.workspace = workspace
        self.process_epoch = "processo-original"
        self.discovered = []
        self.extra_rows = []
        self.error = None
        self.calls = []

    def running(self):
        return True

    def request(self, method, params, *, timeout, process_epoch):
        assert method == "skills/list"
        assert params == {"cwds": [str(self.workspace)], "forceReload": True}
        assert process_epoch == self.process_epoch and timeout > 0
        self.calls.append(method)
        if self.error is not None:
            raise self.error
        return {"data": [{"cwd": str(self.workspace), "skills": self.discovered}, *self.extra_rows]}


@pytest.fixture
def skills(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = SkillClient(workspace)
    gateway = SimpleNamespace(settings=SimpleNamespace(project=workspace, executable="codex", app_server_enabled=True),
                              stop_event=threading.Event(), app_server=client, _app_client=lambda: client)
    return gateway, client, web_skill_catalog(gateway)


def skill_file(root, name, *, scope="repo", enabled=True):
    path = root / name.replace(":", "--") / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: fixture\n---\nInstruções da skill", encoding="utf-8")
    return {"name": name, "description": "Descrição curta", "path": str(path), "scope": scope, "enabled": enabled}


def test_catalogue_uses_configured_cwd_and_lists_enabled_local_and_plugin_files(skills, tmp_path):
    gateway, client, catalogue = skills
    own = skill_file(client.workspace / ".agents" / "skills", "revisao")
    installed = skill_file(tmp_path / "plugins" / "repo", "plugin:diagnostico", scope="user")
    installed["interface"] = {"displayName": "Diagnóstico", "iconSmall": str(tmp_path / "private.png")}
    disabled = skill_file(tmp_path / "system", "inativa", scope="system", enabled=False)
    other = skill_file(tmp_path / "another", "outro")
    client.discovered = [own, installed, disabled, {**own, "path": "relative/SKILL.md", "name": "relativa"}]
    client.extra_rows = [{"cwd": str(tmp_path / "another"), "skills": [other]}]
    payload = catalogue.public()
    assert payload["available"] and [item["name"] for item in payload["items"]] == ["plugin:diagnostico", "revisao"]
    assert payload["items"][0]["title"] == "Diagnóstico" and payload["items"][0]["scope"] == "user"
    assert str(tmp_path) not in json.dumps(payload)
    assert web_skill_catalog(gateway).public() == payload and client.calls == ["skills/list"]
    client.process_epoch = "processo-novo"
    assert catalogue.public() == payload and client.calls == ["skills/list", "skills/list"]


def test_typed_names_resolve_only_unique_unescaped_names_outside_code(skills, tmp_path):
    gateway, client, catalogue = skills
    matching = skill_file(client.workspace, "revisao")
    duplicate_1 = skill_file(client.workspace, "ambigua")
    duplicate_2 = skill_file(tmp_path / "user", "ambigua", scope="user")
    literal = skill_file(client.workspace, "exemplo")
    client.discovered = [matching, duplicate_1, duplicate_2, literal]
    text = 'Use $revisao: agora. $ambigua $PATH `$exemplo` \\$exemplo "$exemplo" arquivos/$exemplo $exemplo.txt\n~~~\n$exemplo\n~~~'
    snapshot = catalogue.prepare(text, None)()
    assert [item["name"] for item in snapshot] == ["revisao"]
    result = selected_skill_inputs(gateway, client, text, {"web_skills": snapshot})
    assert result == (text, [{"type": "skill", "name": "revisao", "path": matching["path"]}])


def test_explicit_selection_revalidates_digest_and_enabled_state_at_dispatch(skills):
    gateway, client, catalogue = skills
    first = skill_file(client.workspace, "revisao")
    second = skill_file(client.workspace, "manual")
    client.discovered = [first, second]
    ids = {skill["name"]: skill["id"] for skill in catalogue.public()["items"]}
    text = "Verifique o relatório $manual"
    snapshot = catalogue.prepare(text, [ids["revisao"]])()
    assert [item["name"] for item in snapshot] == ["revisao", "manual"]
    request_text, inputs = selected_skill_inputs(gateway, client, text, {"web_skills": snapshot})
    assert request_text == "$revisao Verifique o relatório $manual"
    assert [(entry["type"], entry["path"]) for entry in inputs] == [("skill", first["path"]), ("skill", second["path"])]
    first["enabled"] = False
    with pytest.raises(CodexProtocolError, match="mudou") as disabled:
        selected_skill_inputs(gateway, client, text, {"web_skills": snapshot})
    assert disabled.value.kind == "not_sent"
    first["enabled"] = True
    Path(first["path"]).write_text("Instruções substituídas", encoding="utf-8")
    with pytest.raises(CodexProtocolError, match="mudou"):
        selected_skill_inputs(gateway, client, text, {"web_skills": snapshot})


def test_older_executable_preserves_literals_and_rejects_explicit_ids_without_catalogue(skills):
    gateway, client, catalogue = skills
    client.error = CodexProtocolError("Detalhe privado", kind="rejected", rpc_code=-32601)
    assert catalogue.public() == {"available": False, "items": []}
    text = "Use $revisao com $PATH"
    deferred = catalogue.prepare(text, None)()
    assert selected_skill_inputs(gateway, client, text, {"web_skills": deferred}) == (text, [])
    with pytest.raises(WebConversationError) as unavailable:
        catalogue.prepare(text, ["a" * 64])()
    assert unavailable.value.code == "skills_unavailable"
    with pytest.raises(WebConversationError) as invalid:
        catalogue.prepare(text, [str(client.workspace / "SKILL.md")])
    assert invalid.value.code == "invalid_skills"


def test_deferred_manual_name_resolves_on_first_available_turn(skills):
    gateway, client, catalogue = skills
    client.error = CodexProtocolError("Inicializando")
    text = "$revisao + $desconhecida"
    snapshot = catalogue.prepare(text, None)()
    skill = skill_file(client.workspace, "revisao")
    client.error = None
    client.discovered = [skill]
    assert selected_skill_inputs(gateway, client, text, {"web_skills": snapshot}) == (
        text, [{"type": "skill", "name": "revisao", "path": skill["path"]}],
    )
