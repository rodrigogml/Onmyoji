"""Metas nativas com destinatário independente do participante atual do chat."""
from __future__ import annotations

import json

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.web_conversations.goals import WebConversationGoals, goal_binding
from onmyoji_daemon.web_conversations.repository import WebConversationError

from .test_specialist_catalog import _package
from .test_specialist_gateway import OWNER, participants
from .test_web_gateway_execution import wait_idle, web_gateway


class NativeGoals:
    def __init__(self, gateway, app, chat):
        self.gateway, self.app, self.chat = gateway, app, chat
        self.service = WebConversationGoals(gateway)
        self.ordinary, app.request = app.request, self.request
        self.goals, self.activations, self.history = {}, [], []
        self.inject_error = self.start_error = None
        self.before_reply = None

    def request(self, method, params, **kwargs):
        thread = params.get("threadId")
        if method == "experimentalFeature/list":
            return {"data": [{"name": "goals", "enabled": True}]}
        if method == "thread/unsubscribe":
            return {"status": "notLoaded"}
        if method == "thread/inject_items" and thread in self.goals:
            self.history.append([json.loads(item["content"][0]["text"]) for item in params["items"]])
            if self.inject_error:
                raise CodexProtocolError("Falha de sincronização", kind=self.inject_error)
        if method == "thread/goal/get":
            return {"goal": self.goals.get(thread)}
        if method == "thread/goal/clear":
            self.goals.pop(thread)
            return {}
        if method != "thread/goal/set":
            return self.ordinary(method, params)
        if self.start_error and params.get("status") == "active":
            raise CodexProtocolError("Ativação rejeitada", kind=self.start_error)
        goal = self.goals.setdefault(thread, {"threadId": thread, "tokensUsed": 0})
        goal.update({key: params[key] for key in ("objective", "status") if key in params})
        if goal["status"] != "active":
            return {"goal": goal.copy()}
        self.activations.append(thread)
        event = {"process_epoch": self.app.process_epoch}

        def emit(method, **params):
            self.gateway._app_event(method, {"threadId": thread, **params}, event)

        emit("thread/goal/updated", goal=goal.copy())
        for index in range(2):
            turn = f"native-{len(self.activations)}-{index}"
            emit("turn/started", turn={"id": turn})
            if self.before_reply and index == 0:
                self.before_reply()
            emit("item/completed", turnId=turn, item={"id": "answer-" + turn, "type": "agentMessage",
                                                     "phase": "final_answer", "text": f"Resposta {turn}"})
            emit("turn/completed", turn={"id": turn, "status": "completed"})
            goal["tokensUsed"] += 10
        goal["status"] = "paused"
        emit("thread/goal/updated", goal=goal.copy())
        return {"goal": goal.copy()}

    def read(self):
        return self.service.public(OWNER, self.chat)

    def submit(self, action, **fields):
        goal = self.read()["goal"]
        if goal:
            fields.update(expected_revision=goal["revision"], confirm=True)
        if action == "set":
            fields.setdefault("objective", "Revisar o material")
        result = self.service.submit(OWNER, self.chat, {"action": action, **fields}, resolve_options=None)
        if result["pending"]:
            wait_idle(self.gateway)
            return self.read()
        return result


@pytest.fixture
def goals(participants):
    gateway, app, _, chat, _ = participants
    return NativeGoals(gateway, app, chat)


ALPHA = {"specialist_id": "alpha", "work_id": "review"}


