"""Processos cloudflared externos supervisionados individualmente."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import threading
import time
from typing import Any

from ...mcp.credentials import KeePassCredentialResolver
from ..exception import TunnelError
from ..installer import managed_cloudflared_removal_lock, runtime_cloudflared_path
from ..process import TunnelProcess
from .catalog import CloudflareManagementCatalog
from .remote import credential_client


def executable_status(catalog: CloudflareManagementCatalog) -> dict[str, Any]:
    """Reutiliza a seleção de executável validada na publicação integrada."""
    settings = catalog.gateway_configuration.settings()
    executable = str(settings.get("cloudflared_executable") or "cloudflared")
    found = runtime_cloudflared_path(executable, root=catalog.root)
    return {"cloudflared_executable": executable, "cloudflared_resolved": found, "cloudflared_available": bool(found),
            "managed_version": str(settings.get("managed_version") or "")}


@dataclass
class Connector:
    process: TunnelProcess | None = None
    launching: bool = False
    retries: int = 0
    next_attempt: float = 0
    executable: str = ""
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
                    "executable": "", "restart_pending": False,
                    **(item.observed if item is not None else {})}

    def stop(self, tunnel: str) -> None:
        with self.lock:
            item = self.workers.get(tunnel)
            if item and item.process is not None:
                item.process.stop()
            self.workers.pop(tunnel, None)

    def release_executable(self, executable: Path) -> None:
        """Libera um executável em troca sem alterar as definições do catálogo.

        O chamador mantém o lock do executável até terminar a alteração. A
        reconciliação retoma os conectores habilitados após a liberação.
        """
        with self.lock:
            for tunnel, item in list(self.workers.items()):
                if item.executable and Path(item.executable) == executable:
                    self.stop(tunnel)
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
            _item, process = current
            if process is not None:
                process.stop()
            self.workers.pop(tunnel, None)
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
                except (OSError, TunnelError):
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
        for key in obsolete:
            self.stop(key)
        for key, entry in desired.items():
            account = self.catalog.require(state, "accounts", entry["account"])
            try:
                self.catalog.assert_unreserved(account_id=account["account_id"], tunnel_id=entry["tunnel_id"], tunnel_name=entry["name"])
            except TunnelError as error:
                self.stop(key)
                with self.lock:
                    self.workers[key] = Connector(observed={"last_error": str(error), "error_code": error.code})
                continue
            self._check_connector(key, entry, account, status)

    def _check_connector(self, key, entry, account, binary) -> None:
        executable = binary["cloudflared_resolved"]
        with self.lock:
            item = self.workers.setdefault(key, Connector())
            process = item.process
        observed = process.status() if process is not None else None
        with self.lock:
            if (self.workers.get(key) is not item or self.stopped.is_set()
                    or entry.get("destination_type") and self.registered_ready.get(key) != entry["tunnel_id"]):
                return
            if observed is not None:
                item.observed = {**observed, "executable": item.executable,
                                 "restart_pending": bool(observed.get("running") and item.executable != executable)}
                if observed.get("running"):
                    if observed.get("connected"):
                        item.retries = 0
                    return
                item.process = None
                self._failed(item, "connector_exited", "O conector encerrou. Uma nova partida será tentada.")
            if item.launching or time.monotonic() < item.next_attempt:
                return
            if not binary["cloudflared_available"]:
                self._failed(item, "executable_missing", "Configure um executável cloudflared válido.")
                return
            item.launching = True
            starter = threading.Thread(target=self._launch, args=(key, item, entry, account, executable),
                                       daemon=True, name=f"onmyoji-cloudflare-{key}")
            starter.start()

    @staticmethod
    def _failed(item: Connector, code: str, message: str) -> None:
        item.observed = {"running": False, "connected": False, "pid": None, "last_error": message, "error_code": code}
        item.retries += 1
        item.next_attempt = time.monotonic() + min(60, 2 ** min(item.retries, 6))

    def _launch(self, key, item, entry, account, executable) -> None:
        process = None
        try:
            client = credential_client(self.credentials, account)
            token = client.tunnel_token(account["account_id"], entry["tunnel_id"])
            with self.lock:
                if (self.stopped.is_set() or self.workers.get(key) is not item
                        or entry.get("destination_type") and self.registered_ready.get(key) != entry["tunnel_id"]):
                    return
                self.catalog.assert_unreserved(account_id=account["account_id"], tunnel_id=entry["tunnel_id"], tunnel_name=entry["name"])
                with managed_cloudflared_removal_lock(self.catalog.root):
                    if executable_status(self.catalog)["cloudflared_resolved"] != executable:
                        raise TunnelError("executable_changed", "A seleção do cloudflared mudou durante a partida do conector.")
                    process = TunnelProcess(executable, token)
                    process.start()
                    item.process = process
                    item.executable = executable
                    item.observed = {"running": True, "connected": False, "last_error": None, "executable": executable}
        except Exception as error:
            if process is not None:
                try:
                    process.stop()
                except (OSError, RuntimeError):
                    pass
            with self.lock:
                self._failed(item, error.code if isinstance(error, TunnelError) else "executable_failed",
                             str(error) if isinstance(error, TunnelError) else "Não foi possível iniciar o conector local.")
        finally:
            with self.lock:
                item.launching = False

    def close(self) -> None:
        self.stopped.set()
        self.wake.set()
        self.worker.join(timeout=1)
        with self.lock:
            keys = list(self.workers)
        for key in keys:
            self.stop(key)
