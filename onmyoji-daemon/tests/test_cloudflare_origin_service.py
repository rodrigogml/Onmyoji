"""Vínculo da origem, recusa TCP e partida pelo gerenciador Windows."""
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.management.health import check_http
from onmyoji_daemon.cloudflare_tunnel.management.origin_service import start_stopped_service, validate_service_binding


def test_probe_identifies_a_local_port_that_refuses_connections():
    with socket.socket() as origin:
        origin.bind(("127.0.0.1", 0))
        port = origin.getsockname()[1]
        result = check_http(f"http://127.0.0.1:{port}", "Origem")
    assert result["state"] == "error"
    assert result["error_code"] == "tcp_connection_refused"


@pytest.mark.parametrize(("url", "name"), [
    ("http://192.168.1.8:8000", "Backend"), ("http://localhost:8000", "Backend"),
    ("http://127.0.0.1:8000", "cmd.exe /c other"), ("", "Backend"),
])
def test_binding_rejects_nonlocal_destinations_and_invalid_names(url, name):
    with pytest.raises(TunnelError) as caught:
        validate_service_binding(url, name)
    assert caught.value.code == "invalid_origin_service"


@pytest.mark.parametrize(("states", "expected", "starts"), [
    ([1, 1], "start_requested", True), ([4], "running", False),
    ([2], "pending", False), ([1, 4], "pending", False),
])
def test_origin_recovery_only_starts_a_service_still_stopped(monkeypatch, states, expected, starts):
    scm = SimpleNamespace(SC_MANAGER_CONNECT=1, SERVICE_QUERY_STATUS=4, SERVICE_START=16,
                          SERVICE_STOPPED=1, SERVICE_RUNNING=4, error=OSError)
    scm.OpenSCManager = Mock(return_value=Mock())
    scm.OpenService = Mock(return_value=Mock())
    scm.QueryServiceStatus = Mock(side_effect=[(0, state) for state in states])
    scm.StartService = Mock()
    monkeypatch.setitem(sys.modules, "win32service", scm)

    assert start_stopped_service("Backend") == expected
    if starts:
        scm.StartService.assert_called_once_with(scm.OpenService.return_value, None)
    else:
        scm.StartService.assert_not_called()


def test_origin_service_failure_exposes_the_windows_error_category(monkeypatch):
    denied = OSError()
    denied.winerror = 5
    scm = SimpleNamespace(SC_MANAGER_CONNECT=1, error=OSError, OpenSCManager=Mock(side_effect=denied))
    monkeypatch.setitem(sys.modules, "win32service", scm)
    assert start_stopped_service("Backend") == "access_denied"
