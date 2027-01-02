"""Executa o painel HTTPS como serviço filho do supervisor."""

from __future__ import annotations

import argparse
from ipaddress import ip_address
from pathlib import Path
import threading

if __package__:
    from . import start as panel
else:
    import start as panel

from onmyoji_daemon.gateway.component.tls import ensure_material
from onmyoji_daemon.rpc import RpcError, RpcServer
from onmyoji_daemon.state_layout import service_tls_path
from onmyoji_daemon.web_panel_config import PanelServiceConfig


def main(argv: list[str] | None = None) -> int:
    """Aguarda a contenção do processo antes de iniciar PHP e aceitar tráfego."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--onmyoji-root", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    root = args.onmyoji_root.resolve()
    if root != panel.ROOT:
        parser.error("O painel supervisionado deve pertencer à mesma instância.")

    activated = threading.Event()
    online = threading.Event()
    stopped = threading.Event()

    def handle(method, _params):
        if method == "ping":
            return {"service": "web-ui", "ready": online.is_set()}
        if method == "web-ui.activate":
            activated.set()
            return {"state": "accepted"}
        if method == "shutdown":
            stopped.set()
            activated.set()
            return {"state": "stopping"}
        raise RpcError("Operação desconhecida do painel.", "unknown_method")

    server = RpcServer(args.host, args.port, args.token, handle)

    def serve_rpc():
        try:
            server.serve_forever(stopped)
        finally:
            stopped.set()
            activated.set()

    worker = threading.Thread(target=serve_rpc, name="web-ui-rpc", daemon=True)
    worker.start()
    try:
        if not activated.wait(12):
            raise panel.PanelLaunchError("O supervisor não ativou o painel HTTPS.")
        if stopped.is_set():
            return 0
        config = PanelServiceConfig.load(root)
        certificate, key = config.certificate, config.key
        if certificate is None:
            _, certificate, key = ensure_material(service_tls_path(root, "web-ui"))
        php = panel.find_php(root)
        if php is None:
            raise panel.PanelLaunchError("PHP CLI compatível não encontrado.")
        panel._serve(php, ip_address("127.0.0.1"), config.port, panel._tls_context(certificate, key),
                     "localhost", certificate=certificate, stopped=stopped, online=online)
    except (panel.PanelLaunchError, OSError, ValueError) as error:
        panel._launcher_message(str(error), error=True)
        return 1
    finally:
        stopped.set()
        server.close()
        worker.join(timeout=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
