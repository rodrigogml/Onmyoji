"""Contratos administrativos do Gateway e Tunnel independentes de Mini Apps."""
from __future__ import annotations

import json

import pytest

from onmyoji_daemon import cli
from onmyoji_daemon.mcp.publication.tools import PublicationMcpError, PublicationToolRegistry
from onmyoji_daemon.rpc import RpcError


@pytest.mark.parametrize("command", [["mini-apps", "tunnel", "status"], ["cloudflare-tunnel", "status"], ["publication-migrate", "inspect"]])
def test_cli_removes_legacy_tunnel_subcommand(command):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--onmyoji-root", ".", *command])
    assert stopped.value.code == 2


def test_cli_gateway_configuration_includes_confirmation(monkeypatch, capsys):
    monkeypatch.setattr(cli, "endpoint", lambda _root: ("127.0.0.1", 1234, "private"))
    calls = []
    monkeypatch.setattr(cli, "call", lambda *args, **kwargs: calls.append((args[3], args[4])) or {"restart_required": True})
    assert cli.main(["--onmyoji-root", ".", "gateway", "configure", "--values", '{"http_port":39400}', "--confirm"]) == 0
    assert calls == [("gateway.configure", {"http_port": 39400, "confirm": True})]
    assert "private" not in capsys.readouterr().out


@pytest.mark.parametrize("values", ["null", "[]", "{invalid"])
def test_cli_rejects_invalid_gateway_configuration_before_rpc(monkeypatch, values, capsys):
    monkeypatch.setattr(cli, "endpoint", lambda _root: ("127.0.0.1", 1234, "private"))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--onmyoji-root", ".", "gateway", "configure", "--values", values])
    assert stopped.value.code == 2
    assert "Traceback" not in capsys.readouterr().err


def test_mcp_exposes_only_catalog_management_and_gateway(tmp_path):
    tools = {item["name"]: item for item in PublicationToolRegistry(tmp_path).definitions()}
    assert {"gateway.status", "gateway.listeners_restore", "cloudflare_management.list_tunnels", "cloudflare_management.operation_status"} <= tools.keys()
    assert "cloudflare_management.save_tunnel" not in tools
    assert not any(name.startswith("cloudflare.") for name in tools)
    assert not any(name.startswith("cloudflare_tunnel.") for name in tools)
    assert "confirm" in tools["gateway.configure"]["input_schema"]["required"]


def test_mcp_requires_confirmation_and_rejects_unknown_arguments(tmp_path):
    registry = PublicationToolRegistry(tmp_path)
    with pytest.raises(PublicationMcpError, match="confirm=true"):
        registry.call("gateway.listeners_remove", {"path_prefix": "a"})
    with pytest.raises(PublicationMcpError, match="desconhecidos"):
        registry.call("gateway.status", {"owner": "another"})


def test_mcp_operation_errors_do_not_expose_transport_details(tmp_path):
    def rpc(*_args, **_kwargs): raise RuntimeError("token=private-code")
    registry = PublicationToolRegistry(tmp_path, rpc=rpc, endpoint_reader=lambda _root: ("127.0.0.1", 1, "private"))
    with pytest.raises(PublicationMcpError) as failed:
        registry.call("cloudflare_management.status", {})
    assert "private" not in str(failed.value)


def test_mcp_preserves_structured_conflict_without_arbitrary_remote_details(tmp_path):
    def rpc(*_args, **_kwargs): raise RpcError("Namespace reservado.", "prefix_conflict", {"path_prefix": "a", "token": "must-not-return"})
    registry = PublicationToolRegistry(tmp_path, rpc=rpc, endpoint_reader=lambda _root: ("127.0.0.1", 1, "private"))
    with pytest.raises(PublicationMcpError) as failed:
        registry.call("gateway.listeners_restore", {"path_prefix": "a", "owner": "mini-apps", "confirm": True})
    assert failed.value.as_dict()["code"] == "prefix_conflict"
    assert failed.value.as_dict()["details"] == {"path_prefix": "a"}
    assert "must-not-return" not in str(failed.value.as_dict())


def test_cli_preserves_structured_domain_error(monkeypatch, capsys):
    monkeypatch.setattr(cli, "endpoint", lambda _root: ("127.0.0.1", 1234, "private"))
    monkeypatch.setattr(cli, "call", lambda *_args, **_kwargs: (_ for _ in ()).throw(RpcError("Namespace reservado.", "prefix_conflict", {"path_prefix": "a"})))
    assert cli.main(["--onmyoji-root", ".", "gateway", "listeners", "restore", "a", "--owner", "mini-apps", "--confirm"]) == 2
    assert json.loads(capsys.readouterr().err) == {"error": {"code": "prefix_conflict", "message": "Namespace reservado.", "details": {"path_prefix": "a"}}}
