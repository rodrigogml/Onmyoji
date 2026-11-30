"""Execução e recuperação do canal Web sobre o ledger e o escalonador comuns."""
from __future__ import annotations

import json
import threading

import pytest

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import _ExecutionOptions


class AppServer:
    process_epoch = "web-fixture"

    def __init__(self, gateway):
        self.gateway = gateway
        self.calls = []
        self.threads = 0
        self.turns = 0
        self.history = []
        self.withhold_start = False
        self.catalogue_unavailable = False
        self.before_completion = None

    def request_tracked(self, method, params, *, observer):
        observer({"method": method, "process_epoch": self.process_epoch, "rpc_id": str(self.turns + 1)})
        return self.request(method, params)

    def request(self, method, params, timeout=45):
        self.calls.append((method, params))
        if method == "model/list":
            if self.catalogue_unavailable:
                raise CodexProtocolError("Catálogo fora do ar.")
            if params.get("cursor") == "next-page":
                return {"data": [{"model": "no-effort", "supportedReasoningEfforts": []}], "nextCursor": None}
            return {"data": [
                {"model": "probe", "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]},
                {"model": "alternate", "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}],
                 "defaultReasoningEffort": "high"},
                {"model": "hidden-model", "hidden": True, "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]},
            ], "nextCursor": "next-page"}
        if method == "thread/start":
            self.threads += 1
            return {"thread": {"id": f"thread-{self.threads}"}}
        thread = params["threadId"]
        if method == "thread/resume":
            return {"thread": {"id": thread}}
        if method == "thread/read":
            return {"thread": {"id": thread, "turns": self.history}}
        assert method == "turn/start"
        self.turns += 1
        if self.withhold_start:
            raise CodexProtocolError("Confirmação de início perdida.", kind="uncertain")
        turn = f"turn-{self.turns}"
        event = {"process_epoch": self.process_epoch}
        context = {"threadId": thread, "turnId": turn}
        if self.before_completion is not None:
            self.before_completion(context, event)
        for phase, text in (("commentary", "Comentário privado"), ("final_answer", f"Resposta {self.turns}")):
            self.gateway._app_event("item/completed", {
                **context, "item": {"id": phase, "type": "agentMessage", "phase": phase, "text": text},
            }, event)
        self.gateway._app_event("turn/completed", {**context, "turn": {"id": turn, "status": "completed"}}, event)
        return {"turn": {"id": turn}}


@pytest.fixture
def web_gateway(tmp_path, monkeypatch):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    directory = root / "configs" / "daemon" / "services" / "telegram"
    directory.mkdir(parents=True)
    (root / "configs" / "onmyoji-system.toml").write_text(
        '[codex]\nexecutable="codex"\nmodel="probe"\nproject_directory=' + json.dumps(workspace.as_posix()) + "\n", encoding="utf-8"
    )
    (root / "configs" / "daemon" / "daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    (directory / "config.toml").write_text("schema_version=1\n[agent]\nturn_timeout_seconds=3\n", encoding="utf-8")
    NotificationConfiguration(root).configure({"telegram_receiver_enabled": False})
    gateway = Gateway(Settings.load(root, directory))
    app = AppServer(gateway)

    def reject_telegram(*_args, **_kwargs):
        pytest.fail("Um turno Web não pode resolver endereço, estado ou preferências do Telegram.")

    monkeypatch.setattr(gateway, "_app_client", lambda: app)
    monkeypatch.setattr(gateway, "_telegram_address", reject_telegram)
    monkeypatch.setattr(gateway, "_channel_state", reject_telegram)
    monkeypatch.setattr(gateway, "_conversation_settings", reject_telegram)
    monkeypatch.setattr(gateway, "_execution_preferences", reject_telegram)
    yield gateway, app
    gateway.stop_event.set()
    with gateway.workers_changed:
        gateway.workers_changed.notify_all()
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)
    gateway.deliveries._executor.shutdown(wait=True)
    gateway.database.close()


def wait_idle(gateway):
    with gateway.workers_changed:
        assert gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=3)


def test_web_resumes_same_thread_and_commits_only_final_outputs(web_gateway):
    gateway, app = web_gateway
    owner = "a" * 64
    first = gateway.store.web_create(owner)["id"]
    second = gateway.store.web_create(owner)["id"]
    assert gateway.api is None

    for conversation, token, text in ((first, "1" * 16, "Primeira"), (first, "2" * 16, "Segunda"), (second, "3" * 16, "Outra conversa")):
        gateway.store.web_submit(owner, conversation, token, text)
        gateway._wake_worker("web:" + conversation)
        wait_idle(gateway)
    receipt = gateway.store.web_submit(owner, first, "1" * 16, "Primeira")

    threads = [(method, params) for method, params in app.calls if method.startswith("thread/")]
    assert [method for method, _ in threads] == ["thread/start", "thread/resume", "thread/start"]
    assert threads[1][1]["threadId"] == "thread-1"
    assert threads[0][1]["serviceName"] == "onmyoji_web"
    assert all(params["dynamicTools"] == [] and gateway.identity in params["developerInstructions"] for _, params in threads)
    assert all("[TELEGRAM — CONTRATO DE CANAL]" not in params["developerInstructions"] for _, params in threads)
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [params["threadId"] for params in turns] == ["thread-1", "thread-1", "thread-2"]
    assert [params["input"] for params in turns] == [[{"type": "text", "text": text}] for text in ("Primeira", "Segunda", "Outra conversa")]
    assert len({params["clientUserMessageId"] for params in turns}) == 3
    assert gateway.database.execute("SELECT state FROM input_operations").fetchall() == [("accepted",)] * 3
    first_history = gateway.store.web_history(owner, first)["messages"]
    assert [(item["role"], item["text"], item["state"]) for item in first_history] == [
        ("user", "Primeira", "completed"), ("assistant", "Resposta 1", "completed"),
        ("user", "Segunda", "completed"), ("assistant", "Resposta 2", "completed"),
    ]
    assert receipt["id"] == first_history[0]["id"] and receipt["state"] == "completed"
    assert gateway.database.execute("SELECT 1 FROM gateway_deliveries").fetchall() == []


def test_web_recovers_terminal_output_without_a_second_start(web_gateway):
    gateway, app = web_gateway
    owner = "b" * 64
    conversation = gateway.store.web_create(owner)["id"]
    public = gateway.store.web_submit(owner, conversation, "a" * 16, "Trabalho de teste")
    internal = "web:" + conversation
    item = gateway.store.next_input(internal, 0)
    execution = gateway.store.reserve(internal, 0, item["id"], 3)
    gateway.store.bind(execution, app.process_epoch, "known-thread", "known-turn")
    operation = gateway.store.operation(item["id"], execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    gateway.store.recover()
    assert gateway.store.web_message(owner, conversation, public["id"])["state"] == "uncertain"

    app.history = [{"id": "known-turn", "status": "completed", "items": [
        {"type": "agentMessage", "phase": "final_answer", "id": "final", "text": "Resposta recuperada"},
        {"type": "agentMessage", "phase": "commentary", "text": "Comentário privado"},
    ]}]
    gateway._reconcile_conversation(internal)
    gateway._reconcile_conversation(internal)
    wait_idle(gateway)

    assert [method for method, _ in app.calls] == ["thread/read"]
    history = gateway.store.web_history(owner, conversation)["messages"]
    assert [(item["role"], item["text"]) for item in history] == [("user", "Trabalho de teste"), ("assistant", "Resposta recuperada")]
    assert gateway.store.web_message(owner, conversation, public["id"])["state"] == "completed"


def test_web_preserves_uncertain_start_without_replaying_input(web_gateway):
    gateway, app = web_gateway
    app.withhold_start = True
    owner = "c" * 64
    conversation = gateway.store.web_create(owner)["id"]
    text, token = "Solicitação com confirmação perdida", "b" * 16
    public = gateway.store.web_submit(owner, conversation, token, text)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    gateway.store.recover()
    repeated = gateway.store.web_submit(owner, conversation, token, text)
    gateway._wake_worker("web:" + conversation)
    wait_idle(gateway)

    assert repeated["id"] == public["id"]
    assert repeated["state"] == "uncertain" and repeated["failure_code"] == "outcome_unknown"
    assert [method for method, _ in app.calls] == ["thread/start", "turn/start"]
    assert gateway.database.execute("SELECT state FROM input_operations").fetchall() == [("uncertain",)]


def test_web_catalog_uses_all_visible_models_and_compatible_efforts(web_gateway):
    gateway, app = web_gateway
    service = _ExecutionOptions(gateway)
    options = service.public()
    assert options == {
        "editable": True, "available": True,
        "defaults": {"model": "probe", "reasoning_effort": "medium"},
        "models": [
            {"id": "probe", "reasoning_efforts": ("medium",), "default_reasoning_effort": "medium"},
            {"id": "alternate", "reasoning_efforts": ("low", "high"), "default_reasoning_effort": "high"},
            {"id": "no-effort", "reasoning_efforts": (), "default_reasoning_effort": ""},
        ],
    }
    assert app.calls == [("model/list", {"limit": 100, "includeHidden": False}),
                         ("model/list", {"limit": 100, "includeHidden": False, "cursor": "next-page"})]
    assert service.resolve_for(lambda resolve: resolve("alternate", None)) == ("alternate", "high")
    assert service.resolve_for(lambda resolve: resolve("no-effort", None)) == ("no-effort", "")
    for model, effort in (("alternate", "medium"), ("hidden-model", None), ("no-effort", "high")):
        with pytest.raises(WebConversationError) as unavailable:
            service.resolve_for(lambda resolve: resolve(model, effort))
        assert unavailable.value.code == "invalid_execution_preferences"
    assert len(app.calls) == 2


def test_web_catalogue_signals_loading_until_a_shared_refresh_finishes(web_gateway, monkeypatch):
    gateway, _ = web_gateway
    release = threading.Event()
    started = threading.Event()

    def catalogue(**_kwargs):
        started.set()
        if not release.wait(5):
            raise CodexProtocolError("O teste não liberou a consulta do catálogo.")
        return {"probe": (("medium",), "medium")}

    monkeypatch.setattr(gateway, "_execution_model_catalog", catalogue)
    monkeypatch.setattr("onmyoji_daemon.web_conversations.service._OPTIONS_WAIT", 0)
    service = _ExecutionOptions(gateway)
    try:
        first = service.public()
        assert started.wait(2)
        pending = service.refresh
        assert first["loading"] is True and first["available"] is False and first["models"] == []
        assert service.public() == first and service.refresh is pending
    finally:
        release.set()

    assert pending.wait(2)
    ready = service.public()
    assert ready["available"] is True and "loading" not in ready
    assert ready["models"] == [{"id": "probe", "reasoning_efforts": ("medium",), "default_reasoning_effort": "medium"}]


def test_web_uses_admitted_preferences_on_start_and_resume(web_gateway):
    gateway, app = web_gateway
    owner = "d" * 64
    conversation = gateway.store.web_create(owner, "Turnos com preferências")
    identifier = conversation["id"]
    service = _ExecutionOptions(gateway)

    def update(revision, **preferences):
        return service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
            owner, identifier, revision=revision, resolve_options=resolve, **preferences,
        ))

    def submit(token, text):
        return service.resolve_for(lambda resolve: gateway.store.web_submit(owner, identifier, token, text, resolve_options=resolve))

    first = update(conversation["revision"], model="alternate", reasoning_effort="low", show_activity=True)
    submit("1" * 16, "Preferência original")
    second = update(first["revision"], model="no-effort", reasoning_effort=None, show_activity=False)
    submit("2" * 16, "Modelo sem esforço")
    update(second["revision"], model=None, reasoning_effort=None)
    submit("3" * 16, "Padrão da instância")
    gateway._wake_worker("web:" + identifier)
    wait_idle(gateway)

    threads = [(method, params.get("model")) for method, params in app.calls if method.startswith("thread/")]
    assert threads == [("thread/start", "alternate"), ("thread/resume", "no-effort"), ("thread/resume", "probe")]
    turns = [params for method, params in app.calls if method == "turn/start"]
    assert [(turn["model"], turn.get("effort"), turn["summary"]) for turn in turns] == [
        ("alternate", "low", "concise"), ("no-effort", None, "none"), ("probe", "medium", "none"),
    ]
    assert "effort" not in turns[1]


