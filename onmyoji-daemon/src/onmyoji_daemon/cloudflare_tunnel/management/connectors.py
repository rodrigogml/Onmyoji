"""Processos cloudflared externos supervisionados individualmente."""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from ...mcp.credentials import KeePassCredentialResolver
from ..client import CloudflareHTTPError
from ..connector_recovery import ConnectorRecovery
from ..exception import TunnelError
from ..installer import managed_cloudflared_removal_lock, runtime_cloudflared_path
from ..process import TunnelProcess
from .catalog import CloudflareManagementCatalog
from .remote import credential_client


logger = logging.getLogger(__name__)


def executable_status(catalog: CloudflareManagementCatalog) -> dict[str, Any]:
    """Consulta o executável disponível para os conectores do catálogo."""
    settings = catalog.executable_configuration.settings()
    executable = str(settings.get("cloudflared_executable") or "cloudflared")
    found = runtime_cloudflared_path(executable, root=catalog.root)
    return {"cloudflared_executable": executable, "cloudflared_resolved": found, "cloudflared_available": bool(found),
            "managed_version": str(settings.get("managed_version") or "")}


@dataclass
class Connector:
    process: TunnelProcess | None = None
    launching: bool = False
    removing: bool = False
    replace_unready: bool = False
    recovery: ConnectorRecovery = field(default_factory=ConnectorRecovery)
    lifecycle: threading.Lock = field(default_factory=threading.Lock, repr=False)
    executable: str = ""
    token: str = field(default="", repr=False)
    token_identity: tuple[str, ...] = field(default=(), repr=False)
    token_reused: bool = False
    observed: dict[str, Any] = field(default_factory=dict)


