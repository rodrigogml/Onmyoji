"""Isolamento, entrega e recuperação das notificações Web sem contatar provedores reais."""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from onmyoji_daemon.state_layout import web_push_key_path
from onmyoji_daemon.telegram_persistence import GatewayStore
from onmyoji_daemon.web_conversations import notification_store as ledger, web_push
from onmyoji_daemon.web_conversations.notifications import WebNotifications
from .test_web_conversation_repository import create_store, OWNER, OTHER


DEVICE = "d" * 32
SECOND = "e" * 32


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def subscription(endpoint="https://fcm.googleapis.com/fcm/send/example"):
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": endpoint, "keys": {"p256dh": encoded(public), "auth": encoded(b"0" * 16)}}, key


@pytest.fixture
def notices(tmp_path, monkeypatch):
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as db:
        store = create_store(db)
        config = tmp_path / "configs/web-ui"
        config.mkdir(parents=True)
        (config / "conversations.toml").write_text("enabled=true", encoding="utf-8")
        (config / "admin-auth.json").write_text(json.dumps({"version": 1, "id": OWNER, "username": "fixture"}))
        now = [time.time()]
        monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: now[0]))
        gateway = SimpleNamespace(store=store, settings=SimpleNamespace(root=tmp_path), events=[],
                                  now=now, _diagnostic=lambda key, **data: gateway.events.append((key, data)))
        manager = WebNotifications(gateway)
        # O cadastro e a fila também são testáveis quando o transporte não está instalado.
        monkeypatch.setattr(manager.push, "public_key", lambda **_: "public")
        monkeypatch.setattr(manager.push, "send", lambda *args: pytest.fail("Envio inesperado"))
        yield manager
        manager.close()


def api(manager, action, *, token=DEVICE, owner=OWNER, **args):
    return manager.dispatch(owner, {"action": action, "device": token, **args}, "panel.example.org")


def register(manager, token=DEVICE, push=False, owner=OWNER):
    status, result = api(manager, "register", token=token, label="Desktop", owner=owner,
                         subscription=subscription("https://fcm.googleapis.com/fcm/send/" + token)[0] if push else None)
    assert status == 200
    return result["current"]


def publish(manager, *, source="mcp.email", kind="email.received"):
    store = manager.gateway.store
    event = {"response_channel": {"type": "web_new", "value": OWNER}, "thread_policy": "reuse",
             "execution": {"model": "", "reasoning_effort": "", "service_tier": ""},
             "event_type": kind, "event_source": source}
    inbox = store.enqueue("9", 0, "Conteúdo privado", [], {}, origin="event")
    with store.lock, store.db:
        assert store.web.publish_event(inbox, event, "Resposta confidencial", None) == "confirmed"
        assert store.web.publish_event(inbox, event, "Repetição", None) == "confirmed"
        chat = store.db.execute("SELECT conversation_id FROM web_messages WHERE inbox_id=?", (inbox,)).fetchone()[0]
        # O relógio simulado é local ao entregador.
        store.db.execute("UPDATE web_notifications SET created_at=? WHERE conversation_id=?",
                         (manager.gateway.now[0], chat))
        store.db.execute("""UPDATE web_notification_deliveries SET due=? WHERE notice IN
            (SELECT id FROM web_notifications WHERE conversation_id=?)""", (manager.gateway.now[0] + 5, chat))
    return chat


def test_atomic_notice_migration_and_reopening(tmp_path):
    path = tmp_path / "gateway.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        store = create_store(db)
        historical = store.web_create(OWNER, "Existente")["id"]
        with db:
            db.execute("UPDATE web_conversations SET notification=1,event_source='mcp.email',event_type='email.received'")
            db.execute("DELETE FROM gateway_schema_migrations WHERE version>=46")
            for table in ("web_notification_deliveries", "web_notification_devices", "web_notifications"):
                db.execute(f"DROP TABLE {table}")
        upgraded = GatewayStore(db, threading.RLock())
        assert upgraded.web_list(OWNER)[0]["id"] == historical
        assert not db.execute("SELECT 1 FROM web_notifications").fetchall()
        manager = WebNotifications(SimpleNamespace(store=upgraded, settings=SimpleNamespace(root=tmp_path), now=[100.]))
        register(manager)
        with pytest.raises(RuntimeError), db:
            event = {"response_channel": {"type": "web_new", "value": OWNER}, "thread_policy": "reuse",
                     "execution": {"model": "", "reasoning_effort": "", "service_tier": ""}, "monitor_account": "fixture"}
            upgraded.web.publish_event("rolled-back", event, "Confidencial", None)
            assert db.execute("SELECT count(*) FROM web_notification_deliveries").fetchone()[0] == 1
            raise RuntimeError
        assert not db.execute("SELECT 1 FROM web_notifications").fetchall()
        assert len(upgraded.web_list(OWNER)) == 1
        manager.gateway.now[0] = time.time()
        chat = publish(manager)
    with closing(sqlite3.connect(path)) as db:
        reopened = GatewayStore(db, threading.RLock())
        manager = WebNotifications(SimpleNamespace(store=reopened, settings=SimpleNamespace(root=tmp_path)))
        assert api(manager, "claim")[1]["items"][0]["conversation"] == chat