def test_web_does_not_downgrade_saved_choices_when_catalogue_is_unavailable(web_gateway):
    gateway, app = web_gateway
    owner = "e" * 64
    conversation = gateway.store.web_create(owner, "Catálogo fora do ar")
    identifier = conversation["id"]
    service = _ExecutionOptions(gateway)
    message = service.resolve_for(lambda resolve: gateway.store.web_submit(owner, identifier, "1" * 16, "Sem override", resolve_options=resolve))
    assert not app.calls
    selected = service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, identifier, revision=conversation["revision"], model="alternate", resolve_options=resolve,
    ))
    app.catalogue_unavailable = True
    unavailable_service = _ExecutionOptions(gateway)
    assert unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
        owner, identifier, "1" * 16, "Sem override", resolve_options=resolve,
    )) == message  # Repetição previamente admitida não precisa de nova validação.
    assert len(app.calls) == 2
    with pytest.raises(WebConversationError) as unavailable:
        unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
            owner, identifier, "2" * 16, "Com override", resolve_options=resolve,
        ))
    assert unavailable.value.code == "execution_options_unavailable"
    options = unavailable_service.public()
    assert options["available"] is False and "loading" not in options
    assert len(gateway.store.web_history(owner, identifier)["messages"]) == 1
    restored = unavailable_service.resolve_for(lambda resolve: gateway.store.web_update_preferences(
        owner, identifier, revision=selected["revision"], model=None, reasoning_effort=None, resolve_options=resolve,
    ))
    assert restored["model"] is None and restored["reasoning_effort"] is None
    unavailable_service.resolve_for(lambda resolve: gateway.store.web_submit(
        owner, identifier, "3" * 16, "Padrão restaurado", resolve_options=resolve,
    ))
    assert len(app.calls) == 3