class Connectors:
    """Reconcilia somente os processos locais a partir da definição persistente."""

    def __init__(self, catalog: CloudflareManagementCatalog, credentials: KeePassCredentialResolver, stopped: threading.Event):
        self.catalog, self.credentials, self.stopped = catalog, credentials, stopped
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.activated = threading.Event()
        self.workers: dict[str, Connector] = {}
        self.registered_ready: dict[str, str] = {}
        self.worker = threading.Thread(target=self._monitor, daemon=True, name="onmyoji-cloudflare-connectors")
        self.worker.start()

    def status(self, tunnel: str) -> dict[str, Any]:
        with self.lock:
            item = self.workers.get(tunnel)
            return {"running": False, "connected": False, "pid": None, "last_error": None,
                    "executable": "", "restart_pending": False, "launching": bool(item and item.launching),
                    "recovery": item.recovery.status(time.monotonic()) if item is not None else None,
                    **(item.observed if item is not None else {})}

    def stop(self, tunnel: str) -> None:
        with self.lock:
            item = self.workers.get(tunnel)
            if item is None:
                return
            item.removing = True
        self._remove(tunnel, item)

    def _remove(self, tunnel: str, item: Connector) -> None:
        with item.lifecycle:
            with self.lock:
                if self.workers.get(tunnel) is not item:
                    return
                process = item.process
            try:
                if process is not None:
                    process.stop()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                with self.lock:
                    item.removing = False
                raise
            with self.lock:
                self.workers.pop(tunnel)

    def release_executable(self, executable: Path) -> None:
        """Libera um executável em troca sem alterar as definições do catálogo.

        O chamador mantém o lock do executável até terminar a alteração. A
        reconciliação retoma os conectores habilitados após a liberação.
        """
        with self.lock:
            selected = [(tunnel, item) for tunnel, item in self.workers.items()
                        if item.executable and Path(item.executable) == executable]
        for tunnel, item in selected:
            with self.lock:
                if self.workers.get(tunnel) is not item:
                    continue
                item.removing = True
            self._remove(tunnel, item)
        self.wake.set()

    def set_registered_ready(self, tunnel: str, identifier: str = "") -> None:
        with self.lock:
            if identifier:
                self.registered_ready[tunnel] = identifier
            else:
                self.registered_ready.pop(tunnel, None)
        if not identifier:
            self.stop(tunnel)
        self.wake.set()

    def repair_snapshot(self, tunnel: str, identifier: str) -> tuple[Connector | None, TunnelProcess | None] | None:
        """Obtém a referência do conector supervisionado, sem procurar processos pelo PID."""
        with self.lock:
            if not self.activated.is_set() or self.stopped.is_set() or self.registered_ready.get(tunnel) != identifier:
                return None
            item = self.workers.get(tunnel)
            return (item, item.process if item else None)

    def restart_registered(self, tunnel: str, identifier: str, snapshot: tuple[Connector | None, TunnelProcess | None]) -> None:
        """Reinicia apenas o conector diagnosticado, mesmo que seu PID já tenha sido reutilizado."""
        with self.lock:
            current = self.repair_snapshot(tunnel, identifier)
            if current is None:
                raise TunnelError("stale_repair", "O conector deixou de ser elegível para a correção. Execute o diagnóstico novamente.")
            observed = self.status(tunnel)
            if observed["connected"] and not observed["restart_pending"] and not observed["last_error"]:
                return
            if any(previous is not live for previous, live in zip(snapshot, current, strict=True)):
                raise TunnelError("stale_repair", "O conector mudou depois do diagnóstico. Execute o diagnóstico novamente.")
            item, _process = current
            if item is not None:
                item.removing = True
        if item is not None:
            self._remove(tunnel, item)
        self.wake.set()

    def _monitor(self) -> None:
        parent = os.environ.get("ONMYOJI_SUPERVISOR_PID", "")
        while not self.stopped.is_set():
            if os.name != "nt" and parent.isdecimal() and os.getppid() != int(parent):
                self.stopped.set()
                return
            self.wake.wait(0.5)
            self.wake.clear()
            if self.activated.is_set() and not self.stopped.is_set():
                try:
                    self._reconcile()
                except (OSError, TunnelError, subprocess.SubprocessError):
                    continue

    def _reconcile(self) -> None:
        state = self.catalog.read()
        with self.lock:
            desired = {key: entry for key, entry in state["tunnels"].items()
                       if not entry.get("configuration_pending") and entry["enabled"] and entry["tunnel_id"]
                       and (not entry.get("destination_type") or self.registered_ready.get(key) == entry["tunnel_id"])}
        status = executable_status(self.catalog)
        with self.lock:
            obsolete = set(self.workers) - set(desired)
        for key, entry in sorted(desired.items(), key=lambda pair: pair[1].get("destination_type") != "instance"):
            try:
                account = self.catalog.require(state, "accounts", entry["account"])
            except TunnelError as error:
                self.stop(key)
                with self.lock:
                    self.workers[key] = Connector(observed={"last_error": str(error), "error_code": error.code})
                continue
            self._check_connector(key, entry, account, status)
        for key in obsolete:
            self.stop(key)

    def _check_connector(self, key, entry, account, binary) -> None:
        executable = binary["cloudflared_resolved"]
        with self.lock:
            item = self.workers.setdefault(key, Connector())
            if item.launching or item.removing:
                return
            process = item.process
        observed = process.status() if process is not None else None
        with self.lock:
            if (self.workers.get(key) is not item or item.launching or item.removing or self.stopped.is_set()
                    or entry.get("destination_type") and self.registered_ready.get(key) != entry["tunnel_id"]):
                return
            now = time.monotonic()
            if observed is not None:
                item.observed = {**observed, "executable": item.executable,
                                 "restart_pending": bool(observed.get("running") and item.executable != executable)}
                if observed.get("running"):
                    if not self._check_transport(key, item, bool(observed.get("connected")), now):
                        return
                else:
                    item.process = None
                    item.replace_unready = False
                    self._failed(key, item, "connector_exited", "O conector encerrou. Uma nova partida será tentada.", now)
            if not item.recovery.due(now):
                return
            if not binary["cloudflared_available"]:
                self._failed(key, item, "executable_missing", "Configure um executável cloudflared válido.", now)
                return
            item.launching = True
            starter = threading.Thread(target=self._launch, args=(key, item, entry, account, executable),
                                       daemon=True, name=f"onmyoji-cloudflare-{key}")
            starter.start()

    @staticmethod
    def _check_transport(key: str, item: Connector, connected: bool, now: float) -> bool:
        recovering = item.recovery.unready_since is not None and item.recovery.failed_attempts > 0
        replace = item.recovery.observe(connected, now)
        if connected:
            if recovering:
                logger.info("Conector Cloudflare %s recuperou a prontidão.", key)
            item.replace_unready = False
            item.token_reused = False
            return False
        if replace and not item.replace_unready:
            item.replace_unready = True
            item.recovery.failed(now)
            logger.warning("Conector Cloudflare %s perdeu a prontidão; nova partida agendada.", key)
        if item.replace_unready:
            item.observed.update(error_code="connector_unready", last_error="O conector perdeu a prontidão. Uma nova partida será tentada.")
        return replace and item.recovery.due(now)

    @staticmethod
    def _failed(key: str, item: Connector, code: str, message: str, now: float, *, http_status: int | None = None) -> None:
        if item.process is None:
            item.observed = {}
        item.observed.update(last_error=message, error_code=code)
        if http_status is None:
            item.observed.pop("cloudflare_http_status", None)
        else:
            item.observed["cloudflare_http_status"] = http_status
        item.recovery.failed(now)
        logger.warning("Conector Cloudflare %s aguarda nova tentativa (%s).", key, code)

    @staticmethod
    def _identity(entry, account) -> tuple[str, ...]:
        return (entry["tunnel_id"], account["account_id"], account.get("credential_profile", ""),
                account.get("credential_entry_path", ""))

    def _current(self, key, item, identity) -> bool:
        """Revalida a identidade e a intenção persistida com o lock dos conectores adquirido."""
        if self.stopped.is_set() or self.workers.get(key) is not item or item.removing:
            return False
        state = self.catalog.read()
        entry = state["tunnels"].get(key, {})
        if (not entry.get("enabled") or entry.get("configuration_pending") or not entry.get("tunnel_id")
                or entry.get("destination_type") and self.registered_ready.get(key) != entry["tunnel_id"]):
            return False
        account = self.catalog.require(state, "accounts", entry["account"])
        return self._identity(entry, account) == identity

    def _launch(self, key, item, entry, account, executable) -> None:
        identity = self._identity(entry, account)
        try:
            with self.lock:
                if not self._current(key, item, identity):
                    return
                previous = item.process
                token = item.token if item.token_identity == identity and not item.token_reused else ""
            reused = bool(token)
            if not reused:
                client = credential_client(self.credentials, account)
                token = client.tunnel_token(account["account_id"], entry["tunnel_id"])
            with managed_cloudflared_removal_lock(self.catalog.root), item.lifecycle:
                observed = previous.status() if previous is not None else {}
                with self.lock:
                    if not self._current(key, item, identity):
                        return
                    if observed.get("connected"):
                        item.observed = {**observed, "executable": item.executable, "restart_pending": item.executable != executable}
                        self._check_transport(key, item, True, time.monotonic())
                        return
                    if executable_status(self.catalog)["cloudflared_resolved"] != executable:
                        raise TunnelError("executable_changed", "A seleção do cloudflared mudou durante a partida do conector.")
                    process = TunnelProcess(executable, token)
                if previous is not None:
                    logger.info("Substituindo o conector Cloudflare %s após perda sustentada da prontidão.", key)
                    previous.stop()
                with self.lock:
                    item.process = None
                    if not self._current(key, item, identity):
                        return
                    if reused:
                        item.token_reused = True
                    item.process, item.executable = process, executable
                try:
                    process.start()
                except Exception:
                    process.stop()
                    with self.lock:
                        item.process = None
                    raise
                with self.lock:
                    item.token, item.token_identity, item.token_reused = token, identity, reused
                    item.replace_unready = False
                    item.recovery.started(time.monotonic())
                    item.observed = {"running": True, "connected": False, "last_error": None, "executable": executable}
        except Exception as error:
            with self.lock:
                if self.workers.get(key) is item and not item.removing:
                    self._failed(key, item, error.code if isinstance(error, TunnelError) else "executable_failed",
                                 str(error) if isinstance(error, TunnelError) else "Não foi possível iniciar o conector local.",
                                 time.monotonic(), http_status=error.http_status if isinstance(error, CloudflareHTTPError) else None)
        finally:
            with self.lock:
                item.launching = False
            self.wake.set()

    def close(self) -> None:
        self.stopped.set()
        self.wake.set()
        self.worker.join(timeout=1)
        with self.lock:
            keys = list(self.workers)
        for key in keys:
            self.stop(key)
