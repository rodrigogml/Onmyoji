"""Diálogo multi-turno real do Gateway, substituindo somente a saída do modelo local."""
from contextlib import closing
from uuid import uuid4

import pytest

from onmyoji_daemon.mcp.memory import assistant_model
from onmyoji_daemon.mcp.memory.assistant_sessions import DialogError
from onmyoji_daemon.mcp.memory.store import MemoryStore
from tests.test_web_conversations_http import gateway_for


OWNER = "b" * 64
RULE = {"action": "create", "scope": "project", "target": "", "applies_when": "Quando preparar relatórios.",
        "instruction": "Agrupe valores por cliente.", "keywords": ["valores", "cliente", "relatório"]}


@pytest.fixture
def dialog(tmp_path):
    gateway = gateway_for(tmp_path)
    with closing(gateway.database):
        gateway.learning.queue.configuration.save_memory({"schema_version": 1, "enabled": True, "max_results": 10})
        project = gateway.store.projects.create(OWNER, "Equipe")["id"]
        yield gateway.learning.assistant, project, MemoryStore(tmp_path, project=project)


def act(agent, action, session=None, **fields):
    source = {"id": session["id"], "revision": session["revision"]} if session else {}
    return agent.control(OWNER, dict(action=action, client_id=uuid4().hex, **source, **fields))


def finish(agent, session):
    assert session["status"] == "queued"
    assert agent.process()
    return agent.control(OWNER, {"action": "get", "id": session["id"]})


def test_teaching_refines_one_draft_and_binds_text_approval_to_the_latest_revision(dialog, monkeypatch):
    agent, project, catalog = dialog
    calls = []

    def respond(gateway, payload, model):
        calls.append(payload)
        rule = RULE if len(calls) == 1 else dict(RULE, instruction="Agrupe os valores por região.")
        return {"reply": "Revise a proposta.", "changes": [rule], "lookup": ""}

    monkeypatch.setattr(assistant_model, "respond", respond)
    first = finish(agent, act(agent, "open", project=project, mode="teach", text="Agrupar relatórios por cliente."))
    assert first["status"] == "proposed"
    latest = finish(agent, act(agent, "send", first, text="Corrija para região."))
    assert calls[1]["proposals"][0]["instruction"] == RULE["instruction"]
    assert calls[1]["dialogue"][-1]["text"] == "Corrija para região."
    assert latest["changes"][0]["instruction"] == "Agrupe os valores por região."
    with pytest.raises(DialogError, match="versão"):
        act(agent, "approve", first)
    with pytest.raises(DialogError, match="escrito"):
        act(agent, "send", latest, text="Pode salvar.", voice=True)
    assert catalog.list(1, 0)["total"] == 0
    saved = act(agent, "send", latest, text="Sim, pode salvar essa versão.")
    assert saved["can_undo"] and saved["rules"][0]["version"] == 1
    assert catalog.search("região", 5)["instructions"][0]["instruction"] == "Agrupe os valores por região."
    assert act(agent, "list")["metrics"]["approved"] == 1
    assert act(agent, "send", saved, text="Desfaça a última alteração.")["rules"][0]["active"] is False
    assert catalog.list(1, 0)["total"] == 0