def test_web_activity_admits_only_correlated_public_items_while_running(web_gateway):
    gateway, app = web_gateway
    owner = "f" * 64
    conversation = gateway.store.web_create(owner, "Atividade autorizada")
    identifier = conversation["id"]
    gateway.store.web_update_preferences(owner, identifier, revision=conversation["revision"], show_activity=True)
    pending = gateway.store.web_submit(owner, identifier, "1" * 16, "Acompanhamento", resolve_options=lambda *_: ("probe", "medium"))
    observations = []

    def observe(context, event):
        def emit(item, *, epoch=event):
            gateway._app_event("item/completed", {**context, "item": item}, epoch)
            observations.append(gateway.store.web_message(owner, identifier, pending["id"]).get("activity"))

        emit({"id": "raw", "type": "reasoning", "content": ["Raciocínio interno"]})
        emit({"id": "tool", "type": "commandExecution", "text": "Saída da ferramenta"})
        emit({"id": "partial", "type": "agentMessage", "phase": "partial_answer", "text": "Parcial"})
        emit({"id": "stale", "type": "agentMessage", "phase": "commentary", "text": "Outro processo"},
             epoch={"process_epoch": "stale"})
        emit({"type": "agentMessage", "phase": "commentary", "text": "Sem identificador"})
        emit({"id": "comment", "type": "agentMessage", "phase": "commentary", "text": "Vou verificar o índice."})
        emit({"id": "summary", "type": "reasoning", "summary": ["Resumo público.", "x" * 4000], "content": ["Raciocínio interno"]})

    app.before_completion = observe
    gateway._wake_worker("web:" + identifier)
    wait_idle(gateway)
    assert observations[:5] == [None] * 5
    assert observations[5]["kind"] == "commentary" and observations[5]["text"] == "Vou verificar o índice."
    assert observations[6]["kind"] == "reasoning_summary"
    assert len(observations[6]["text"]) == 4000 and observations[6]["text"].startswith("Resumo público.\n")
    assert "Raciocínio interno" not in observations[6]["text"]
    assert "activity" not in gateway.store.web_message(owner, identifier, pending["id"])