def test_scoped_concurrent_claim_and_ack_never_mark_read_or_push(notices):
    device = register(notices, push=True)
    register(notices, SECOND)
    register(notices, owner=OTHER)
    publish(notices, source="other")
    publish(notices, kind="unknown")
    chat = publish(notices)
    assert api(notices, "claim", owner=OTHER)[1]["items"] == []
    assert notices.dispatch(OTHER, {"action": "remove", "id": device}, "")[0] == 200
    assert len(notices.store.devices(OWNER)) == 2
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = [page for page in pool.map(lambda _: api(notices, "claim")[1], range(8)) if page["items"]]
    assert len(pages) == 1
    page = pages[0]
    assert len(page["items"]) == 1 and page["items"][0]["conversation"] == chat
    assert "confidencial" not in json.dumps(page) and "endpoint" not in json.dumps(notices.store.devices(OWNER))
    assert api(notices, "ack", ticket=page["ticket"])[0] == 200
    second = api(notices, "claim", token=SECOND)[1]
    assert second["items"] == page["items"]
    notices.gateway.now[0] += 6
    assert notices.store.reserve() is None
    assert api(notices, "claim", token=SECOND)[1]["items"] == page["items"]
    assert not notices.gateway.store.web_history(OWNER, chat)["conversation"]["read_state"]["last_read_sequence"]


@pytest.mark.parametrize("action", ["email", "read", "archive", "delete", "remove", "disconnect"])
def test_cancel_pending_and_no_retroactive_alerts(notices, action):
    store = notices.gateway.store
    chat = publish(notices)
    device = register(notices, push=True)
    assert not api(notices, "claim")[1]["items"]
    chat = publish(notices)
    if action == "email":
        assert api(notices, "email", enabled=False)[0] == 200
        publish(notices)
        api(notices, "email", enabled=True)
    elif action == "read":
        store.web.set_read_state(OWNER, chat, sequence=1, revision=0)
        store.web.set_read_state(OWNER, chat)
    elif action == "archive":
        store.web_update_preferences(OWNER, chat, revision=1, archived=True)
    elif action == "delete":
        store.web_delete(OWNER, chat, revision=1)
    elif action == "remove":
        notices.dispatch(OWNER, {"action": "remove", "id": device}, "")
    else:
        api(notices, "disconnect")
    notices.gateway.now[0] += 6
    assert notices.store.reserve() is None
    assert api(notices, "claim")[1]["items"] == []


def test_push_retry_and_recovery_uses_one_logical_notice_outside_transaction(notices, monkeypatch):
    register(notices, push=True)
    chat = publish(notices)
    calls = []

    def send(subscription, subject, payload, ttl):
        assert not notices.store.db.in_transaction
        assert "confidencial" not in str(payload) and payload["conversation"] == chat
        assert 0 < ttl <= ledger.PUSH_TTL and subject == "https://panel.example.org"
        calls.append(payload)
        return (429, 90) if len(calls) == 1 else (201, 0)

    monkeypatch.setattr(notices.push, "send", send)
    assert notices.store.next_delay() == 5
    assert not notices.deliver_one()
    api(notices, "claim")  # a aba fecha sem confirmar
    notices.gateway.now[0] += 6
    assert notices.deliver_one()
    assert not api(notices, "claim")[1]["items"]
    notices.gateway.now[0] += 89
    assert not notices.deliver_one()
    notices.gateway.now[0] += 1
    stale = notices.store.reserve()  # simula interrupção do worker
    assert stale and not notices.deliver_one()
    notices.gateway.now[0] += 61
    assert notices.deliver_one()
    assert calls[0] == calls[1]
    assert notices.store.finish(stale, 410) == "cancelled"
    assert notices.store.devices(OWNER)[0]["push_status"] == "sent"
    assert not notices.deliver_one()
    assert notices.gateway.store.web_history(OWNER, chat)["messages"][0]["text"] == "Resposta confidencial"


