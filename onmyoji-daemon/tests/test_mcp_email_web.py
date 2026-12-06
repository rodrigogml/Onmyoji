"""Contratos de ativação das contas pelo portal, sem contactar provedores de e-mail."""
from contextlib import contextmanager
import ssl

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.email import web
from onmyoji_daemon.mcp.email.contracts import EmailError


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
