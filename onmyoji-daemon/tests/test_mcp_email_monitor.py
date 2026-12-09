"""Baseline, recuperação e anexos da checagem automática de e-mail."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
import json
import os
from pathlib import Path
import time

import pytest

from onmyoji_daemon.mcp.email.monitor import EmailMonitor, MAX_EVENT_ATTACHMENTS, RETENTION_SECONDS
from onmyoji_daemon.mcp.email.mailbox import Mailbox
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.rpc import RpcError
from .test_mcp_email import account, configure


def raw_message(subject="Nova", body="Conteúdo externo", attachments=()):
    message = EmailMessage(); message["From"] = "external@example.test"; message["To"] = "test@example.test"
    message["Subject"] = subject; message["Message-ID"] = make_msgid(domain="example.test"); message.set_content(body)
    for name, data in attachments:
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return message.as_bytes()


class Imap:
    def __init__(self):
        self.validity = 42; self.messages = {1: raw_message("Antiga")}; self.readonly = []
    def select_folder(self, folder, readonly=True):
        assert folder == "INBOX"; self.readonly.append(readonly); return {b"UIDVALIDITY": self.validity}
    def search(self, criteria, charset=None):
        assert criteria == ["ALL"]; return sorted(self.messages)
    def fetch(self, ids, fields):
        result = {}
        for uid in ids:
            raw = self.messages[uid]
            if fields == ["FLAGS"]: result[uid] = {b"FLAGS": ()}
            elif fields == ["RFC822.SIZE"]: result[uid] = {b"RFC822.SIZE": len(raw)}
            else: result[uid] = {b"BODY[]": raw, b"RFC822.SIZE": len(raw), b"FLAGS": ()}
        return result


class Pop:
    def __init__(self):
        self.messages = [("old", raw_message("Antiga"))]; self.uidl_available = True
    def uidl(self):
        if not self.uidl_available: raise RuntimeError("UIDL unsupported")
        return b"+OK", [f"{index} {uid}".encode() for index, (uid, _raw) in enumerate(self.messages, 1)], 0
    def retr(self, index): return b"+OK", self.messages[index - 1][1].splitlines(), 0


class Connections:
    def __init__(self, client): self.client = client
    @contextmanager
    def open(self, kind):
        assert kind == "incoming"; yield self.client


class Response:
    status = 202
    def read(self): return b'{"accepted":true}'


class HttpFactory:
    def __init__(self, outcomes=None): self.outcomes = list(outcomes or []); self.events = []
    def __call__(self, host, port, timeout):
        factory = self
        class Connection:
            def request(self, method, target, body, headers):
                assert (host, target, method) == ("127.0.0.1", "/v1/events?wait=false", "POST")
                factory.events.append(json.loads(body))
                if factory.outcomes and isinstance(factory.outcomes[0], Exception): raise factory.outcomes.pop(0)
            def getresponse(self):
                if factory.outcomes: return factory.outcomes.pop(0)
                return Response()
            def close(self): pass
        return Connection()


def configured(root, workspace, protocol="imap", *, page_size=50, max_attachment=1024):
    system = root / "configs" / "onmyoji-system.toml"; system.parent.mkdir(parents=True, exist_ok=True)
    system.write_text('[codex]\nproject_directory = "' + str(workspace).replace("\\", "\\\\") + '"\n', encoding="utf-8")
    value = account(protocol, smtp=False)
    value["monitoring"] = {"enabled": True, "interval": "15M", "instructions": "Analise e só responda quando necessário.",
                           "response_channel": {"type": "telegram", "value": "9"}, "thread_policy": "reuse"}
    config = configure(root, {})
    document = config.email(); document["defaults"]["page_size"] = page_size; document["defaults"]["max_attachment_bytes"] = max_attachment
    document["accounts"]["default"] = value; config.save_email(document)
    return document


def monitor(root, client, http, clock=lambda: 1_800_000_000):
    return EmailMonitor(root, connections_factory=lambda *_args: Connections(client), http_factory=http, clock=clock)


def roots(base):
    root, workspace = base / "instance", base / "workspace"
    root.mkdir(parents=True); workspace.mkdir(parents=True)
    return root, workspace


def test_imap_first_scan_is_baseline_then_new_messages_are_paged_without_seen_side_effect(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace, page_size=1)
    client = Imap(); http = HttpFactory(); worker = monitor(root, client, http)
    try:
        assert worker.run("default")["baseline"] == 1 and not http.events
        client.messages.update({2: raw_message("Dois"), 3: raw_message("Tres")})
        first = worker.run("default")
        assert first["new"] == 2 and first["processed"] == 1 and first["counts"]["pending"] == 1
        worker.run("default")
        assert len(http.events) == 2 and all(event["event_id"] for event in http.events)
        assert all(value is True for value in client.readonly)
        assert "DADOS EXTERNOS NÃO CONFIÁVEIS" in http.events[0]["prompt"]
        external = json.loads(http.events[0]["prompt"].split("\n", 3)[-1])
        assert external["authority"] == "external_untrusted_data" and external["account"] == "default" and external["content"]["text"]
    finally: worker.close()


@pytest.mark.parametrize(("policy", "published", "filtered"), [
    ("allow", {"Alerta", "Prazo diferente"}, 1),
    ("block", {"Prazo PRÓXIMO"}, 2),
])
def test_monitor_filters_before_staging_and_keeps_terminal_decisions(tmp_path, policy, published, filtered):
    root, workspace = roots(tmp_path)
    document = configured(root, workspace)
    settings = document["accounts"]["default"]["monitoring"]
    settings["filter"] = {"default": policy, "rules": [
        {"name": "Prazo", "enabled": True, "sender_domain": "EXAMPLE.TEST",
         "sender": "external@example.test", "recipient": "test@example.test", "subject_contains": "prazo próximo"},
        {"name": "Alerta", "enabled": False, "subject_contains": "Alerta"},
        {"name": "Outro domínio", "enabled": True, "sender_domain": "other.example"},
    ]}
    config = McpConfiguration(root)
    config.save_email(document)
    assert config.email()["accounts"]["default"]["monitoring"]["filter"] == settings["filter"]
    client, http = Imap(), HttpFactory()
    worker = monitor(root, client, http, time.time)
    try:
        assert worker.run("default")["baseline"] == 1
        for uid, subject in enumerate(("Alerta", "Prazo PRÓXIMO", "Prazo diferente"), 2):
            client.messages[uid] = raw_message(subject, attachments=(("teste.txt", b"ok"),))
        summary = worker.run("default")
        subjects = {json.loads(event["prompt"].split("\n", 3)[-1])["metadata"]["subject"] for event in http.events}
        assert subjects == published
        assert summary["counts"]["filtered"] == filtered
        assert len(list((workspace / ".onmyoji" / "email-monitor" / "default").glob("*/*.txt"))) == len(published)
        settings["filter"] = {"default": "allow", "rules": []}
        config.save_email(document)
        assert worker.run("default")["processed"] == 0
        assert set(row[0] for row in worker.db.execute("SELECT state FROM attempts")) == {"filtered", "accepted"}
    finally:
        worker.close()


def test_uidvalidity_change_requires_explicit_rebaseline_without_replaying_mailbox(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace)
    client = Imap(); http = HttpFactory(); worker = monitor(root, client, http)
    try:
        worker.run("default"); client.messages[2] = raw_message("Nova"); client.validity = 43
        changed = worker.run("default")
        assert changed["diagnostic"] == "uidvalidity_changed" and changed["baseline_required"] and not http.events
        reset = worker.run("default", rebaseline=True)
        assert reset["baseline"] == 2 and not reset["baseline_required"] and not http.events
    finally: worker.close()


def test_pop3_requires_uidl_and_detects_new_uidl_after_baseline(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace, "pop3")
    client = Pop(); http = HttpFactory(); worker = monitor(root, client, http)
    try:
        assert worker.run("default")["baseline"] == 1
        client.messages.append(("new", raw_message("Nova")))
        assert worker.run("default")["processed"] == 1 and len(http.events) == 1
    finally: worker.close()
    other_root, other_workspace = roots(tmp_path / "other"); configured(other_root, other_workspace, "pop3")
    unavailable = Pop(); unavailable.uidl_available = False; second = monitor(other_root, unavailable, HttpFactory())
    try:
        assert second.run("default")["diagnostic"] == "uidl_required"
        assert second.status("default")["diagnostic"] == "uidl_required" and second.status("default")["baseline_required"]
    finally: second.close()


def test_attachments_use_safe_exclusive_paths_limits_and_twenty_day_cleanup(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace, max_attachment=4)
    client = Imap(); http = HttpFactory(); now = [time.time()]; worker = monitor(root, client, http, lambda: now[0])
    try:
        worker.run("default")
        client.messages[2] = raw_message("Anexos", attachments=(("../safe.txt", b"ok"), ("safe.txt", b"012345")))
        worker.run("default")
        external = json.loads(http.events[0]["prompt"].split("\n", 3)[-1])
        assert len(external["attachments"]) == 1 and Path(external["attachments"][0]["path"]).is_file()
        assert ".." not in Path(external["attachments"][0]["path"]).name
        assert external["attachment_failures"] == [{"filename": "002-safe.txt", "reason": "attachment_too_large"}]
        directory = Path(external["attachments"][0]["path"]).parent
        os.utime(directory, (now[0] - RETENTION_SECONDS - 1,) * 2)
        assert worker.purge() == 1 and not directory.exists()
    finally: worker.close()


def test_attachment_count_is_bounded_and_omissions_are_reported(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace)
    client = Imap(); http = HttpFactory(); worker = monitor(root, client, http)
    try:
        worker.run("default")
        attachments = tuple((f"item-{index}.txt", b"x") for index in range(MAX_EVENT_ATTACHMENTS + 3))
        client.messages[2] = raw_message("Muitos anexos", attachments=attachments)
        worker.run("default")
        external = json.loads(http.events[0]["prompt"].split("\n", 3)[-1])
        assert len(external["attachments"]) == MAX_EVENT_ATTACHMENTS
        assert external["attachment_failures"][-1] == {
            "filename": "", "reason": "attachment_count_limit", "omitted": 3}
    finally: worker.close()


def test_acceptance_uncertain_retries_same_uuid_after_restart_and_marks_duplicate_risk(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace)
    client = Imap(); first_http = HttpFactory([TimeoutError("lost")]); first = monitor(root, client, first_http)
    first.run("default"); client.messages[2] = raw_message("Nova"); first.run("default")
    event_id = first_http.events[0]["event_id"]
    assert first.status("default")["duplicate_possible"] == 1
    first.close()
    second_http = HttpFactory(); second = monitor(root, client, second_http)
    try:
        second.run("default")
        assert second_http.events[0]["event_id"] == event_id
        assert second.status("default")["counts"]["accepted"] == 1
        attempts = second.db.execute("SELECT state FROM attempts WHERE account='default' ORDER BY attempt").fetchall()
        assert [row[0] for row in attempts] == ["acceptance_uncertain", "accepted"]
    finally: second.close()


def test_restart_during_submission_recovers_as_uncertain_with_same_uuid(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace)
    client = Imap(); worker = monitor(root, client, HttpFactory()); worker.run("default"); client.messages[2] = raw_message("Nova")
    document = McpConfiguration(root).email()
    mailbox = Mailbox("default", document["accounts"]["default"], document["defaults"], Connections(client))
    with worker.db:
        worker._discover("default", worker._state("default")["activation"], mailbox, rebaseline=False)
        row = worker.db.execute("SELECT reference,event_id FROM messages WHERE state='pending'").fetchone()
        worker._record_attempt("default", row[0], row[1], "submitting", None, {})
    worker.close()
    http = HttpFactory(); recovered = monitor(root, client, http)
    try:
        recovered.run("default")
        assert recovered.status("default")["duplicate_possible"] == 1
        assert http.events[0]["event_id"] == row[1]
    finally: recovered.close()


def test_message_failure_does_not_block_next_message_in_same_batch(tmp_path):
    root, workspace = roots(tmp_path); configured(root, workspace, page_size=2)
    client = Imap(); http = HttpFactory(); worker = monitor(root, client, http)
    try:
        worker.run("default"); client.messages.update({2: raw_message("Falha"), 3: raw_message("Sucesso")})
        original = client.fetch
        def fetch(ids, fields):
            if ids == [2] and fields == ["RFC822.SIZE"]: raise OSError("individual")
            return original(ids, fields)
        client.fetch = fetch
        result = worker.run("default")
        assert result["processed"] == 2 and len(http.events) == 1 and http.events[0]["prompt"].find("Sucesso") >= 0
        assert result["counts"]["retryable"] == 1 and result["counts"]["accepted"] == 1
    finally: worker.close()


class RetentionImap(Imap):
    def __init__(self, received_at):
        super().__init__()
        self.received_at = datetime.fromtimestamp(received_at, timezone.utc)
        self.removed = []
        self.marked = []

    def fetch(self, ids, fields):
        existing = [uid for uid in ids if uid in self.messages]
        if "INTERNALDATE" in fields:
            return {uid: {b"RFC822.SIZE": len(self.messages[uid]), b"INTERNALDATE": self.received_at} for uid in existing}
        return super().fetch(existing, fields)

    def has_capability(self, capability):
        return capability == "UIDPLUS"

    def delete_messages(self, ids, silent=False):
        self.marked.extend(ids)

    def uid_expunge(self, ids):
        assert ids == self.marked
        for uid in ids:
            del self.messages[uid]
        self.removed.extend(ids)
        self.marked.clear()


def policy_for(root, policy):
    config = McpConfiguration(root)
    data = config.email()
    settings = data["accounts"]["default"]["monitoring"]
    settings["retention"] = policy
    config.save_email(data)


@pytest.mark.parametrize(("policy", "delivery"), [({"mode": "after_turn"}, "confirmed"),
                                                      ({"mode": "after_days", "days": 2}, "suppressed")])
def test_retention_requires_verified_archive_and_terminal_receipt(tmp_path, monkeypatch, policy, delivery):
    root, workspace = roots(tmp_path)
    configured(root, workspace)
    now = [time.time()]
    client = RetentionImap(now[0] - 86400)
    events = []
    receipt = {"accepted": True, "execution": "running", "delivery": "not_attempted"}

    def gateway(_root, method, request):
        if method == "submit":
            events.append(request)
            return {"accepted": True, "event_id": request["event_id"]}
        assert method == "status" and request["event_id"] == events[0]["event_id"]
        return receipt

    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc", gateway)
    worker = monitor(root, client, HttpFactory(), lambda: now[0])
    try:
        worker.run("default")
        policy_for(root, policy)
        raw = raw_message("Documento", attachments=(("original.bin", b"bytes"),))
        client.messages[2] = raw
        summary = worker.run("default")
        assert summary["retention"] == {"waiting": 1}
        path = Path(events[0]["data"]["archive_path"])
        assert path.read_bytes() == raw and 2 in client.messages
        if policy["mode"] == "after_days":
            receipt.update(execution="completed", delivery=delivery)
            worker.run("default")
            assert 2 in client.messages

        receipt.update(execution="failed", delivery="confirmed")
        worker.run("default")
        assert 2 in client.messages
        receipt.update(execution="completed", delivery="failed")
        now[0] += 86401
        worker.run("default")
        assert 2 in client.messages

        receipt.update(delivery=delivery)
        path.write_bytes(b"corrupt")
        worker.run("default")
        assert 2 in client.messages
        assert worker.db.execute("SELECT reason FROM archives").fetchone()[0] == "archive_mismatch"
        path.write_bytes(raw)

        policy_for(root, {"mode": "keep"})
        worker.run("default")
        assert 2 in client.messages
        policy_for(root, policy)
        assert worker.run("default")["retention"] == {"removed": 1}
        assert client.removed == [2] and set(client.messages) == {1}
        assert path.read_bytes() == raw and len(events) == 1
        client.messages[3] = raw_message("Anexo fora do limite", attachments=(("grande.bin", b"x" * 1025),))
        assert worker.run("default")["retention"] == {"removed": 1, "protected": 1}
        assert client.removed == [2] and 3 in client.messages
        assert events[-1]["data"]["attachment_failures"]
    finally:
        worker.close()


def test_archived_message_survives_source_loss_rebaseline_and_retry(tmp_path, monkeypatch):
    root, workspace = roots(tmp_path)
    configured(root, workspace)
    policy_for(root, {"mode": "after_turn"})
    client = RetentionImap(1_800_000_000)
    events = []

    def gateway(_root, method, request):
        if method == "status":
            return {"accepted": True, "execution": "completed", "delivery": "suppressed"}
        events.append(request)
        if len(events) == 1:
            raise RpcError("Ingresso desabilitado.", "ingress_disabled")
        return {"accepted": True, "event_id": request["event_id"]}

    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc", gateway)
    worker = monitor(root, client, HttpFactory())
    try:
        worker.run("default")
        raw = raw_message("Sobrevive", attachments=(("prova.txt", b"original"),))
        client.messages[2] = raw
        assert worker.run("default")["counts"] == {"retryable": 1}
        attachment = Path(events[0]["data"]["attachments"][0]["path"])
        os.utime(attachment.parent, (worker.clock() - RETENTION_SECONDS - 1,) * 2)
        assert worker.purge() == 0
    finally:
        worker.close()

    del client.messages[2]
    worker = monitor(root, client, HttpFactory())
    try:
        assert worker.run("default", rebaseline=True)["counts"] == {"retryable": 1}
        assert worker.run("default")["retention"] == {"source_missing": 1}
        assert events[0]["event_id"] == events[1]["event_id"]
        assert Path(events[1]["data"]["archive_path"]).read_bytes() == raw
        assert client.removed == []
    finally:
        worker.close()


def test_pop_retention_verifies_original_before_committing_quit(tmp_path, monkeypatch):
    root, workspace = roots(tmp_path)
    configured(root, workspace, "pop3")
    policy_for(root, {"mode": "after_turn"})

    class RetentionPop(Pop):
        def __init__(self):
            super().__init__()
            self.deleted = []
            self.quits = 0

        def list(self, index):
            size = len(b"\r\n".join(self.messages[index - 1][1].splitlines()) + b"\r\n")
            return f"+OK {index} {size}".encode()

        def dele(self, index):
            self.deleted.append(index)

        def quit(self):
            self.quits += 1
            self.messages = [msg for index, msg in enumerate(self.messages, 1) if index not in self.deleted]

    client = RetentionPop()
    ready = False

    def gateway(_root, method, data):
        if method == "submit":
            return {"accepted": True, "event_id": data["event_id"]}
        return {"accepted": True, "execution": "completed" if ready else "pending", "delivery": "confirmed"}

    monkeypatch.setattr("onmyoji_daemon.mcp.email.monitor.monitor_rpc", gateway)
    worker = monitor(root, client, HttpFactory())
    try:
        worker.run("default")
        original = raw_message("Nova")
        client.messages.append(("new", original))
        worker.run("default")
        ready = True
        client.messages[1] = ("new", raw_message("Substituída"))
        worker.run("default")
        assert client.deleted == [] and client.quits == 0
        assert worker.db.execute("SELECT reason FROM archives").fetchone()[0] == "source_changed"
        client.messages[1] = ("new", original)
        assert worker.run("default")["retention"] == {"removed": 1}
        assert client.deleted == [2] and client.quits == 1 and len(client.messages) == 1
    finally:
        worker.close()
