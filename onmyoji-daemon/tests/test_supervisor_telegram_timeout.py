"""Prazos do transporte RPC encaminhado pelo supervisor, sem rede ou espera."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from onmyoji_daemon import supervisor as supervisor_module
from onmyoji_daemon.supervisor import Supervisor


@pytest.mark.parametrize("method,service_name,expected_timeout,forwarded_method", [
    ("telegram.outbound.send_location", "telegram", 120, None),
    ("telegram.reply.send_location", "telegram", 120, None),
    ("telegram.outbound.send", "telegram", 120, None),
    ("telegram.status", "telegram", 5, None),
    ("telegram.channels.list", "telegram", 5, None),
    ("mini-apps.oauth.start", "callbacks", 200, "callbacks.oauth.start"),
    ("mini-apps.oauth.status", "callbacks", 200, "callbacks.oauth.status"),
    ("mini-apps.oauth.cancel", "callbacks", 200, "callbacks.oauth.cancel"),
    ("callbacks.oauth.start", "callbacks", 200, None),
    ("mini-apps.status", "mini-apps", 5, None),
])
def test_handle_forwards_rpc_with_operation_timeout(tmp_path, monkeypatch, method, service_name, expected_timeout, forwarded_method):
    """O prazo chega ao transporte real de ``_call_service``, sem alterar payload ou resultado."""
    monkeypatch.setattr(supervisor_module, "free_port", lambda: 39900)
    monkeypatch.setattr(supervisor_module, "RpcServer", lambda *_args, **_kwargs: SimpleNamespace(port=39900))
    supervisor = Supervisor(tmp_path)
    service = supervisor.services[service_name]
    service.process = SimpleNamespace(poll=lambda: None)
    service.port, service.token = 39901, "child-service-token"
    payload = {"contract_test": "forwarded"}
    receipt = {"contract_test": "reply"}
    calls = []

    def transport(host, port, token, operation, params, *, timeout):
        calls.append((host, port, token, operation, params, timeout))
        return receipt

    monkeypatch.setattr(supervisor_module, "call", transport)

    assert supervisor.handle(method, payload) is receipt
    assert calls == [("127.0.0.1", 39901, "child-service-token", forwarded_method or method, payload, expected_timeout)]
    assert calls[0][4] is payload
