"""Entrada do serviço de gestão Cloudflare administrado pelo Supervisor."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ...rpc import RpcServer
from .service import CloudflareManagementService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--onmyoji-root", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1"])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger(__package__).setLevel(logging.INFO)
    service = CloudflareManagementService(args.onmyoji_root)

    def handler(method, params):
        if method == "ping":
            return {"service": "cloudflare-management", "state": "running"}
        if method == "shutdown":
            service.stopped.set()
            return {"state": "stopping"}
        return service.rpc(method, params)

    server = RpcServer(args.host, args.port, args.token, handler)
    try:
        server.serve_forever(service.stopped)
    finally:
        service.close()
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