@pytest.mark.parametrize("status", [404, 410, 403, 503, 302, 0])
def test_expiration_bounded_retries_and_safe_diagnostics(notices, monkeypatch, status):
    register(notices, push=True)
    calls = []

    def send(*args):
        calls.append(1)
        if not status:
            raise OSError("segredo: " + args[0]["endpoint"])
        return status, 0

    monkeypatch.setattr(notices.push, "send", send)
    code, test = api(notices, "test")
    assert code == 202 and test["channel"] == "push"
    assert api(notices, "settings", test=test["id"])[1]["test_status"] == "queued"
    assert api(notices, "test")[0] == 429
    assert not api(notices, "claim")[1]["items"]
    for _ in range(5):
        notices.deliver_one()
        notices.gateway.now[0] += 310
    assert len(calls) == (4 if status in (0, 503) else 1)
    assert "https:" not in str(notices.gateway.events)
    entry = notices.store.devices(OWNER)[0]
    assert entry["push"] == (status not in (404, 410))
    assert entry["push_status"] == ("expired" if status in (404, 410) else "failed")
    assert api(notices, "settings", test=test["id"])[1]["test_status"] == entry["push_status"]
    assert api(notices, "settings", test=test["id"], token=SECOND)[1]["test_status"] is None
    notices.gateway.now[0] += ledger.PUSH_TTL
    notices.store.prune()
    assert not notices.store.db.execute("SELECT 1 FROM web_notification_deliveries").fetchall()


def test_enrollment_rejects_foreign_endpoints_and_does_not_overwrite_new_subscription(notices):
    data, _ = subscription()
    assert api(notices, "register", label="Chrome", subscription=data)[0] == 200
    assert api(notices, "register", label="Chrome", subscription=data, owner=OTHER)[0] == 409
    assert api(notices, "test")[0] == 202
    old = notices.store.reserve()
    register(notices, push=True)
    notices.store.finish(old, 410)
    assert notices.store.devices(OWNER)[0]["push"]
    for args in ({"enabled": 1}, {"enabled": False, "unexpected": OTHER}):
        with pytest.raises(ValueError):
            api(notices, "email", **args)
    with pytest.raises(ValueError):
        api(notices, "register", label="bad\nname", subscription=None)
    with pytest.raises(ValueError):
        api(notices, "claim", token="bad")
    with pytest.raises(ValueError):
        api(notices, "register", label="Chrome", subscription=dict(data, keys={"auth": "xxx", "p256dh": "xxx"}))


def test_no_backlog_after_opt_in_or_change_to_push(notices):
    publish(notices)
    assert not notices.store.db.execute("SELECT 1 FROM web_notifications").fetchone()
    register(notices)
    publish(notices)
    notices.gateway.now[0] += ledger.PORTAL_TTL + 1
    assert not api(notices, "claim")[1]["items"]
    register(notices, push=True)
    assert notices.store.reserve() is None
    new_chat = publish(notices)
    notices.gateway.now[0] += 6
    item = notices.store.reserve()
    assert item.conversation == new_chat
    assert notices.store.finish(item, 503) == "push"
    register(notices)
    register(notices, push=True)
    notices.gateway.now[0] += 20
    assert not notices.store.reserve()


def test_revoked_owner_and_unavailable_diagnostic_cannot_restart_a_turn(notices, monkeypatch):
    register(notices, push=True)
    chat = publish(notices)
    config = notices.root / "configs/web-ui/admin-auth.json"
    config.write_text(json.dumps({"version": 1, "id": OTHER, "username": "new"}), encoding="utf-8")
    notices.gateway.now[0] += 6

    def unavailable(*args, **kwargs):
        raise OSError("sem espaço")

    monkeypatch.setattr(notices.gateway, "_diagnostic", unavailable)
    assert notices.deliver_one()
    assert notices.store.devices(OWNER)[0]["push_status"] == "failed"
    assert notices.store.devices(OTHER) == []
    assert not notices.deliver_one()
    assert len(notices.gateway.store.web_history(OWNER, chat)["messages"]) == 1


