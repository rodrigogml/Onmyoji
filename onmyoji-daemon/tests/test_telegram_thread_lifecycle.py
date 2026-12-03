"""Mudanças do vínculo Codex de um endereço Telegram autorizado."""
from __future__ import annotations

from copy import deepcopy
import threading
import time

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.telegram import AppServerTurn, Gateway, GatewayPersistenceError, Settings


class Telegram:
    def __init__(self):
        self.sent = []
        self.acks = []

    def send(self, chat, text, **values):
        self.sent.append((chat, text, values))
        return {"message_id": len(self.sent) + 100}

    def answer_callback(self, identifier):
        self.acks.append(identifier)

    def call(self, method, params):
        pytest.fail(f"A operação de contexto tentou chamar a API Telegram {method}.")

    def delete(self, _chat, _message):
        pytest.fail("A operação de contexto tentou apagar uma mensagem nativa no Telegram.")


class AppServer:
    def __init__(self, home):
        self.home = home
        self.threads = {}
        self.calls = []
        self.offline = False
        self.lose_next_answer = False
        self.refuse_next_action = False

    def request(self, method, params, *, timeout):
        thread = params["threadId"]
        self.calls.append((method, thread))
        if self.offline:
            raise CodexProtocolError("Transporte indisponível.", kind="not_sent")
        if thread not in self.threads:
            raise CodexProtocolError(f"thread not loaded: {thread}", kind="rejected", rpc_code=-32600)
        folder, status = self.threads[thread]
        if method == "thread/read":
            return {"thread": {"id": thread, "path": str(self.home / folder / "thread.jsonl"), "status": {"type": status}}}
        if self.refuse_next_action:
            self.refuse_next_action = False
            raise CodexProtocolError("Método indisponível.", kind="rejected", rpc_code=-32601)
        if method == "thread/delete":
            del self.threads[thread]
        elif method == "thread/archive":
            self.threads[thread] = ("archived_sessions", "notLoaded")
        else:
            assert method == "thread/unarchive"
            self.threads[thread] = ("sessions", "notLoaded")
        if self.lose_next_answer:
            self.lose_next_answer = False
            self.offline = True
            raise CodexProtocolError("Resposta da operação perdida.", kind="uncertain")
        return {"thread": {"id": thread}} if method == "thread/unarchive" else {}


