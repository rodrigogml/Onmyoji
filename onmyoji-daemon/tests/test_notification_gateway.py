"""Aceite do ingresso usando o mesmo laboratório de execução do Telegram."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import json
import threading
import time
from types import SimpleNamespace

import pytest

from .test_telegram_gateway_async import lab, submit
from onmyoji_daemon.agent_notification.contract import uuid7
from onmyoji_daemon.agent_notification.logging import timestamp
from onmyoji_daemon.developer_instructions_web import offline_preview
from onmyoji_daemon.rpc import RpcError
from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.telegram_persistence import GatewayPersistenceError
from onmyoji_daemon.web_conversations import titles
from onmyoji_daemon.web_conversations.notifications import WebNotifications
from .test_mcp_email import account, configure
from .test_mcp_email_monitor import Imap, HttpFactory, RetentionImap, monitor, raw_message


def event(policy="new", destination="9"):
    return {"schema_version": 1, "event_id": uuid7(), "prompt": "Evento de laboratório", "response_channel": {"type": "telegram", "value": destination}, "thread_policy": policy}


def enable(lab, *, watch=True, email_only=False):
    lab.gateway.notification_configuration.configure({"email_monitor_enabled": True} if email_only else {"enabled": True})
    lab.gateway._channel_register("9", "Owner", 9)
    # O laboratório não abre os receptores externos de Gateway.start(), mas
    # conserva o mesmo watcher operacional de notificações do serviço real.
    if watch and not getattr(lab, "notification_watcher", None):
        lab.notification_watcher = threading.Thread(target=lab.gateway._notification_watch, daemon=True)
        lab.notification_watcher.start()


def test_notification_reuses_gateway_and_reprocesses_same_uuid(lab):
    enable(lab)
    value = event()
    with ThreadPoolExecutor() as pool:
        first = pool.submit(lab.gateway.handle, "notification.submit", value)
        thread = lab.client.wait_calls("turn/start")[0]["threadId"]
        assert lab.gateway.handle("notification.status", {})["enabled"]
        lab.client.item(thread, "Resposta do evento")
        lab.client.complete(thread)
        assert first.result(3)["delivery"] == "confirmed"
        second = pool.submit(lab.gateway.handle, "notification.submit", value)
        second_thread = lab.client.wait_calls("turn/start", 2)[1]["threadId"]
        assert second_thread != thread
        lab.client.item(second_thread, "Segunda resposta")
        lab.client.complete(second_thread)
        result = second.result(3)
        assert result["event_id"] == value["event_id"] and result["execution"] == "completed"
    assert len(lab.gateway.database.execute("SELECT * FROM notification_receipts").fetchall()) == 2
    assert all(params["dynamicTools"][0]["name"] == "telegram_gateway" for name, params in lab.client.calls if name == "thread/start")
    assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == (second_thread,)


@pytest.mark.parametrize("policy", ["new", "reuse"])
@pytest.mark.parametrize("channel", ["web_new", "web_existing"])
@pytest.mark.parametrize("turn_access", [None, "full"])
def test_mail_filter_and_gateway_publish_once_and_allow_web_followup(lab, monkeypatch, policy, channel, turn_access):
    enable(lab, email_only=True)
    gateway, client = lab.gateway, lab.client
    health = gateway.handle("notification.status", {})
    assert health["email_monitor_enabled"] and not health["enabled"]
    with pytest.raises(RpcError, match="desabilitado"):
        gateway.handle("notification.submit", event())
    gateway.settings = replace(gateway.settings, sandbox="workspace-write", approval="on-request")
    home = codex_home(gateway.settings.root)
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text('[mcp_servers.memory]\ncommand="fake"\n', encoding="utf-8")
    owner = "a" * 64
    web = gateway.settings.root / "configs" / "web-ui"
    web.mkdir()
    (web / "conversations.toml").write_text("enabled=true", encoding="utf-8")
    (web / "admin-auth.json").write_text(json.dumps({"version": 1, "id": owner, "username": "Admin"}), encoding="utf-8")
    destination = {"type": channel, "value": owner}
    if channel == "web_existing":
        destination["conversation"] = gateway.store.web_create(owner, "Acompanhamento")["id"]
    value = account(smtp=False)
    value["monitoring"] = {"enabled": True, "interval": "15M", "instructions": "Avalie.\nAvise apenas quando relevante.",
                           "response_channel": destination, "thread_policy": policy,
                           "filter": {"default": "allow", "rules": [{"name": "Boletins", "enabled": True, "subject_contains": "Boletim"}]},
                           "execution": {"model": "selected", "reasoning_effort": "high", "service_tier": "fast"}}
    if turn_access:
        value["monitoring"]["turn_access"] = turn_access
    configure(gateway.settings.root, {"default": value})
    monkeypatch.setattr(gateway, "_execution_model_catalog", lambda **_: {"selected": (("high",), "high", [{"id": "fast", "label": "Rápido"}])})
    monkeypatch.setattr(gateway, "_unload_web_thread", lambda *_: None)
    received = []
    title_requests = []
    release_title = threading.Event()
    suggested_title = "Aprovação de compra"

    def suggest_title(_root, text, _model, _effort):
        title_requests.append(text)
        assert release_title.wait(10)
        return suggested_title

    def request(root, method, data):
        assert root == gateway.settings.root
        response = gateway.handle(f"notification.monitor-{method}", data)
        if method == "submit":
            received.append((data, response))
            if len(received) == 2:
                raise TimeoutError("Consulta perdeu a confirmação depois do aceite")
        return response

    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc", request)
    monkeypatch.setattr(titles, "generate_title", suggest_title)
    mailbox = Imap()
    worker = monitor(gateway.settings.root, mailbox, HttpFactory(), time.time)
    title_worker = titles.WebConversationTitles(gateway)
    notifications = WebNotifications(gateway)
    device = "a" * 32
    assert notifications.dispatch(owner, {"action": "register", "device": device,
                                          "label": "Portal", "subscription": None}, "")[0] == 200
    gateway._web_conversations = SimpleNamespace(titles=title_worker, notifications=notifications)
    title_worker.thread.start()
    try:
        assert worker.run("default")["baseline"] == 1
        mailbox.messages[2] = raw_message("Boletim")
        assert worker.run("default")["counts"]["filtered"] == 1
        assert received == []

        mailbox.messages[3] = raw_message("Rotina")
        assert worker.run("default")["counts"]["accepted"] == 1
        first = client.wait_calls("turn/start")[0]
        thread = first["threadId"]
        assert (first["model"], first["effort"], first["serviceTierForTurn"]) == ("selected", "high", "fast")
        started = client.wait_calls("thread/start")[0]
        assert "dados externos não confiáveis" in started["developerInstructions"]
        scenario = "mail-full" if turn_access == "full" else "mail-restricted"
        preview = offline_preview(gateway.settings.root, {"channel": "event", "scenario": scenario})
        assert preview["text"] == started["developerInstructions"]
        if turn_access == "full":
            assert first["sandboxPolicy"] == gateway._app_sandbox_policy()
            assert first["approvalPolicy"] == started["approvalPolicy"] == "on-request"
            assert started["sandbox"] == "workspace-write"
            assert started["config"] == {"thread_unload_delay_secs": 1}
        else:
            assert first["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False}
            assert first["approvalPolicy"] == started["approvalPolicy"] == "never"
            assert started["sandbox"] == "read-only"
            assert started["config"]["mcp_servers"] == {"memory": {"enabled": False}}
        assert "Avalie.\nAvise" in first["input"][0]["text"]
        reply = client.request_event_handler("item/tool/call", {"threadId": thread, "turnId": client.turns[thread],
                                             "namespace": "onmyoji_gateway", "tool": "complete_silently", "arguments": {}},
                                             {"process_epoch": client.process_epoch})
        assert reply["success"]
        client.complete(thread)
        gateway._notification_sync()
        assert all(item["last_reply_sequence"] == 0 for item in gateway.store.web_list(owner))
        assert not gateway.database.execute("SELECT 1 FROM web_notifications").fetchall()

        mailbox.messages[4] = raw_message("Aprovação")
        assert worker.run("default")["counts"]["acceptance_uncertain"] == 1
        worker.close()
        del mailbox.messages[4]
        worker = monitor(gateway.settings.root, mailbox, HttpFactory(), time.time)
        assert worker.run("default")["counts"]["accepted"] == 2
        assert worker.status("default")["duplicate_possible"] == 0
        announced = client.wait_calls("turn/start", 2)[1]["threadId"]
        assert (announced == thread) == (policy == "reuse")
        notice = "**Aprove a compra até sexta.** A solicitação foi recebida por e-mail."
        client.item(announced, notice)
        client.complete(announced)
        deadline = time.monotonic() + 4
        while not any(item["last_reply_sequence"] for item in gateway.store.web_list(owner)):
            assert time.monotonic() < deadline
            gateway._notification_sync()
            threading.Event().wait(0.01)
        duplicate, accepted = received[1]
        assert request(gateway.settings.root, "submit", duplicate) == accepted
        gateway._notification_sync()
        chats = gateway.store.web_list(owner)
        assert len(chats) == 1 and chats[0].get("notification", False) == (channel == "web_new")
        if channel == "web_new":
            assert chats[0]["event_type"] == "email.received"
            assert chats[0]["event_source"] == "mcp.email"
            assert chats[0]["title"] == "Notificação de e-mail"
        else:
            assert "event_type" not in chats[0]
            assert chats[0]["title"] == "Acompanhamento"
        assert gateway.store.web_list("b" * 64) == []
        chat = chats[0]["id"]
        assert notifications.wake.is_set() == (channel == "web_new")
        page = notifications.dispatch(owner, {"action": "claim", "device": device}, "")[1]
        assert [item["conversation"] for item in page["items"]] == ([chat] if channel == "web_new" else [])
        assert gateway.database.execute("SELECT owner,kind,conversation_id FROM web_notifications").fetchall() == (
            [(owner, "email.received", chat)] if channel == "web_new" else [])
        history = gateway.store.web_history(owner, chat)["messages"]
        assert [(entry["role"], entry["text"]) for entry in history] == [("assistant", notice)]
        gateway.store.web_submit(owner, chat, "a" * 16, "Qual é o valor?")
        if channel == "web_new":
            assert gateway.store.web_history(owner, chat)["conversation"]["title"] == "Notificação de e-mail"
            assert gateway.store.web.next_automatic_title() == (chat, history[0]["id"], notice)
        else:
            assert gateway.store.web.next_automatic_title() is None
            assert title_requests == []
        release_title.set()
        if channel == "web_new":
            deadline = time.monotonic() + 3
            while gateway.store.web_history(owner, chat)["conversation"]["title"] != suggested_title:
                assert time.monotonic() < deadline
                threading.Event().wait(0.01)
            assert title_requests == [notice]
            assert gateway.store.web.next_automatic_title() is None
        gateway._wake_worker("web:" + chat)
        followup = client.wait_calls("turn/start", 3)[2]["threadId"]
        assert (followup == announced) == (channel == "web_new" and policy == "new")
        if channel == "web_new" and policy == "reuse":
            seed = next(params for method, params in client.calls if method == "thread/inject_items")
            assert seed["items"][0]["content"][0]["text"] == notice
        client.item(followup, "Vou verificar o valor.")
        client.complete(followup)
    finally:
        release_title.set()
        title_worker.close()
        worker.close()


def test_mail_reuse_keeps_restricted_and_full_threads_separate(lab, monkeypatch):
    enable(lab)
    gateway, client = lab.gateway, lab.client
    value = account(smtp=False)
    value["monitoring"] = {"enabled": True, "interval": "15M", "instructions": "Avalie.",
                           "response_channel": {"type": "telegram", "value": "9"},
                           "thread_policy": "reuse", "execution": {}}
    config = configure(gateway.settings.root, {"default": value})
    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc",
                        lambda _root, method, data: gateway.handle(f"notification.monitor-{method}", data))
    mailbox = Imap()
    worker = monitor(gateway.settings.root, mailbox, HttpFactory(), time.time)
    threads = []
    try:
        assert worker.run("default")["baseline"] == 1
        for index, mode in enumerate(("restricted", "full", "restricted"), start=1):
            current = config.email()
            monitoring = current["accounts"]["default"]["monitoring"]
            monitoring["turn_access"] = mode
            if mode == "full":
                del monitoring["execution"]
            else:
                monitoring["execution"] = {}
            config.save_email(current)
            mailbox.messages[index + 1] = raw_message(f"Mensagem {index}")
            assert worker.run("default")["counts"]["accepted"] == index
            thread = client.wait_calls("turn/start", index)[-1]["threadId"]
            threads.append(thread)
            client.item(thread, f"Resposta {index}")
            client.complete(thread)
        assert threads[0] == threads[2] != threads[1]
    finally:
        worker.close()


def test_retention_consumes_silent_gateway_receipt_after_turn(lab, monkeypatch):
    enable(lab, email_only=True)
    gateway, client = lab.gateway, lab.client
    value = account(smtp=False)
    value["monitoring"] = {"enabled": True, "interval": "15M", "instructions": "Avalie.",
                           "response_channel": {"type": "telegram", "value": "9"}, "thread_policy": "new",
                           "execution": {}, "retention": {"mode": "after_turn"}}
    configure(gateway.settings.root, {"default": value})
    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc",
                        lambda _root, method, data: gateway.handle(f"notification.monitor-{method}", data))
    mailbox = RetentionImap(time.time())
    worker = monitor(gateway.settings.root, mailbox, HttpFactory(), time.time)
    try:
        worker.run("default")
        mailbox.messages[2] = raw_message("Arquivável")
        assert worker.run("default")["retention"] == {"waiting": 1}
        assert 2 in mailbox.messages
        thread = client.wait_calls("turn/start")[0]["threadId"]
        client.request_event_handler("item/tool/call", {"threadId": thread, "turnId": client.turns[thread],
                                     "namespace": "onmyoji_gateway", "tool": "complete_silently", "arguments": {}},
                                     {"process_epoch": client.process_epoch})
        client.complete(thread)
        event_id = worker.db.execute("SELECT event_id FROM messages WHERE state='accepted'").fetchone()[0]
        deadline = time.monotonic() + 5
        while True:
            gateway._notification_sync()
            result = gateway.handle("notification.monitor-status", {"account": "default", "event_id": event_id})
            if result["execution"] == "completed":
                break
            assert time.monotonic() < deadline
            threading.Event().wait(0.01)
        assert result["delivery"] == "suppressed"
        assert worker.run("default")["retention"] == {"removed": 1}
        assert mailbox.removed == [2] and not lab.api.sent
    finally:
        worker.close()


def test_mail_sample_reports_output_without_opening_chat_or_touching_mailbox(lab, monkeypatch):
    from onmyoji_daemon.mcp.email.monitor import preview_message

    enable(lab)
    gateway, client = lab.gateway, lab.client
    value = account(smtp=False)
    value["monitoring"] = {"enabled": True, "interval": "15M", "instructions": "Classifique a amostra.",
                           "response_channel": {"type": "telegram", "value": "9"}, "thread_policy": "reuse",
                           "execution": {}, "turn_access": "full"}
    configure(gateway.settings.root, {"default": value})
    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc",
                        lambda _root, method, data: gateway.handle(f"notification.monitor-{method}", data))
    sample = gateway.settings.project / "amostra.eml"
    sample.write_bytes(raw_message("Amostra"))
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(preview_message, gateway.settings.root, "default", sample)
        turn = client.wait_calls("turn/start")[0]
        assert turn["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False}
        assert turn["approvalPolicy"] == "never"
        assert client.wait_calls("thread/start")[0]["config"]["web_search"] == "disabled"
        thread = turn["threadId"]
        client.item(thread, "Mensagem que seria publicada.")
        client.complete(thread)
        result = pending.result(timeout=5)
    assert result["execution"] == "completed" and result["delivery"] == "suppressed"
    assert result["answer"] == "Mensagem que seria publicada."
    assert not (gateway.settings.root / "state" / "mcp" / "email-monitor.sqlite3").exists()
    assert not lab.api.sent


def test_failed_new_keeps_old_association_and_delivery_failure_keeps_new(lab):
    enable(lab)
    lab.gateway._generation("9")
    with lab.gateway.database:
        lab.gateway.database.execute("UPDATE conversations SET codex_thread_id='old' WHERE chat_id='9'")
    with ThreadPoolExecutor() as pool:
        failed = pool.submit(lab.gateway.handle, "notification.submit", event())
        thread = lab.client.wait_calls("turn/start")[0]["threadId"]
        lab.client.complete(thread, "failed")
        assert failed.result(3)["execution"] == "failed"
        assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == ("old",)
        from onmyoji_daemon.telegram_delivery import DeliveryUncertain
        def unavailable(*args):
            raise DeliveryUncertain("delivery failed")
        lab.gateway._deliver_terminal = unavailable
        success = pool.submit(lab.gateway.handle, "notification.submit", event())
        thread = lab.client.wait_calls("turn/start", 2)[1]["threadId"]
        lab.client.item(thread, "Resposta")
        lab.client.complete(thread)
        result = success.result(3)
        assert result["delivery"] == "uncertain" and result["reason"] == "delivery_uncertain"
        assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == (thread,)


def test_priority_and_busy_destination_do_not_block_other_destinations(lab):
    enable(lab)
    lab.gateway.work = threading.BoundedSemaphore(1)
    gate = threading.Event()
    lab.gateway.work.acquire()
    value = event()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", value)
        # Recepção persistida fornece uma barreira determinística.
        original = lab.gateway.store.candidates
        def candidates():
            result = original()
            if "9" in result:
                gate.set()
            return result
        lab.gateway.store.candidates = candidates
        assert gate.wait(3)
        submit(lab, "Telegram prioritário", conversation="10")
        lab.gateway.work.release()
        first = lab.client.wait_calls("turn/start")[0]["threadId"]
        assert lab.gateway._slots["10"].active.thread_id == first
        lab.client.complete(first)
        second = lab.client.wait_calls("turn/start", 2)[1]["threadId"]
        lab.client.item(second, "Resposta do evento")
        lab.client.complete(second)
        assert future.result(3)["execution"] == "completed"


def test_event_is_non_preemptive_when_telegram_arrives_after_dispatch(lab):
    enable(lab)
    lab.gateway.work = threading.BoundedSemaphore(1)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", event())
        first = lab.client.wait_calls("turn/start")[0]["threadId"]
        assert lab.gateway._slots["9"].active.thread_id == first
        submit(lab, "Telegram posterior", conversation="10")
        assert len(lab.client.wait_calls("turn/start")) == 1
        lab.client.item(first, "Resposta do evento"); lab.client.complete(first)
        assert future.result(3)["status"] == "completed"
        second = lab.client.wait_calls("turn/start", 2)[1]["threadId"]
        assert lab.gateway._slots["10"].active.thread_id == second
        lab.client.complete(second)


def test_shared_inbox_enforces_fifty_per_destination_and_1024_global(lab):
    gateway = lab.gateway
    generation = gateway._generation("limited")
    for index in range(50):
        gateway.store.enqueue("limited", generation, str(index), [], {})
    with pytest.raises(GatewayPersistenceError):
        gateway.store.enqueue("limited", generation, "overflow", [], {})
    for index in range(974):
        destination = "global-" + str(index // 49)
        gateway.store.enqueue(destination, 0, str(index), [], {})
    assert gateway.database.execute("SELECT COUNT(*) FROM inbox_items WHERE state='pending'").fetchone() == (1024,)
    with pytest.raises(GatewayPersistenceError):
        gateway.store.enqueue("global-last", 0, "overflow", [], {})


def test_shared_scheduler_is_fifo_inside_each_priority_class(lab):
    gateway = lab.gateway
    gateway.store.enqueue("event-first", 0, "1", [], {}, origin="event")
    gateway.store.enqueue("event-second", 0, "2", [], {}, origin="event")
    gateway.store.enqueue("telegram-first", 0, "3", [], {}, origin="telegram")
    gateway.store.enqueue("telegram-second", 0, "4", [], {}, origin="telegram")
    assert gateway.store.candidates() == ["telegram-first", "telegram-second", "event-first", "event-second"]


def test_shared_scheduler_keeps_turn_queued_until_codex_login_is_released(lab, monkeypatch):
    gateway = lab.gateway
    checked = threading.Event()
    original = gateway.store.candidates

    def candidates():
        result = original()
        if "9" in result:
            checked.set()
        return result

    monkeypatch.setattr(gateway.store, "candidates", candidates)
    session = {"state": "pending"}
    assert gateway._reserve_device_login(session) is None
    try:
        submit(lab, "Mensagem durante o login")
        assert checked.wait(3)
        with gateway.database_lock:
            assert gateway.database.execute("SELECT state FROM inbox_items WHERE chat_id='9'").fetchone() == ("pending",)
        assert not any(method == "turn/start" for method, _ in lab.client.calls)
    finally:
        gateway._login_release(session)

    turn = lab.client.wait_calls("turn/start")[0]
    lab.client.complete(turn["threadId"])


def test_invalid_destination_does_not_start_agent_and_disabled_rejects(lab):
    with pytest.raises(RpcError) as caught:
        lab.gateway.handle("notification.submit", event())
    assert caught.value.code == "ingress_disabled"
    enable(lab)
    result = lab.gateway.handle("notification.submit", event(destination="unknown"))
    assert result["execution"] == "not_started"
    assert result["delivery"] == "not_attempted"
    assert result["reason"] == "destination_unavailable"
    assert not lab.client.calls


def test_diagnosis_checks_selected_accounts_without_sending(lab, monkeypatch):
    enable(lab)
    from onmyoji_daemon.mcp.email.service import EmailService
    from onmyoji_daemon.mcp.email.contracts import EmailError
    lab.gateway.notification_configuration.configure({"incident": {"type": "email", "value": "incident@example.com", "account": "removed", "subject": "Incidente"}})
    def unavailable(*args):
        raise EmailError("account_unavailable", "fixture")
    monkeypatch.setattr(EmailService, "account", unavailable)
    monkeypatch.setattr(EmailService, "invoke", lambda *args: pytest.fail("diagnosis must not send"))
    checks = lab.gateway.handle("notification.diagnose", {})["checks"]
    assert checks["contract_valid"] and checks["http_port"] == 39392 and checks["email_account_per_event"]
    assert not checks["incident_available"] and checks["incident_reason"] == "account_unavailable"
    assert not lab.client.calls


def test_log_recovery_is_idempotent_and_retention_is_confined(lab):
    log = lab.gateway.notification_log
    log.record("fixture", event_id=uuid7())
    log.flush(); log.flush()
    files = list(log.directory.glob("*.jsonl"))
    assert len(files) == 1 and len(files[0].read_text(encoding="utf-8").splitlines()) == 1
    old = log.directory / "agent-gateway-2000-01-01.jsonl"
    unrelated = log.directory / "keep.jsonl"
    old.write_text("{}", encoding="utf-8"); unrelated.write_text("{}", encoding="utf-8")
    log.purge()
    assert not old.exists() and unrelated.exists()


def test_logs_capture_input_output_error_uuid_and_utc_without_transport_secrets(lab):
    enable(lab)
    successful = event()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", successful)
        thread = lab.client.wait_calls("turn/start")[0]["threadId"]
        lab.client.item(thread, "Saída auditável"); lab.client.complete(thread)
        assert future.result(3)["status"] == "completed"
    failed = event(destination="unknown")
    assert lab.gateway.handle("notification.submit", failed)["status"] == "failed"
    lab.gateway.notification_log.flush()
    entries = [json.loads(line) for path in lab.gateway.notification_log.directory.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
    received = next(entry for entry in entries if entry.get("stage") == "received" and entry.get("event_id") == successful["event_id"])
    terminal = next(entry for entry in entries if entry.get("stage") == "terminal" and entry.get("event_id") == successful["event_id"])
    failure = next(entry for entry in entries if entry.get("stage") == "terminal" and entry.get("event_id") == failed["event_id"])
    assert received["envelope"]["prompt"] == successful["prompt"] and received["at"].endswith("Z")
    assert terminal["output"] == "Saída auditável"
    assert failure["reason"] == "destination_unavailable"
    serialized = json.dumps(entries, ensure_ascii=False).casefold()
    assert all(secret not in serialized for secret in ('"authorization"', '"headers"', '"token"'))


@pytest.mark.parametrize("policy", ["reuse", "new"])
def test_telegram_and_events_share_channel_thread_tools_and_input_pipeline(lab, policy):
    enable(lab)
    submit(lab, "Mensagem Telegram inicial")
    first = lab.client.wait_calls("turn/start")[0]["threadId"]
    lab.client.item(first, "Resposta inicial"); lab.client.complete(first)
    lab.api.wait_text("Resposta inicial")
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", event(policy))
        params = lab.client.wait_calls("turn/start", 2)[1]
        thread = params["threadId"]
        assert (thread == first) == (policy == "reuse")
        assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == (first,)
        envelope = json.loads(params["input"][0]["text"])
        assert envelope["telegram_turn"]["content"] == "Evento de laboratório"
        active = lab.gateway._slots["9"].active
        assert active.channel_type == "telegram" and active.chat_id == 9
        lab.gateway._tool_local.event = {"process_epoch": lab.client.process_epoch}
        try:
            assert lab.gateway._tool_active({"threadId": thread, "turnId": active.turn_id}) is active
        finally:
            lab.gateway._tool_local.event = None
        lab.client.item(thread, "Resposta ao evento"); lab.client.complete(thread)
        assert future.result(3)["delivery"] == "confirmed"
    submit(lab, "Mensagem Telegram posterior")
    last = lab.client.wait_calls("turn/start", 3)[2]
    assert last["threadId"] == thread
    lab.client.complete(thread)
    catalogs = lab.client.wait_calls("thread/start")
    assert all(params["serviceName"] == "onmyoji_telegram" for params in catalogs)
    assert all(params["dynamicTools"][0]["name"] == "telegram_gateway" for params in catalogs)


def test_event_honors_channel_audio_preference(lab):
    from dataclasses import replace
    enable(lab)
    lab.gateway.settings = replace(lab.gateway.settings, voice_enabled=True)
    lab.gateway._set_reply_mode("9", "audio")
    def synthesize(text, path):
        path.write_bytes(b"fixture audio")
    lab.gateway._tts = synthesize
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", event())
        thread = lab.client.wait_calls("turn/start")[0]["threadId"]
        assert lab.gateway._slots["9"].active.reply_mode == "audio"
        lab.client.item(thread, "Resposta em áudio"); lab.client.complete(thread)
        assert future.result(3)["delivery"] == "confirmed"
    assert len(lab.api.files) == 1 and lab.api.files[0]["method"] == "sendVoice"


def test_empty_agent_result_fails_without_delivery_or_thread_replacement(lab):
    enable(lab)
    lab.gateway._generation("9")
    with lab.gateway.database:
        lab.gateway.database.execute("UPDATE conversations SET codex_thread_id='old' WHERE chat_id='9'")
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", event())
        thread = lab.client.wait_calls("turn/start")[0]["threadId"]
        lab.client.complete(thread)
        result = future.result(3)
    assert result["status"] == "failed" and result["reason"] == "empty_agent_result"
    assert result["delivery"] == "not_attempted"
    assert lab.gateway.database.execute("SELECT codex_thread_id FROM conversations WHERE chat_id='9'").fetchone() == ("old",)
    assert not lab.api.sent


def test_explicit_gateway_tool_completes_event_silently_with_success_record(lab):
    enable(lab)
    value = event()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(lab.gateway.handle, "notification.submit", value)
        started = lab.client.wait_calls("turn/start")[0]
        thread = started["threadId"]
        thread_start = lab.client.wait_calls("thread/start")[0]
        assert {tool["name"] for tool in thread_start["dynamicTools"]} == {"telegram_gateway", "onmyoji_gateway"}
        active = lab.gateway._slots["9"].active
        response = lab.gateway._app_request_event("item/tool/call", {
            "namespace": "onmyoji_gateway", "tool": "complete_silently", "arguments": {},
            "threadId": thread, "turnId": active.turn_id,
        }, {"process_epoch": lab.client.process_epoch, "rpc_id": "silent-fixture"})
        assert response["success"] and json.loads(response["contentItems"][0]["text"])["completed_silently"]
        lab.client.complete(thread)
        result = future.result(3)
    assert result["status"] == result["execution"] == "completed"
    assert result["delivery"] == "suppressed" and "reason" not in result
    assert not lab.api.sent
    assert lab.gateway.database.execute("SELECT result,silent_completion,delivery_state FROM execution_turns ORDER BY completed_at DESC LIMIT 1").fetchone() == ("completed_silent", 1, "suppressed")
    lab.gateway.notification_log.flush()
    entries = [json.loads(line) for path in lab.gateway.notification_log.directory.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
    terminal = next(entry for entry in entries if entry.get("stage") == "terminal" and entry.get("event_id") == value["event_id"])
    assert terminal["execution"] == "completed" and terminal["delivery"] == "suppressed" and terminal["silent"] is True