@pytest.mark.parametrize("legacy", [False, True])
def test_paused_goal_keeps_owner_and_only_receives_missing_dialogue(participants, goals, legacy):
    gateway, app, catalog, chat, post = participants
    post(text="Introdução")
    first = goals.submit("set", **({} if legacy else ALPHA))["goal"]
    assert first["tokens_used"] == 20 and first["status"] == "paused"
    if legacy:
        # Antes da migração o único vínculo era a thread corrente do chat.
        with gateway.store.web._write():
            gateway.database.execute("UPDATE web_specialist_sessions SET goal_owner=NULL WHERE gateway_id=?", ("web:" + chat,))
    else:
        assert first["specialist"] == catalog.resolve("alpha", "review").metadata()
        assert "threadId" not in first
        assert "PERSONALIDADE_PRIVADA" not in [p for m, p in app.calls if m == "thread/start"][-1]["developerInstructions"]
    original, = goals.activations
    post("beta", text="Pedido à Beta")
    assert gateway.store.web._thread("web:" + chat) != original
    goals.service = WebConversationGoals(gateway)
    assert goals.read()["goal"] == first
    edited = goals.submit("edit", objective="Revisar o texto e as tabelas")["goal"]
    assert edited.get("specialist") == first.get("specialist") and edited["status"] == "paused"
    assert goals.submit("resume")["goal"]["tokens_used"] == 40
    assert goals.activations == [original, original]
    added, = goals.history
    assert [item["text"] for item in added] == ["Pedido à Beta", "Resposta 2"]
    assert added[1]["author"]["specialist_id"] == "beta"
    messages = gateway.store.web_history(OWNER, chat)["messages"]
    assert all(item.get("specialist") == first.get("specialist") for item in messages[-4:])
    assert goals.submit("resume")["goal"]["tokens_used"] == 60
    assert len(goals.history) == 1
    post("beta")
    assert goals.submit("clear")["goal"] is None
    assert not goals.goals and goals.read()["goal"] is None


@pytest.mark.parametrize("fields", [{}, {"work_id": None}], ids=["omitted", "null"])
def test_goal_without_work_keeps_specialist_after_explicit_work_in_same_chat(participants, goals, fields):
    gateway, app, catalog, chat, post = participants
    first = goals.submit("set", specialist_id="alpha", **fields)["goal"]
    specialist = first["specialist"]
    assert specialist["specialist_id"] == "alpha" and specialist["work_id"] is None
    general = catalog.resolve("alpha", None)
    review = catalog.resolve("alpha", "review")
    assert specialist == general.metadata()
    original, = goals.activations
    post("alpha", text="Executar a revisão específica")
    assert gateway.store.web._thread("web:" + chat) != original
    assert goals.read()["goal"] == first
    resumed = goals.submit("resume")["goal"]
    assert resumed["specialist"] == specialist and resumed["tokens_used"] == 40
    assert goals.activations == [original, original]
    history = gateway.store.web_history(OWNER, chat)["messages"]
    replies = [item["specialist"] for item in history if item["role"] == "assistant"]
    assert replies == [specialist, specialist, review.metadata(), specialist, specialist]
    calls = [params["developerInstructions"] for method, params in app.calls if method in ("thread/start", "thread/resume")]
    assert [general.instructions in instructions for instructions in calls] == [True, False, True]
    assert [review.instructions in instructions for instructions in calls] == [False, True, False]


def test_project_goal_keeps_local_origin_and_requires_recreation_on_change(participants):
    gateway, app, catalog, _, _ = participants
    package = _package(gateway.settings.project / "team" / "alpha")
    project = gateway.store.projects.create(OWNER, "Equipe", specialists_folder="team")
    chat = gateway.store.web_create(OWNER, project_id=project["id"])["id"]
    goals = NativeGoals(gateway, app, chat)
    selection = {**ALPHA, "specialist_project_id": project["id"]}
    with pytest.raises(WebConversationError) as mismatch:
        goals.submit("set", **{**selection, "specialist_project_id": "x" * 16})
    assert mismatch.value.code == "specialist_unavailable"
    previous = goals.submit("set", **selection)["goal"]
    specialist = previous["specialist"]
    assert specialist["specialist_project_id"] == project["id"]
    assert specialist != catalog.resolve("alpha", "review").metadata()
    assert goals.submit("resume")["goal"]["specialist"] == specialist
    (package / "ref.md").write_text("Mudou", encoding="utf-8")
    changed = goals.submit("resume")
    assert changed["error"]["code"] == "goal_specialist_changed"
    assert changed["goal"]["specialist"] == specialist
    assert goals.submit("set", **selection)["goal"]["specialist"]["revision"] != specialist["revision"]


def test_queued_request_preceding_goal_reply_is_included_once(participants, goals):
    gateway, app, _, chat, post = participants
    goals.before_reply = lambda: post("beta", text="Pergunta durante a meta", dispatch=False)
    goals.submit("set", **ALPHA)
    goals.before_reply = None
    assert app.turns == 1
    goals.submit("resume")
    added, = goals.history
    assert [item["text"] for item in added] == ["Pergunta durante a meta", "Resposta 1"]