@pytest.fixture
def lifecycle(tmp_path, monkeypatch):
    data = tmp_path / "configs/daemon/services/telegram"
    data.mkdir(parents=True)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'[codex]\nproject_directory="{tmp_path.as_posix()}"\n', encoding="utf-8",
    )
    (data / "config.toml").write_text('schema_version=1\n[telegram]\nvault_profile="fixture"\ntoken_entry="fixture"\n', encoding="utf-8")
    (tmp_path / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
    gateway = Gateway(Settings.load(tmp_path, data))
    gateway.api = Telegram()
    gateway.bot_username = "testbot"
    gateway.contacts.add_owner({"id": 9, "first_name": "Owner"})
    app = AppServer(codex_home(tmp_path))
    monkeypatch.setattr(gateway, "_app_client", lambda: app)
    monkeypatch.setattr(gateway, "_schedule_delete", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(gateway, "_wake_worker", lambda *_args: None)
    yield gateway, app
    gateway.deliveries._executor.shutdown(wait=True)
    gateway.database.close()


def message(text, *, group=False, topic=None, sender=9):
    result = {"message_id": 1,
              "chat": {"id": -1001 if group else sender, "type": "supergroup" if group else "private"},
              "from": {"id": sender, "first_name": "Pessoa"}, "text": text}
    if topic is not None:
        result["message_thread_id"] = topic
    return result


def bind(gateway, app, conversation, thread):
    gateway._ensure_conversation(conversation)
    gateway.database.execute("UPDATE conversations SET codex_thread_id=? WHERE chat_id=?", (thread, conversation))
    gateway.database.commit()
    app.threads[thread] = ("sessions", "idle")


def prompt(gateway, source, *, confirm=True):
    gateway._update({"message": source})
    sent = gateway.api.sent[-1][2]["reply_markup"]["inline_keyboard"][0]
    callback = {"id": "callback", "from": source["from"], "message": deepcopy(source),
                "data": sent[0 if confirm else 1]["callback_data"]}
    callback["message"]["message_id"] = len(gateway.api.sent) + 100
    return callback


@pytest.mark.parametrize("group, topic", [(False, None), (False, 42), (True, 42)])
def test_archive_pauses_the_exact_context_and_restore_reuses_the_binding(lifecycle, group, topic):
    gateway, app = lifecycle
    command = message("/arquivar", group=group, topic=topic)
    scope = gateway._conversation_id(command["chat"], command)
    bind(gateway, app, scope, "target")
    bind(gateway, app, "private:9:99", "sibling")
    callback = prompt(gateway, command)
    assert app.calls == []
    gateway._callback(callback)
    assert app.calls == [("thread/read", "target"), ("thread/archive", "target")]
    assert gateway._telegram_thread_binding(scope).archived
    assert app.threads["sibling"] == ("sessions", "idle")

    with pytest.raises(GatewayPersistenceError, match="arquivada"):
        gateway.store.enqueue(scope, 0, "Evento", [], {}, origin="event")
    fresh = message("Olá", group=group, topic=topic)
    if group:
        fresh["reply_to_message"] = {"from": {"id": 99}}
        gateway.bot_id = 99
    gateway._update({"message": fresh})
    assert gateway.store.next_input(scope, 0) is None
    assert "/desarquivar" in gateway.api.sent[-1][1]

    restore = prompt(gateway, message("/desarquivar", group=group, topic=topic))
    gateway._callback(restore)
    assert app.calls[-2:] == [("thread/read", "target"), ("thread/unarchive", "target")]
    binding = gateway._telegram_thread_binding(scope)
    assert (binding.generation, binding.thread, binding.archived) == (0, "target", False)


def test_confirmation_checks_owner_topic_message_id_and_current_generation(lifecycle):
    gateway, app = lifecycle
    scope = "group:-1001:42"
    bind(gateway, app, scope, "target")
    for command in (message("/excluir", group=True, topic=42, sender=12),
                    message("/excluir@outrobot", group=True, topic=42)):
        gateway._update({"message": command})
    gateway._update({"edited_message": message("/excluir", group=True, topic=42)})
    assert gateway.api.sent == []
    cancel = prompt(gateway, message("/excluir", group=True, topic=42), confirm=False)
    gateway._callback(cancel)
    assert app.calls == [] and "cancelada" in gateway.api.sent[-1][1]
    callback = prompt(gateway, message("/excluir", group=True, topic=42))

    wrong_owner = deepcopy(callback)
    gateway.contacts.add_owner({"id": 10, "first_name": "Outro owner"})
    wrong_owner["from"]["id"] = 10
    wrong_topic = deepcopy(callback)
    wrong_topic["message"]["message_thread_id"] = 99
    wrong_message = deepcopy(callback)
    wrong_message["message"]["message_id"] += 1
    for forwarded in (wrong_owner, wrong_topic, wrong_message):
        gateway._callback(forwarded)
    assert gateway.api.acks == ["callback"]
    assert app.calls == []

    gateway._new_conversation(scope)
    gateway._callback(callback)
    assert app.calls == [] and "mudou" in gateway.api.sent[-1][1]


def test_lifecycle_protects_pending_and_active_work_before_touching_codex(lifecycle):
    gateway, app = lifecycle
    bind(gateway, app, "9", "target")
    callback = prompt(gateway, message("/excluir"))
    inbox = gateway.store.enqueue("9", 0, "Na fila", [], {})
    gateway._callback(callback)
    assert app.calls == [] and "pendente" in gateway.api.sent[-1][1]
    assert gateway.store.next_input("9", 0)["id"] == inbox
    gateway.store.fail_input(inbox, "test_finished")

    active = AppServerTurn(9, "target", threading.Event())
    gateway.app_turns["target"] = active
    gateway._callback(prompt(gateway, message("/arquivar")))
    assert app.calls == [] and "pendente" in gateway.api.sent[-1][1]
    assert not active.cancel_requested
    active.completed.set()

    app.threads["target"] = ("sessions", "active")
    gateway._callback(prompt(gateway, message("/excluir")))
    assert app.calls == [("thread/read", "target")]
    assert not gateway._telegram_thread_block("9")


def test_unsupported_and_uncertain_operations_preserve_the_current_binding(lifecycle):
    gateway, app = lifecycle
    bind(gateway, app, "9", "target")
    app.refuse_next_action = True
    gateway._callback(prompt(gateway, message("/excluir")))
    assert "não oferece" in gateway.api.sent[-1][1]
    assert gateway._telegram_thread_binding("9").thread == "target"
    assert not gateway._telegram_thread_block("9")

    app.lose_next_answer = True
    gateway._callback(prompt(gateway, message("/arquivar")))
    assert gateway._telegram_thread_binding("9").operation == "archive"
    assert "/arquivar" in gateway._telegram_thread_block("9")
    app.offline = False
    gateway._callback(prompt(gateway, message("/arquivar")))
    assert app.calls.count(("thread/archive", "target")) == 1
    assert gateway._telegram_thread_binding("9").archived


def test_lifecycle_rejects_a_binding_shared_with_another_destination_or_storage(lifecycle):
    gateway, app = lifecycle
    bind(gateway, app, "9", "target")
    bind(gateway, app, "private:9:42", "target")
    gateway._callback(prompt(gateway, message("/excluir")))
    assert app.calls == [] and "outro destino" in gateway.api.sent[-1][1]
    bind(gateway, app, "private:9:42", "sibling")
    app.threads["target"] = ("../other-home/sessions", "idle")
    gateway._callback(prompt(gateway, message("/excluir")))
    assert app.calls == [("thread/read", "target")]
    assert gateway._telegram_thread_binding("9").thread == "target" and not gateway._telegram_thread_block("9")


def test_delete_removes_only_target_generation_text_and_preserves_dedup(lifecycle):
    gateway, app = lifecycle
    scope = "private:9:42"
    bind(gateway, app, scope, "target")
    bind(gateway, app, "private:9:99", "sibling")
    raw = {"update_id": 400, "message": message("Conteúdo local", topic=42)}
    source, _inserted = gateway.store.ingest("fixture", raw, scope, 0)
    gateway.store.ingress_state(source, "done")
    gateway._cache_message(scope, raw["message"], raw["message"]["from"], "Cópia local", [])
    inbox = gateway.store.enqueue(scope, 0, "Entrada local", [], {}, source=source)
    execution = gateway.store.reserve(scope, 0, inbox, 20)
    gateway.store.bind(execution, "epoch", "target", "turn-id")
    operation = gateway.store.operation(inbox, execution, "turn/start", None)
    gateway.store.operation_result(operation, "accepted")
    gateway.store.save_terminal_output(execution, "completed", "Resposta local", "final", "text", False)
    now = time.time()
    with gateway.database:
        gateway.database.execute("UPDATE execution_turns SET delivery_state='done' WHERE execution_id=?", (execution,))
        gateway.database.execute("""INSERT INTO gateway_deliveries(delivery_key,conversation_id,generation,execution_id,kind,payload,state,created_at,updated_at)
            VALUES ('delivery',?,0,?,'final','resposta serializada','sent',?,?)""", (scope, execution, now, now))
        gateway.database.execute("""INSERT INTO related_work(work_id,execution_id,parent_thread_id,child_thread_id,state,result_hash,result_ref,updated_at)
            VALUES ('child',?,'target','child-thread','consolidated','known-hash','resultado local',?)""", (execution, now))
    sibling_inbox = gateway.store.enqueue("private:9:99", 0, "Entrada preservada", [], {})

    gateway._callback(prompt(gateway, message("/excluir", topic=42)))

    assert app.calls == [("thread/read", "target"), ("thread/delete", "target")]
    assert "target" not in app.threads and "sibling" in app.threads
    assert gateway._telegram_thread_binding(scope) is None and gateway._generation(scope) == 1
    assert gateway.database.execute("SELECT text,state,source_key FROM inbox_items WHERE id=?", (inbox,)).fetchone() == ("", "done", source)
    assert gateway.database.execute("SELECT payload,state FROM ingress_updates WHERE source_key=?", (source,)).fetchone() == ("{}", "done")
    assert gateway.database.execute("SELECT terminal_text FROM execution_turns WHERE execution_id=?", (execution,)).fetchone() == (None,)
    assert gateway.database.execute("SELECT payload FROM gateway_deliveries WHERE delivery_key='delivery'").fetchone() == (None,)
    assert gateway.database.execute("SELECT state,result_ref FROM related_work WHERE work_id='child'").fetchone() == ("consolidated", None)
    assert gateway.database.execute("SELECT 1 FROM conversation_messages WHERE chat_id=?", (scope,)).fetchone() is None
    assert gateway.store.ingest("fixture", raw, scope, 0) == (source, False)
    late, inserted = gateway.store.ingest("fixture", {**raw, "update_id": 401}, scope, 0)
    assert not inserted and gateway.database.execute("SELECT payload,state FROM ingress_updates WHERE source_key=?", (late,)).fetchone() == ("{}", "cancelled")
    assert gateway.store.next_input("private:9:99", 0)["id"] == sibling_inbox
    assert gateway.store.enqueue(scope, 1, "Nova conversa", [], {})
