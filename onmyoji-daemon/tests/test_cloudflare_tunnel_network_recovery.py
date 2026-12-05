"""Troca de endereço de transporte com subprocessos e sockets de loopback."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event
import time
from unittest.mock import Mock, call

from onmyoji_daemon.cloudflare_tunnel import TunnelService
from onmyoji_daemon.cloudflare_tunnel import process as process_module
from onmyoji_daemon.cloudflare_tunnel import service as service_module
from onmyoji_daemon.cloudflare_tunnel.connector_recovery import ConnectorRecovery


# O endereço de saída é escolhido a cada partida. O conector antigo segue
# ativo com o socket obsoleto, enquanto o novo endereço já pode ser usado.
CONNECTOR_SCRIPT = """
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from select import select
import socket
import sys


class ReadinessHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/ready':
            self.send_error(404)
            return
        readable, _, _ = select([transport], [], [], 0)
        status = 503 if readable else 200
        body = json.dumps({'status': status, 'readyConnections': int(status == 200)}).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


source_ip = Path(sys.argv[1]).read_text(encoding='utf-8')
edge = ('127.0.0.1', int(sys.argv[2]))
with socket.create_connection(edge, timeout=3, source_address=(source_ip, 0)) as transport:
    host, port = sys.argv[3].rsplit(':', 1)
    with HTTPServer((host, int(port)), ReadinessHandler) as server:
        server.serve_forever()
"""


def wait_for_readiness(port: int, expected: int) -> None:
    """Aguarda a resposta HTTP do conector dentro de um limite fixo."""
    deadline = time.monotonic() + 5
    status = None
    while time.monotonic() < deadline:
        connection = HTTPConnection("127.0.0.1", port, timeout=0.2)
        try:
            connection.request("GET", "/ready")
            response = connection.getresponse()
            status = response.status
            response.read()
            if status == expected:
                return
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(0.01)
    raise AssertionError(f"/ready retornou {status}; esperado {expected} na porta {port}.")


def test_gateway_tunnel_recovers_after_address_change_with_child_still_running(tmp_path, monkeypatch):
    """Mantém o wrapper ativo e troca apenas o conector após a carência."""
    script = tmp_path / "connector.py"
    script.write_text(CONNECTOR_SCRIPT, encoding="utf-8")
    source_ip = tmp_path / "source-ip.txt"
    python = str(Path(sys.executable).resolve())
    popen = subprocess.Popen

    def launch_connector(command, *args, **kwargs):
        if command[0] == python and command[1:2] == ["tunnel"]:
            metrics = command[command.index("--metrics") + 1]
            command = [python, "-B", str(script), str(source_ip), str(edge_port), metrics]
        return popen(command, *args, **kwargs)

    with socket.socket() as edge:
        edge.bind(("127.0.0.1", 0))
        edge.listen()
        edge.settimeout(5)
        edge_port = edge.getsockname()[1]
        source_ip.write_text("127.0.0.1", encoding="utf-8")

        monkeypatch.setattr(process_module.subprocess, "Popen", launch_connector)
        monkeypatch.setattr(service_module, "CONNECTOR_HEALTH_INTERVAL", 0.05)
        monkeypatch.delenv("ONMYOJI_SUPERVISOR_PID", raising=False)
        credentials = Mock()
        credentials.password_exists.return_value = True
        credentials.resolve.return_value = "test-api-token"
        client = Mock()
        client.tunnel_token.return_value = "test-connector-token"
        monkeypatch.setattr(service_module, "CloudflareClient", Mock(return_value=client))

        data_dir = tmp_path / "configs" / "daemon" / "services" / "cloudflare-tunnel"
        ca = tmp_path / "gateway-ca.pem"
        ca.write_text("test-ca", encoding="utf-8")
        origin = {"gateway_url": "https://localhost:39390", "ca_file": str(ca)}
        original_ready, transport_lost, replacement_ready = Event(), Event(), Event()
        recovery = ConnectorRecovery(grace_seconds=1)
        observe = recovery.observe

        def observe_transport(connected: bool, now: float) -> bool:
            replace = observe(connected, now)
            if connected:
                (replacement_ready if transport_lost.is_set() else original_ready).set()
            elif original_ready.is_set():
                transport_lost.set()
            return replace

        monkeypatch.setattr(recovery, "observe", observe_transport)
        tunnel = TunnelService(tmp_path, data_dir, credentials)
        tunnel.recovery = recovery
        try:
            tunnel.configuration.configure({
                "account_id": "account", "zone_id": "zone", "hostname": "akuma.example.com",
                "tunnel_id": "existing", "credential_profile": "vault", "credential_entry_path": "Tunnel",
                "cloudflared_executable": python, "provisioned_gateway_url": origin["gateway_url"],
                "provisioned_ca_file": origin["ca_file"], **origin,
            })
            definition = tunnel.configuration.settings()
            operation = tunnel.rpc("cloudflare-tunnel.activate", origin)
            tunnel.operations.worker.join(timeout=5)
            result = tunnel.rpc("cloudflare-tunnel.operations.status", {"operation_id": operation["operation_id"]})
            assert result["state"] == "succeeded", result

            connector = tunnel.process
            assert connector is not None and connector.process is not None
            original = connector.process
            connection, original_address = edge.accept()
            with connection:
                assert original_address[0] == "127.0.0.1"
                wait_for_readiness(connector.metrics_port, 200)
                assert original_ready.wait(timeout=5), "O monitor não reconheceu o conector original."
                source_ip.write_text("127.0.0.2", encoding="utf-8")
                connection.shutdown(socket.SHUT_RDWR)

            wait_for_readiness(connector.metrics_port, 503)
            assert transport_lost.wait(timeout=5), "O monitor não observou a perda do transporte."
            assert original.poll() is None
            state = tunnel.rpc("cloudflare-tunnel.status", {})
            assert state["pid"] == original.pid and state["running"] and not state["connected"]
            assert state["readiness"] == "no_connections" and state["ready_connections"] == 0

            recovered, recovered_address = edge.accept()
            with recovered:
                assert recovered_address[0] == "127.0.0.2"
                assert replacement_ready.wait(timeout=5), "O monitor não reconheceu o conector substituto."
                replacement = tunnel.process
                assert replacement is not None and replacement is not connector
                wait_for_readiness(replacement.metrics_port, 200)
                state = tunnel.rpc("cloudflare-tunnel.status", {})
                assert state["pid"] != original.pid and state["running"] and state["connected"]
                assert state["readiness"] == "ready" and state["ready_connections"] == 1
                assert original.poll() is not None
                assert state["activated"] and not tunnel.failed.is_set() and not tunnel.stopped.is_set()
                assert tunnel.configuration.settings() == definition
                assert client.mock_calls == [call.tunnel_token("account", "existing")]
        finally:
            tunnel.close()
            tunnel.monitor.join(timeout=5)
        assert not tunnel.monitor.is_alive()