def test_concurrent_email_push_is_not_a_successful_device_test(notices):
    register(notices, push=True)
    _, test = api(notices, "test")
    delivery = notices.store.reserve()
    assert delivery.kind == "test"
    assert notices.store.finish(delivery, 503) == "push"
    publish(notices)
    notices.gateway.now[0] += 6
    assert notices.store.finish(notices.store.reserve(), 201) == "sent"
    settings = api(notices, "settings", test=test["id"])[1]
    assert settings["devices"][0]["push_status"] == "sent"
    assert settings["test_status"] == "retry"
    assert api(notices, "settings", owner=OTHER, test=test["id"])[1]["test_status"] is None


@pytest.mark.parametrize("endpoint", [
    "http://fcm.googleapis.com/a", "https://127.0.0.1/x", "https://localhost/x",
    "https://fcm.googleapis.com@server.example/x", "https://fcm.googleapis.com.bad.example/x",
    "https://push.apple.com:444/x", "https://unknown.example.net/x", "https://foo.notify.windows.com/x#part",
    "https://fcm.googleapis.com/x\n", "https://updates.push.services.mozilla.com/", "https://fcm.googleapis.com/a\\b",
])
def test_reject_push_target(endpoint):
    with pytest.raises(ValueError):
        web_push.validate_subscription(subscription(endpoint)[0])


def test_connector_refuses_mixed_private_dns_answers(monkeypatch):
    async def resolve(*args, **kwargs):
        return [{"host": "1.1.1.1"}, {"host": "::1"}]

    async def check():
        monkeypatch.setattr(web_push.aiohttp.ThreadedResolver, "resolve", resolve)
        with pytest.raises(OSError):
            await web_push._PublicResolver().resolve("fcm.googleapis.com", 443)

    asyncio.run(check())


def test_post_does_not_follow_redirects_or_use_a_proxy(monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def receive(session, url, **options):
        assert not session.trust_env and not session.auto_decompress and session.timeout.total == 10
        assert isinstance(session.connector._resolver, web_push._PublicResolver)
        assert options["allow_redirects"] is False and options["data"] == b"ciphertext"
        assert str(url) == "https://fcm.googleapis.com/fcm/send/a%2Fb"
        yield SimpleNamespace(status=307, headers={"Location": "https://localhost/", "Retry-After": "41"})

    monkeypatch.setattr(web_push.aiohttp.ClientSession, "post", receive)
    result = asyncio.run(web_push._post("https://fcm.googleapis.com/fcm/send/a%2Fb", b"ciphertext", {}))
    assert result == (307, 41)


def test_vapid_unavailable_does_not_overwrite_an_existing_key_or_disable_the_portal(notices, monkeypatch):
    pytest.importorskip("pywebpush")
    path = web_push_key_path(notices.root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"invalid")
    monkeypatch.setattr(notices, "push", web_push.WebPush(notices.root))
    assert api(notices, "settings")[1]["public_key"] is None
    assert path.read_bytes() == b"invalid"
    assert api(notices, "register", label="Web", subscription=subscription()[0])[0] == 503
    register(notices)
    chat = publish(notices)
    assert api(notices, "claim")[1]["items"][0]["conversation"] == chat


def test_uses_persistent_vapid_and_encrypts_only_generic_payload(tmp_path, monkeypatch):
    pytest.importorskip("pywebpush")
    import http_ece

    push = web_push.WebPush(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        keys = list(pool.map(lambda _: web_push.WebPush(tmp_path).public_key(create=True), range(6)))
    assert len(set(keys)) == 1 and keys[0] == push.public_key()
    assert web_push_key_path(tmp_path).is_file() and not (tmp_path / "configs").exists()
    subscription_data, key = subscription("https://web.push.apple.com/Q1")
    message = {"id": "n" * 24, "kind": "email.received", "conversation": "c" * 24}
    authorizations = []

    async def receive(endpoint, body, headers):
        assert endpoint == subscription_data["endpoint"]
        assert headers["Topic"] == message["id"] and headers["TTL"] == "90"
        assert headers["Content-Encoding"] == "aes128gcm"
        assert headers["Authorization"].startswith("vapid t=") and headers["Authorization"].endswith("k=" + keys[0])
        authorizations.append(headers["Authorization"])
        assert b"email.received" not in body
        plaintext = http_ece.decrypt(body, private_key=key, auth_secret=b"0" * 16, version="aes128gcm")
        assert json.loads(plaintext) == message
        return 201, 0

    monkeypatch.setattr(web_push, "_post", receive)
    for _ in range(2):
        assert push.send(json.loads(json.dumps(subscription_data)), "https://panel.example.org", message, 90) == (201, 0)
    assert authorizations[0] == authorizations[1]
