"""Entrada do serviço de callbacks supervisionado pelo daemon."""
from __future__ import annotations

import argparse
import threading
from pathlib import Path

from ..registry import CALLBACKS_HTTPS_PORT
from ..rpc import RpcServer
from .service import CallbacksService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--onmyoji-root", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--http-port", type=int, default=CALLBACKS_HTTPS_PORT)
    args = parser.parse_args(argv)
    service = CallbacksService(args.onmyoji_root, args.data_dir, args.http_port)
    stopped = threading.Event()

    def handler(method, params):
        if method == "ping":
            return {"service": "callbacks", "state": "running", "ready": service.http_ready}
        if method == "shutdown":
            stopped.set()
            return {"state": "stopping"}
        return service.rpc(method, params)

    try:
        service.start_http()
        server = RpcServer(args.host, args.port, args.token, handler)
        try:
            server.serve_forever(stopped)
        finally:
            server.close()
    finally:
        service.stop_http()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
