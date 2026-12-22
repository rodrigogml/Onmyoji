"""Contratos de ativação das contas pelo portal, sem contactar provedores de e-mail."""
from contextlib import contextmanager
import json
import ssl
import tomllib

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.email import web
from onmyoji_daemon.mcp.email.contracts import EmailError
from onmyoji_daemon.mcp.email import web_monitoring
from .test_mcp_email import account, configure


@pytest.mark.parametrize("origin", ["https://painel.example.test:8443", None])
def test_remote_oauth_uses_one_callback_lookup_and_preserves_each_profile(tmp_path, monkeypatch, origin):
    value = account()
    for kind, host in (("incoming", "painel.example.test:8443"), ("smtp", "anterior.example.test")):
        value[kind]["auth"].update(mode="oauth2", provider="google", client_id="cliente-interno",
                                   callback_mode="remote", redirect_uri=f"https://{host}/oauth/mcp/email/callback")
    config = configure(tmp_path, {"conta": value})
    calls = []

    def active_origin(root):
        calls.append(root)
        return origin

    monkeypatch.setattr(web, "callback_origin", active_origin)
    view = web.dispatch(config, "status", {})["accounts"][0]
    assert calls == [tmp_path]
    assert "cliente-interno" not in json.dumps(view) and "anterior.example.test" not in json.dumps(view)
    for kind in ("incoming", "smtp"):
        auth = view[kind]["auth"]
        if origin:
            assert auth["callback_url"] == origin + "/oauth/mcp/email/callback"
            assert auth["redirect_matches"] is (kind == "incoming")
        else:
            assert auth["callback_url"] is None and "redirect_matches" not in auth
        edited = web.endpoint_from_form(kind, {**view[kind], "port": "", "redirect_uri": "alterada"},
                                        value[kind], value["address"], ["vault"])
        assert edited["auth"] == value[kind]["auth"]


def test_local_oauth_and_password_do_not_query_callbacks(tmp_path, monkeypatch):
    value = account()
    value["incoming"]["auth"].update(mode="oauth2", provider="google", client_id="cliente", callback_mode="local")
    config = configure(tmp_path, {"conta": value})
    monkeypatch.setattr(web, "callback_origin", lambda _: pytest.fail("Consulta indevida ao serviço Callbacks."))
    view = web.dispatch(config, "status", {})["accounts"][0]
    for kind in ("incoming", "smtp"):
        assert "callback_url" not in view[kind]["auth"]


def test_enable_only_saves_when_both_connections_pass(tmp_path, monkeypatch):
    """Uma falha em SMTP preserva o estado da conta mesmo quando IMAP funciona."""
    config = McpConfiguration(tmp_path)
    config.credentials_path.parent.mkdir(parents=True)
    config.credentials_path.write_text('[profiles.local]\nvault = "cofre"\n', encoding="utf-8")
    endpoint = {"host": "mail.example.test", "security": "tls", "credential_profile": "local",
                "credential_entry_path": "e-mail/conta"}
    web.dispatch(config, "create", {
        "revision": web.dispatch(config, "status", {})["revision"], "name": "conta",
        "address": "conta@example.test", "display_name": "Conta", "description": "Suporte",
        "incoming": {**endpoint, "protocol": "imap"}, "smtp": {**endpoint, "protocol": "smtp"},
    })
    payload = {"name": "conta", "revision": web.dispatch(config, "status", {})["revision"]}
    attempted = []
    fail_smtp = True

    @contextmanager
    def open_connection(_connection, kind):
        attempted.append(kind)
        if fail_smtp and kind == "smtp":
            raise ssl.SSLCertVerificationError("resposta interna")
        yield

    monkeypatch.setattr(web.Connections, "open", open_connection)
    assert web.dispatch(config, "test", payload) == {
        "connected": False, "message": "IMAP: conectado · SMTP: certificado TLS recusado.",
    }
    with pytest.raises(EmailError, match="SMTP: certificado TLS recusado"):
        web.dispatch(config, "enable", payload)
    assert not config.email()["accounts"]["conta"]["enabled"]
    fail_smtp = False
    web.dispatch(config, "enable", payload)
    assert config.email()["accounts"]["conta"]["enabled"]
    assert attempted == ["incoming", "smtp"] * 3


