"""OAuth remoto limitado às integrações MCP registradas."""
from __future__ import annotations

import json
import sqlite3
import urllib.parse
from contextlib import closing

import pytest

from onmyoji_daemon.mcp.oauth_broker import BTG_CALLBACK_PATH, BTG_INTEGRATION, McpOAuthBroker, OAuthError
from onmyoji_daemon.state_layout import StateLayoutError, migrate


class Adapter:
    def __init__(self, root):
        self.root = root
        self.binding = "configuration-v1"
        self.calls = []

    def __call__(self, integration, profile, action, **values):
        self.calls.append((integration, profile, action, values))
        if action == "describe":
            return {"issuer": "https://id.example.com", "authorizationEndpoint": "https://id.example.com/authorize", "redirectUri": "https://apps.example.com" + BTG_CALLBACK_PATH, "storage_root": str(self.root / "state" / "mcp" / "btg-empresas"), "binding": self.binding, "requireIssuer": True}
        if action == "start":
            return {"authorizationUrl": "https://id.example.com/authorize?" + urllib.parse.urlencode({"state": values["state"], "redirect_uri": values["redirectUri"], "response_type": "code"}), "expiresIn": 600}
        if action == "complete": return {"authenticated": True}
        if action == "cancel": return {"cancelled": True}
        raise AssertionError(action)


@pytest.fixture
def broker(tmp_path):
    root = tmp_path / "code"; root.mkdir()
    service = McpOAuthBroker(root, lambda: "https://apps.example.com")
    adapter = Adapter(root); service.adapter = adapter
    return service, adapter


def callback_query(session):
    values = urllib.parse.parse_qs(urllib.parse.urlsplit(session["authorizationUrl"]).query)
    return {"state": values["state"], "code": ["private-code"], "iss": ["https://id.example.com"]}


def test_btg_uses_its_own_callback_and_unknown_integrations_are_rejected(broker):
    service, _ = broker
    session = service.start(BTG_INTEGRATION, "company", True)
    assert session["callbackUrl"] == "https://apps.example.com" + BTG_CALLBACK_PATH
    assert service.callback(BTG_INTEGRATION, callback_query(session)) == session["sessionId"]
    assert service.status(session["sessionId"])["integration"] == BTG_INTEGRATION
    with pytest.raises(OAuthError): service.start("other", "company", True)


def test_start_rejects_a_new_publication_before_creating_a_session(broker):
    service, adapter = broker
    with pytest.raises(OAuthError) as caught:
        service.start(BTG_INTEGRATION, "company", True, expected_callback="https://old.example.com" + BTG_CALLBACK_PATH)
    assert caught.value.code == "callback_changed"
    assert service.active(BTG_INTEGRATION, "company") is None
    assert [action for _, _, action, _ in adapter.calls] == ["describe"]


def test_oauth_state_is_stored_in_state_and_never_keeps_code(broker):
    service, _ = broker
    session = service.start(BTG_INTEGRATION, "company", True)
    service.callback(BTG_INTEGRATION, callback_query(session))
    with sqlite3.connect(service.path) as con:
        stored = json.dumps(con.execute("SELECT * FROM authorization").fetchall())
    assert service.path.is_relative_to(service.root / "state")
    assert "private-code" not in stored


def test_pending_session_in_legacy_database_survives_move_to_callbacks(broker, tmp_path):
    """Uma atualização conserva o state já enviado ao provedor no banco anterior."""
    service, _ = broker
    session = service.start(BTG_INTEGRATION, "company", True)
    upgraded_root = tmp_path / "upgraded"
    legacy = upgraded_root / "configs/daemon/services/mini-apps/oauth/sessions.sqlite3"
    legacy.parent.mkdir(parents=True)
    with closing(sqlite3.connect(service.path)) as source, closing(sqlite3.connect(legacy)) as destination:
        source.backup(destination)

    with pytest.raises(StateLayoutError, match="Conclua a migração"):
        McpOAuthBroker(upgraded_root, lambda: "https://apps.example.com")
    migrate(upgraded_root)
    migrated = McpOAuthBroker(upgraded_root, lambda: ("https://portal.example.com", "https://apps.example.com"))
    migrated.adapter = Adapter(upgraded_root)
    assert migrated.path == upgraded_root / "state/daemon/services/callbacks/oauth/sessions.sqlite3"
    assert not legacy.exists()
    assert migrated.status(session["sessionId"])["status"] == "awaiting"
    with pytest.raises(OAuthError, match="Origem do retorno OAuth divergente"):
        migrated.callback(BTG_INTEGRATION, callback_query(session), observed_origin="https://portal.example.com")
    assert migrated.callback(BTG_INTEGRATION, callback_query(session), observed_origin="https://apps.example.com") == session["sessionId"]
    assert migrated.status(session["sessionId"])["status"] == "completed"


def test_callback_is_single_use_and_cancellation_requires_confirmation(broker):
    service, _ = broker
    session = service.start(BTG_INTEGRATION, "company", True)
    with pytest.raises(OAuthError): service.cancel(session["sessionId"], False, BTG_INTEGRATION, "company")
    assert service.cancel(session["sessionId"], True, BTG_INTEGRATION, "company")["status"] == "cancelled"
    with pytest.raises(OAuthError): service.callback(BTG_INTEGRATION, callback_query(session))