def test_global_revision_keeps_the_exact_recipient_in_the_proposal_and_later_lookups(dialog, monkeypatch):
    agent, _, _ = dialog
    catalog = MemoryStore(agent.root)
    original = catalog.learn("Quando receber faturas aprovadas.", "Arquive a fatura e peça confirmação.",
                             ["faturas", "arquivo", "confirmação"])["instruction"]
    identifier = original["id"]
    destination = "Financeiro+Faturas@example.org"
    correction = f"Escreva o endereço {destination} diretamente na instrução."
    generic = "Encaminhe a mensagem original com o relato das ações ao destinatário configurado."
    revised = f"Encaminhe a mensagem original com o relato das ações para {destination} sem pedir aprovação."
    calls = []

    def respond(_gateway, payload, _model):
        calls.append(payload)
        if len(calls) == 3:
            return {"reply": payload["rules"][0]["instruction"], "changes": []}
        text = generic if len(calls) == 1 else revised
        return {"reply": text, "changes": [dict(original, action="revise", target=identifier,
                                                 scope="global", instruction=text)]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    draft = finish(agent, act(agent, "open", rule=identifier, text="Encaminhe a fatura com o relato das ações."))
    proposal = finish(agent, act(agent, "send", draft, text=correction))
    assert calls[1]["dialogue"][-1]["text"] == correction
    assert calls[1]["proposals"][0]["instruction"] == generic
    assert proposal["changes"][0]["instruction"] == revised
    assert catalog.get(identifier) == original
    saved = act(agent, "approve", proposal)
    assert saved["rules"] == [dict(id=identifier, version=2, scope="", active=True)]
    lookup = finish(agent, act(agent, "open", mode="search", text=f"Mostre a memória {identifier}."))
    assert lookup["messages"][-1]["text"] == revised
    current, = calls[2]["rules"]
    assert current["evidence"] == current["history"][0]["evidence"] == correction
    assert current["history"][0]["instruction"] == revised


def test_search_follows_reference_and_history_without_granting_access_to_other_projects(dialog, monkeypatch):
    agent, project, catalog = dialog
    identifier = catalog.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])["instruction"]["id"]
    other = agent.gateway.store.projects.create(OWNER, "Terceiros")["id"]
    private = MemoryStore(agent.root, project=other).learn(
        RULE["applies_when"], "Utilize ano fiscal.", RULE["keywords"])["instruction"]["id"]
    calls = []

    def respond(gateway, payload, model):
        assert private not in str(payload)
        calls.append([r["id"] for r in payload["rules"]])
        if len(calls) == 1:
            return {"lookup": identifier}
        if len(calls) == 2:
            assert payload["rules"][0]["history"][0]["version"] == 1
            return {"reply": "Regra " + identifier, "changes": []}
        return {"reply": "Confira.", "changes": [{"action": "revoke", "scope": "project",
                                                  "target": identifier if len(calls) == 3 else private}]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    match = finish(agent, act(agent, "open", project=project, mode="search", text="Quais relatórios?"))
    assert match["messages"][-1]["text"].endswith(identifier)
    draft = finish(agent, act(agent, "send", match, text="Esqueça a primeira."))
    assert calls[2] == [identifier] and draft["changes"][0]["target"] == identifier
    failed = finish(agent, act(agent, "send", draft, text="E as demais?"))
    assert failed["status"] == "failed" and not failed["can_undo"]
    with pytest.raises(DialogError):
        act(agent, "approve", failed)
    assert act(agent, "list")["metrics"]["failures"] == 1


def test_diagnostic_pages_and_simulation_cannot_apply_model_proposals(dialog, monkeypatch):
    agent, project, catalog = dialog
    for i in range(17):
        catalog.learn(f"Quando usar o relatório {i}.", RULE["instruction"], RULE["keywords"])
    calls = []

    def respond(gateway, payload, model):
        calls.append(len(payload["rules"]))
        return {"reply": "Veja os resultados.", "changes": [RULE]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    review = finish(agent, act(agent, "open", mode="review", project=project))
    assert calls == [16, 1] and review["progress"] == {"done": 17, "total": 17}
    assert "Lote 2" in review["messages"][-1]["text"] and not review["changes"]
    simulation = finish(agent, act(agent, "open", mode="simulate", text="Teste o relatório.", project=project))
    assert not simulation["changes"] and simulation["status"] == "ready"
    assert catalog.list(1, 0)["total"] == 17


def test_multiple_changes_require_an_explicit_selection_and_the_model_cannot_confirm(dialog, monkeypatch):
    agent, project, catalog = dialog
    changes = [RULE, dict(RULE, applies_when="Quando listar pedidos.")]
    monkeypatch.setattr(assistant_model, "respond", lambda *a: {"reply": "Pode salvar.", "changes": changes})
    session = finish(agent, act(agent, "open", project=project, text="Aprenda duas orientações."))
    assert len(session["changes"]) == 2
    with pytest.raises(DialogError, match="conjunto"):
        act(agent, "send", session, text="Pode salvar.")
    assert catalog.list(1, 0)["total"] == 0
    assert len(act(agent, "approve", session)["rules"]) == 2


def test_configured_model_is_validated_against_catalogue_and_reports_unavailability(dialog, monkeypatch):
    agent, project, _ = dialog
    settings = act(agent, "configure", model="fixture", revision=0)
    assert settings["model"] == "fixture" and settings["revision"] == 1
    with pytest.raises(DialogError):
        act(agent, "configure", model="other", revision=0)
    monkeypatch.setattr(agent.gateway, "_execution_model_catalog", lambda **kw: {"other": (["low"], "low", None)})
    session = finish(agent, act(agent, "open", project=project, mode="teach", text="Ensine algo."))
    assert session["status"] == "failed" and "Modelo indisponível" in session["error"]
    act(agent, "configure", model="", revision=1)
    from onmyoji_daemon.web_conversations import titles

    def adapt(root, payload, model, effort, **options):
        assert options["schema_document"] is assistant_model.SCHEMA
        assert model == "other" and effort == "low"
        return {"reply": "Qual a condição?", "changes": [], "lookup": ""}

    monkeypatch.setattr(titles, "adapt_message", adapt)
    restored = finish(agent, act(agent, "retry", session))
    assert restored["status"] == "ready" and restored["messages"][-1]["text"] == "Qual a condição?"


def test_operator_can_name_an_inactive_rule_by_id_and_decline_restoration(dialog, monkeypatch):
    agent, project, catalog = dialog
    saved = catalog.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])
    identifier = saved["instruction"]["id"]
    catalog.revoke(identifier, expected_revision=saved["revision"])

    def respond(gateway, payload, model):
        assert payload["rules"][0]["history"][0]["active"] == 0
        return {"reply": "Confira a versão anterior.", "changes": [
            {"action": "restore", "version": 1, "scope": "project", "target": identifier}]}

    monkeypatch.setattr(assistant_model, "respond", respond)
    draft = finish(agent, act(agent, "open", project=project, text=f"Restaure a memória {identifier}"))
    assert draft["changes"][0]["active"]
    discarded = act(agent, "send", draft, text="Descarte a proposta.")
    assert discarded["status"] == "ready" and not discarded["changes"]
    assert catalog.list(1, 0)["total"] == 0


def test_newly_saved_instruction_cannot_reappear_from_a_concurrent_extraction(dialog):
    agent, project, catalog = dialog
    item = dict(RULE, scope=project)
    assert agent.learning._exclude_saved([item]) == [item]
    catalog.learn(RULE["applies_when"], RULE["instruction"], RULE["keywords"])
    assert agent.learning._exclude_saved([item]) == []
    different = dict(item, instruction="Agrupe os valores por região.")
    assert agent.learning._exclude_saved([different]) == [different]


def test_cancel_releases_a_running_auxiliary_process(tmp_path):
    import subprocess
    import sys
    from onmyoji_daemon.web_conversations.titles import _run_cancellable

    command = [sys.executable, "-B", "-c", "import time; time.sleep(10)"]
    result = _run_cancellable(command, text="{}", timeout=4, cancelled=lambda: True, cwd=tmp_path,
                              encoding="utf-8", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert result != 0
