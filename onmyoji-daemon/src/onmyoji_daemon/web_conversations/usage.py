"""Consulta de franquia sem bloquear as requisições de conversa do Gateway."""
from __future__ import annotations

import threading
import time

from ..codex_app_server import CodexProtocolError
from ..codex_usage import project_rate_limits


_CACHE_SECONDS = 30
_FAILURE_CACHE_SECONDS = 2
_RPC_TIMEOUT = 8


def _unsupported(error: CodexProtocolError) -> bool:
    return error.definitive_rejection and error.rpc_code in {-32600, -32601}


def _read_usage(client):
    try:
        account_state = client.request("account/read", {"refreshToken": False}, timeout=_RPC_TIMEOUT)
    except CodexProtocolError as error:
        if not _unsupported(error):
            raise
        account_state = {}
    if isinstance(account_state, dict):
        account = account_state.get("account")
        if isinstance(account, dict) and account.get("type") in ("apiKey", "amazonBedrock"):
            return {"status": "unsupported", **project_rate_limits(None)}
        if "account" in account_state and account is None:
            requires_auth = account_state.get("requiresOpenaiAuth")
            if requires_auth is True:
                return {"status": "signed_out", **project_rate_limits(None)}
            if requires_auth is False:
                return {"status": "unsupported", **project_rate_limits(None)}

    try:
        response = client.request("account/rateLimits/read", {}, timeout=_RPC_TIMEOUT)
    except CodexProtocolError as error:
        if not _unsupported(error):
            raise
        return {"status": "unsupported", **project_rate_limits(None)}
    snapshot = project_rate_limits(response)
    available = (snapshot["buckets"] or snapshot["available_reset_credits"] is not None
                 or snapshot["ordinary_usage_allowed"] is not None)
    return {"status": "available" if available else "unavailable", **snapshot}


class WebCodexUsage:
    """Compartilha uma leitura em andamento e descarta snapshots de contas e processos antigos."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.snapshot = None
        self.loading = False
        self.expires = 0.0
        self.revision = 0
        self.epoch = None

    def invalidate(self):
        with self.lock:
            self.revision += 1
            self.snapshot = None

    def _active_epoch(self):
        client = self.gateway.app_server
        return client.process_epoch if client is not None and client.running() else None

    def _load(self, revision):
        snapshot = {"status": "unavailable", **project_rate_limits(None)}
        epoch = None
        try:
            if not self.gateway.stop_event.is_set():
                client = self.gateway.app_server
                if client is None or not client.running():
                    client = self.gateway._app_client()
                epoch = client.process_epoch
                snapshot = _read_usage(client)
        except (OSError, RuntimeError, ValueError):
            pass  # A Web UI recebe um estado estável e nenhum detalhe do App Server.
        finally:
            with self.lock:
                if revision == self.revision and epoch == self._active_epoch():
                    self.snapshot = snapshot
                    self.epoch = epoch
                    ttl = _FAILURE_CACHE_SECONDS if snapshot["status"] == "unavailable" else _CACHE_SECONDS
                    self.expires = time.monotonic() + ttl
                self.loading = False

    def public(self):
        with self.lock:
            if self.snapshot is not None and time.monotonic() < self.expires and self.epoch == self._active_epoch():
                return self.snapshot
            if not self.loading:
                self.snapshot = None
                self.loading = True
                threading.Thread(target=self._load, args=(self.revision,), daemon=True, name="web-codex-usage").start()
        return {"status": "loading", **project_rate_limits(None)}