@pytest.mark.parametrize("kind", ["rejected", "uncertain"])
def test_specialist_change_requires_explicit_replacement_and_preserves_old_on_failure(participants, goals, tmp_path, kind):
    gateway, app, catalog, chat, post = participants
    previous = goals.submit("set", **ALPHA)["goal"]
    post("beta")
    (tmp_path / "catalog/alpha/ref.md").write_text("Revisão atualizada", encoding="utf-8")
    changed = goals.submit("resume")
    assert changed["error"]["code"] == "goal_specialist_changed"
    assert changed["goal"] == previous and len(goals.activations) == 1
    goals.start_error = kind
    assert goals.submit("set", **ALPHA)["goal"] == previous
    goals.start_error = None
    updated = goals.submit("set", **ALPHA)["goal"]
    assert updated["specialist"] == catalog.resolve("alpha", "review").metadata()
    assert updated["specialist"] != previous["specialist"]
    assert len(goals.goals) == 1 and len(set(goals.activations)) == 2
    assert list(goals.goals) == goals.activations[-1:]


def test_changed_history_boundary_blocks_resume_but_not_clear(participants, goals):
    gateway, _, _, chat, post = participants
    previous = goals.submit("set", **ALPHA)["goal"]
    post("beta")
    with gateway.store.web._write():
        gateway.database.execute("UPDATE web_specialist_sessions SET context_floor=1 WHERE gateway_id=?", ("web:" + chat,))
    changed = goals.submit("resume")
    assert changed["error"]["code"] == "goal_specialist_changed"
    assert changed["goal"] == previous and not goals.history
    assert goals.submit("clear")["goal"] is None
    assert gateway.database.execute("SELECT context_floor FROM web_specialist_sessions WHERE gateway_id=?",
                                    ("web:" + chat,)).fetchone() == (1,)


@pytest.mark.parametrize("kind", ["not_sent", "uncertain"])
def test_goal_sync_only_retries_when_delivery_is_known_to_have_failed(participants, goals, kind):
    gateway, _, _, chat, post = participants
    previous = goals.submit("set", **ALPHA)["goal"]
    post("beta")
    goals.inject_error = kind
    assert goals.submit("resume")["goal"] == previous
    assert len(goals.activations) == 1
    binding = goal_binding(gateway.store.web, "web:" + chat, 0)
    assert bool(binding.get("syncing")) == (kind == "uncertain")
    goals.inject_error = None
    if kind == "uncertain":
        with pytest.raises(WebConversationError) as error:
            goals.submit("resume")
        assert error.value.code == "goal_specialist_changed" and len(goals.history) == 1
        assert goals.submit("clear")["goal"] is None
    else:
        assert goals.submit("resume")["goal"]["tokens_used"] == 40
        assert goals.history[0] == goals.history[1]


def test_specialist_only_allowed_on_set_and_deleted_package_does_not_prevent_clear(participants, goals, tmp_path):
    for action, fields in (
        ("resume", ALPHA), ("resume", {"specialist_id": "alpha"}), ("edit", {"specialist_id": "alpha", "objective": "Novo"}),
        ("set", {"work_id": "review"}), ("set", {"work_id": None}), ("set", {"specialist_id": None}),
        ("set", {"specialist_id": " "}), ("set", {"specialist_id": "alpha", "work_id": ""}),
        ("set", {"specialist_id": "alpha", "work_id": False}),
    ):
        with pytest.raises(WebConversationError) as error:
            goals.submit(action, **fields)
        assert error.value.code == "invalid_request"
    previous = goals.submit("set", **ALPHA)["goal"]
    (tmp_path / "catalog/alpha/specialist.toml").unlink()
    changed = goals.submit("resume")
    assert changed["error"]["code"] == "goal_specialist_changed" and changed["goal"] == previous
    assert goals.submit("clear")["goal"] is None
    with pytest.raises(WebConversationError) as error:
        goals.submit("set", **ALPHA)
    assert error.value.code == "specialist_unavailable"
