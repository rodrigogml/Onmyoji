"""Consulta de franquia sem bloquear as requisições de conversa do Gateway."""
from __future__ import annotations

from dataclasses import dataclass, field
import hmac
import secrets
import threading
import time

from ..codex_app_server import CodexProtocolError
from ..codex_reset import window_reset_needed
from ..codex_usage import project_rate_limits
from .repository import WebConversationError
from .reset_credits import WebResetSelection, consume_reset_credit
from .usage_details import first_redeemable_credit, project_account, project_reset_details


_CACHE_SECONDS = 30
_FAILURE_CACHE_SECONDS = 2
_SELECTION_SECONDS = 300
_RPC_TIMEOUT = 8


def _unsupported(error: CodexProtocolError) -> bool:
    return error.definitive_rejection and error.rpc_code in {-32600, -32601}


@dataclass
class _UsageSnapshot:
    """Guarda os dados de conta e a seleção opaca na memória do Gateway."""

    public: dict
    account_status: str = "unavailable"
    email: str | None = None
    limits: dict | None = None
    key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    claimed: set[str] = field(default_factory=set)

    def selection(self, owner, *, now=None):
        if self.account_status != "connected" or not (self.account_id or self.email) or self.claimed:
            return None
        first = first_redeemable_credit(self.limits, now=now)
        if first is None:
            return None
        index, identifier = first
        reference = hmac.digest(self.key, f"{owner}:{index}:{identifier}".encode("utf-8"), "sha256").hex()
        return index, reference, identifier

    @property
    def account_id(self):
        value = self.limits.get("accountId") if self.limits is not None else None
        return value if isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() else None

    def detailed(self, owner, *, select=True):
        now = time.time()
        selection = self.selection(owner, now=now) if select else None
        references = {selection[0]: selection[1]} if selection is not None else {}
        return {**self.public, "account_status": self.account_status, "account_email": self.email,
                **project_reset_details(self.limits, references, now=now)}


def _snapshot(status, account_status="unavailable", email=None, limits=None):
    return _UsageSnapshot({"status": status, **project_rate_limits(limits)}, account_status, email, limits)


def _read_usage(client):
    try:
        account_state = client.request("account/read", {"refreshToken": False}, timeout=_RPC_TIMEOUT)
    except CodexProtocolError as error:
        if not _unsupported(error):
            raise
        account_state = {}
    account_status, email = project_account(account_state)
    if account_status in ("signed_out", "unsupported"):
        return _snapshot(account_status, account_status)

    try:
        response = client.request("account/rateLimits/read", {}, timeout=_RPC_TIMEOUT)
    except CodexProtocolError as error:
        return _snapshot("unsupported" if _unsupported(error) else "unavailable", account_status, email)
    snapshot = _snapshot("unavailable", account_status, email, response if isinstance(response, dict) else None)
    view = snapshot.public
    if view["buckets"] or view["available_reset_credits"] is not None or view["ordinary_usage_allowed"] is not None:
        view["status"] = "available"
    return snapshot


class WebCodexUsage:
    """Compartilha uma leitura em andamento e descarta snapshots de contas e processos antigos."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.snapshot = None
        self.loading = False
        self.cached_at = 0.0
        self.expires = 0.0
        self.selection_snapshot = None
        self.selection_epoch = None
        self.selection_expires = 0.0
        self.revision = 0
        self.epoch = None

    def invalidate(self):
        with self.lock:
            self.revision += 1
            self.snapshot = None
            self.selection_snapshot = None

    def _active_epoch(self):
        client = self.gateway.app_server
        return client.process_epoch if client is not None and client.running() else None

    def _load(self, revision):
        snapshot = _snapshot("unavailable")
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
                    ttl = _FAILURE_CACHE_SECONDS if snapshot.public["status"] == "unavailable" else _CACHE_SECONDS
                    self.cached_at = time.monotonic()
                    self.expires = self.cached_at + ttl
                self.loading = False

    def _detailed(self, snapshot, owner):
        selected = self.selection_snapshot
        if selected is not None and selected.claimed and self.selection_epoch == self.epoch:
            return snapshot.detailed(owner, select=False)
        self.selection_snapshot = snapshot
        self.selection_epoch = self.epoch
        self.selection_expires = self.cached_at + _SELECTION_SECONDS
        return snapshot.detailed(owner)

    def public(self, *, details=False, owner=""):
        with self.lock:
            epoch = self._active_epoch()
            now = time.monotonic()
            selected = self.selection_snapshot
            if selected is not None and not selected.claimed and (self.selection_epoch != epoch or now >= self.selection_expires):
                self.selection_snapshot = None
            if self.snapshot is not None and now < self.expires and self.epoch == epoch:
                return self._detailed(self.snapshot, owner) if details else self.snapshot.public
            if not self.loading:
                self.snapshot = None
                self.loading = True
                threading.Thread(target=self._load, args=(self.revision,), daemon=True, name="web-codex-usage").start()
        loading = _snapshot("loading")
        return loading.detailed(owner) if details else loading.public

    def redeem(self, owner, reference):
        """Reivindica uma seleção da sessão e consome apenas após revalidar a conta."""
        with self.lock:
            snapshot, epoch = self.selection_snapshot, self.selection_epoch
            if snapshot is None or time.monotonic() >= self.selection_expires or self._active_epoch() != epoch:
                raise WebConversationError("reset_selection_stale", "Consulte os cupons novamente antes de confirmar.")
            first = snapshot.selection(owner)
            if first is None or not hmac.compare_digest(first[1], reference):
                raise WebConversationError("reset_selection_stale", "O cupom selecionado deixou de ser o primeiro disponível nesta consulta.")
            identifier = first[2]
            allowed, reason = window_reset_needed(snapshot.limits)
            if not allowed:
                raise WebConversationError("reset_not_eligible", reason)
            snapshot.claimed.add(identifier)
            revision = self.revision
            selection = WebResetSelection(credit_id=identifier, epoch=epoch, account_id=snapshot.account_id,
                                          account_email=snapshot.email)

        def still_current():
            with self.lock:
                return self.selection_snapshot is snapshot and self.revision == revision and self._active_epoch() == epoch

        invalidate = True
        try:
            return consume_reset_credit(self.gateway, selection, still_current=still_current)
        except WebConversationError as error:
            if error.code == "reset_busy":
                invalidate = False
                with self.lock:
                    snapshot.claimed.discard(identifier)
            raise
        finally:
            if invalidate:
                self.invalidate()