def test_monitor_editor_saves_shared_schedule_and_validates_web_options(tmp_path, monkeypatch):
    config = configure(tmp_path, {"conta": account()})
    owner, conversation = "a" * 64, "b" * 24
    calls = []

    def options(root, method, payload):
        calls.append((method, payload))
        return {"defaults": {"model": "modelo"}, "models": [{"id": "modelo", "reasoning_efforts": ["medium", "high"],
                  "service_tiers": [{"id": "priority", "label": "Rápida"}]}],
                "web_conversations": [{"id": conversation, "title": "Conversa de teste"}, {"id": "x" * 24, "title": "Arquivada", "archived": True}]}

    monkeypatch.setattr(web_monitoring, "monitor_rpc", options)
    monkeypatch.setattr(web_monitoring, "web_recipient", lambda _: {"id": owner, "username": "Admin"})
    data = web.dispatch(config, "monitor_editor", {"name": "conta"})
    assert data["web_recipient"] == "Admin" and data["web_conversations"] == [{"id": conversation, "title": "Conversa de teste"}]
    assert owner not in json.dumps(data)
    status = {"name": "conta", "revision": data["revision"]}
    form = {**status, "enabled": "1", "interval": "30M", "instructions": "Avalie as mensagens.\r\nAvise sobre prazos.",
            "thread_policy": "new", "channel_type": "web_existing", "conversation": conversation, "model": "modelo",
            "reasoning_effort": "high", "service_tier": "priority", "turn_access": "full", "filter_default": "block",
            "filter_rules": '[{"name":"Prazos","enabled":true,"subject_contains":"Prazo"}]'}
    with pytest.raises(EmailError, match="conversa Web ativa"):
        web.dispatch(config, "monitor_save", {**form, "conversation": "x" * 24})
    with pytest.raises(EmailError, match="esforço de raciocínio compatível"):
        web.dispatch(config, "monitor_save", {**form, "reasoning_effort": "xhigh"})
    with pytest.raises(EmailError, match="acesso do turno"):
        web.dispatch(config, "monitor_save", {**form, "turn_access": "unknown"})
    assert web.dispatch(config, "monitor_save", form)["message"] == "Checagem automática configurada."
    saved = config.email()["accounts"]["conta"]["monitoring"]
    path = tmp_path / "state/daemon/services/tasks/schedules/onmyoji-email-conta.toml"
    schedule = tomllib.loads(path.read_text(encoding="utf-8"))
    assert schedule["time"]["every_seconds"] == 1800
    assert saved["response_channel"] == {"type": "web_existing", "value": owner, "conversation": conversation}
    assert saved["instructions"] == "Avalie as mensagens.\nAvise sobre prazos."
    assert saved["turn_access"] == "full"
    with pytest.raises(EmailError, match="contas mudaram"):
        web.dispatch(config, "monitor_save", form)
    current = web.dispatch(config, "monitor_editor", {"name": "conta"})
    assert current["monitoring"]["response_channel"] == {"type": "web_existing", "conversation": conversation}
    assert current["monitoring"]["turn_access"] == "full"
    web.dispatch(config, "monitor_save", {**form, "revision": current["revision"], "interval": "2H", "turn_access": "restricted"})
    updated = config.email()["accounts"]["conta"]["monitoring"]
    assert updated["activated_at"] == saved["activated_at"]
    assert updated["turn_access"] == "restricted"
    assert tomllib.loads(path.read_text(encoding="utf-8"))["time"]["every_seconds"] == 7200
    current = web.dispatch(config, "monitor_editor", {"name": "conta"})
    web.dispatch(config, "monitor_save", {**form, "revision": current["revision"], "enabled": "0"})
    assert not path.exists()
    assert config.email()["accounts"]["conta"]["monitoring"]["filter"] == saved["filter"]
