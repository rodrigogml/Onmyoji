from __future__ import annotations

from dataclasses import dataclass, field
import json
import hashlib
import logging
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import os
import re
import threading
import time
import tomllib
import uuid
from typing import Any

from .gitignore_policy import GitignorePolicyError, validate_gitignore
from .registry import SERVICES, ServiceSpec
from .rpc import RpcError, RpcServer, call, disconnected
from .supervision.component.process_group import ServiceProcessGroup
from .supervision.publication import PublicationCoordinator
from .state_layout import MINIAPPS_STATE, MINIAPPS_TMP, SETUP_VERSION, daemon_runtime_path
from .web_panel_config import PanelServiceConfig


def free_port() -> int:
    with socket.socket() as value:
        value.bind(("127.0.0.1", 0)); return int(value.getsockname()[1])


@dataclass
class ManagedService:
    spec: ServiceSpec
    enabled: bool = False
    process: subprocess.Popen[str] | None = None
    port: int = 0
    token: str = ""
    state: str = "stopped"
    last_error: str | None = None
    output_tail: str = ""
    log_path: Path | None = None
    generation: str = ""
    lifecycle_lock: Any = field(default_factory=threading.RLock, repr=False)
    outbound_lock: Any = field(default_factory=threading.Lock, repr=False)
    process_group: ServiceProcessGroup | None = None
    intentional_stop: bool = False


class Supervisor:
    def __init__(self, onmyoji_root: Path):
        self.onmyoji_root = onmyoji_root.resolve()
        self.root = self.onmyoji_root / "configs" / "daemon"; self.root.mkdir(parents=True, exist_ok=True)
        self.runtime = daemon_runtime_path(self.onmyoji_root); self.runtime.mkdir(parents=True, exist_ok=True)
        self.endpoint_file = self.runtime / "endpoint.json"
        self.process_file = self.runtime / "process.json"
        self.lock_file = self.runtime / "supervisor.lock"
        self.process_identity: dict[str, Any] = {}
        self.restart_pending = False
        self.restart_worker: subprocess.Popen | None = None
        self.state_file = self.root / "services.json"
        self.log_root = self.runtime / "logs"; self.log_root.mkdir(parents=True, exist_ok=True)
        self.host, self.token, self.stop_event = "127.0.0.1", secrets.token_urlsafe(32), threading.Event()
        from .agent_notification.configuration import NotificationConfiguration
        limits = NotificationConfiguration(self.onmyoji_root).load()
        reserved = self._http_ports(limits["port"]) | self._cloudflare_origin_ports()
        for _attempt in range(64):
            rpc = RpcServer(self.host, 0, self.token, self.handle, long_methods=("notification.submit",), long_limit=limits["long_limit"], event_max_bytes=limits["max_request_bytes"], on_rejection=self._notification_transport_rejected)
            if rpc.port not in reserved:
                self.rpc = rpc
                break
            rpc.close()
        else:
            raise OSError("Não foi possível reservar uma porta RPC fora das portas HTTP da instância.")
        self.services = {name: ManagedService(spec, enabled=spec.enabled_by_default) for name, spec in SERVICES.items()}
        self.publications = PublicationCoordinator(self.onmyoji_root, self.services, self._call_service, {self.rpc.port})
        self.recovery_delay_seconds = 15.0
        self.next_recovery_at: dict[str, float] = {}
        self._load_state()

    def _http_ports(self, notification_port: int | None = None) -> set[int]:
        """Reserva listeners HTTP antes que seus processos estejam em execução."""
        reserved = {39390, 39391, 39392}
        reserved.update(spec.publication_port for spec in SERVICES.values() if spec.publication_port is not None)
        if notification_port is None:
            from .agent_notification.configuration import NotificationConfiguration
            try:
                notification_port = NotificationConfiguration(self.onmyoji_root).load()["port"]
            except (OSError, ValueError, RpcError):
                pass
        if notification_port is not None:
            reserved.add(notification_port)
        try:
            reserved.add(PanelServiceConfig.load(self.onmyoji_root).port)
        except (OSError, ValueError):
            pass  # O serviço registra o erro de configuração ao tentar iniciar.
        try:
            configuration = tomllib.loads((self.root / "services" / "gateway" / "config.toml").read_text(encoding="utf-8"))
            gateway_port = configuration.get("http_port")
            if type(gateway_port) is int and 1 <= gateway_port <= 65535:
                reserved.add(gateway_port)
        except (OSError, ValueError):
            pass
        return reserved

    def _worker_rpc_port(self) -> int:
        """Escolhe transporte privado sem ocupar listeners HTTP ou outros RPCs."""
        reserved = self._http_ports() | self._cloudflare_origin_ports() | {self.rpc.port}
        reserved.update(service.port for service in self.services.values() if service.port)
        for _attempt in range(64):
            port = free_port()
            if port not in reserved:
                return port
        raise OSError("Não foi possível selecionar uma porta RPC livre das reservas da instância.")

    def _cloudflare_origin_ports(self) -> set[int]:
        from .cloudflare_tunnel.exception import TunnelError
        from .cloudflare_tunnel.management.catalog import CloudflareManagementCatalog

        try:
            return CloudflareManagementCatalog(self.onmyoji_root).origin_ports()
        except (TunnelError, KeyError):
            return set()

    def _acquire_lock(self) -> None:
        """Garante um único supervisor por CODEX_HOME, removendo somente lock órfão."""
        try: revision = hashlib.sha256((self.root / "daemon.toml").read_bytes()).hexdigest()
        except OSError: revision = ""
        payload = {"pid": os.getpid(), "root": str(self.onmyoji_root), "instance": uuid.uuid4().hex, "started_at": time.time(), "configuration_revision": revision, "setup_version": SETUP_VERSION}
        try:
            descriptor = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try: previous = json.loads(self.lock_file.read_text(encoding="utf-8")); pid = int(previous.get("pid", 0))
            except (OSError, ValueError, TypeError): pid = 0
            alive = False
            if pid > 0:
                if os.name == "nt":
                    probe = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], text=True, capture_output=True, check=False)
                    alive = str(pid) in probe.stdout and "No tasks" not in probe.stdout
                else:
                    try: os.kill(pid, 0); alive = True
                    except PermissionError: alive = True
                    except OSError: pass
            if alive: raise RuntimeError("another daemon supervisor is already running for this instance")
            self.lock_file.unlink(missing_ok=True)
            descriptor = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output: json.dump(payload, output)
        self.process_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self.process_identity = payload

    def _load_state(self) -> None:
        try: values = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError): return
        for name, service in self.services.items():
            saved = values.get(name, values.get("mini-apps", {}) if name == "callbacks" else {})
            service.enabled = bool(saved.get("enabled", service.spec.enabled_by_default))

    def _save_state(self) -> None:
        self.state_file.write_text(json.dumps({name: {"enabled": item.enabled} for name, item in self.services.items()}, indent=2), encoding="utf-8")

    def _endpoint(self) -> None:
        self.endpoint_file.write_text(json.dumps({"host": self.host, "port": self.rpc.port, "token": self.token}), encoding="utf-8")

    def status(self, name: str) -> dict[str, Any]:
        service = self.services[name]
        if service.process and service.process.poll() is not None:
            if service.intentional_stop:
                service.state = "stopped"
            elif service.process.returncode or service.spec.restart_on_exit:
                service.state = "failed"
                if not service.last_error: service.last_error = service.output_tail or f"process exited with {service.process.returncode}"
            else: service.state = "stopped"
        return {"name": name, "enabled": service.enabled, "state": service.state, "pid": service.process.pid if service.process and service.process.poll() is None else None, "last_error": service.last_error, "log_path": str(service.log_path) if service.log_path else None}

    @staticmethod
    def _safe_output(line: str) -> str:
        return re.sub(r"(?i)(token|password|secret)\s*[=:]\s*\S+", r"\1=[redacted]", line).strip()[-800:]

    def _capture_output(self, service: ManagedService, process: subprocess.Popen[str], generation: str, log_path: Path) -> None:
        """Preserva o log de cada processo sem reatribuir sua saída a outra geração."""
        if not process.stdout: return
        try:
            with log_path.open("a", encoding="utf-8") as output:
                for raw in process.stdout:
                    line = self._safe_output(raw)
                    if not line: continue
                    output.write(line + "\n"); output.flush()
                    with self.publications.lock:
                        if service.process is process and service.generation == generation:
                            service.output_tail = line
                            if process.poll() is not None and process.returncode:
                                service.last_error = line
        except OSError:
            pass

    def start(self, name: str) -> dict[str, Any]:
        with self.services[name].lifecycle_lock:
            return self._start(name)

    def _start(self, name: str) -> dict[str, Any]:
        service = self.services[name]
        if service.process and service.process.poll() is None: return self.status(name)
        if self.stop_event.is_set():
            service.state = "stopped"
            return self.status(name)
        service.intentional_stop = False
        if service.process_group:
            try:
                service.process_group.close()
                service.process_group = None
            except (OSError, subprocess.SubprocessError) as error:
                service.state, service.last_error = "failed", "A geração anterior ainda não foi encerrada."
                return self.status(name)
        with self.publications.lock:
            self.publications.invalidate(name, service.generation)
            service.generation, service.state = uuid.uuid4().hex, "starting"
            service.output_tail, service.last_error = "", None
            service.process = None
            service.port = 0
        try:
            with self.publications.lock:
                service.port, service.token = self._worker_rpc_port(), secrets.token_urlsafe(32)
            data_dir = self.onmyoji_root / MINIAPPS_STATE if name == "mini-apps" else self.root / "services" / name
            temporary_root = self.onmyoji_root / MINIAPPS_TMP if name == "mini-apps" else self.onmyoji_root / "tmp" / "daemon" / name
            if name == "mini-apps" and (data_dir.resolve() != data_dir or temporary_root.resolve() != temporary_root):
                raise RuntimeError("As pastas operacionais de MiniApps devem ficar na instância sem elos.")
            mode = 0o700 if name == "mini-apps" else 0o777
            data_dir.mkdir(mode=mode, parents=True, exist_ok=True)
            command = service.spec.command(data_dir) + ["--host", self.host, "--port", str(service.port), "--token=" + service.token, "--onmyoji-root", str(self.onmyoji_root)]
            environment = dict(os.environ)
            source_root = str(Path(__file__).resolve().parents[1])
            environment["PYTHONPATH"] = source_root + (os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            environment["ONMYOJI_SUPERVISOR_PID"] = str(os.getpid())
            temporary_root.mkdir(mode=mode, parents=True, exist_ok=True)
            for variable in ("TMP", "TEMP", "TMPDIR"):
                environment[variable] = str(temporary_root)
            service.log_path = self.log_root / f"{name}.log"
            service.process = subprocess.Popen(command, cwd=str(self.onmyoji_root), text=True, encoding="utf-8", errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=environment,
                                               start_new_session=service.spec.contain_process_tree and os.name != "nt",
                                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if service.spec.contain_process_tree:
                service.process_group = ServiceProcessGroup(service.process, allow_breakaway=service.spec.allow_process_breakaway)
            threading.Thread(target=self._capture_output, args=(service, service.process, service.generation, service.log_path), daemon=True).start()
            deadline = time.monotonic() + 12
            web_panel_activated = False
            while time.monotonic() < deadline and not self.stop_event.is_set():
                if service.process.poll() is not None:
                    detail = service.output_tail or f"process exited with {service.process.returncode}"
                    raise RuntimeError(detail)
                try:
                    ping = call(self.host, service.port, service.token, "ping", timeout=0.4)
                    if name == "web-ui" and not ping["ready"]:
                        if not web_panel_activated:
                            call(self.host, service.port, service.token, "web-ui.activate", timeout=2)
                            web_panel_activated = True
                        self.stop_event.wait(0.05)
                        continue
                    if name == "task-scheduler":
                        call(self.host, service.port, service.token, "task.activate", timeout=5)
                    if name == "cloudflare-management":
                        ports = self._http_ports() | {self.rpc.port, *(item.port for item in self.services.values() if item.port)}
                        call(self.host, service.port, service.token, "cloudflare-management.activate", {"administrative_ports": sorted(ports)}, timeout=5)
                    with self.publications.lock:
                        service.state, service.last_error = "running", None
                    return self.status(name)
                except OSError: time.sleep(0.05)
            raise TimeoutError("service did not become ready")
        except Exception as error:
            if service.process_group:
                try:
                    service.process_group.close()
                    service.process_group = None
                except (OSError, subprocess.SubprocessError):
                    pass
            if service.process and service.process.poll() is None:
                try:
                    service.process.terminate(); service.process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    try: service.process.kill(); service.process.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired): pass
            service.state, service.last_error = "failed", str(error); return self.status(name)

    def _recover_enabled_services_once(self) -> None:
        """Agenda nova inicialização após falha transitória de serviço habilitado."""
        now = time.monotonic()
        for name, service in self.services.items():
            if self.stop_event.is_set():
                return
            with service.lifecycle_lock:
                state = self.status(name)
                if not service.enabled or state["state"] != "failed" or now < self.next_recovery_at.get(name, 0):
                    continue
                self.next_recovery_at[name] = now + self.recovery_delay_seconds
                self.start(name)

    def _recover_enabled_services(self) -> None:
        while not self.stop_event.wait(1):
            self._recover_enabled_services_once()

    def _reconcile_publications(self) -> None:
        while not self.stop_event.wait(1):
            try:
                self.publications.reconcile()
            except (OSError, RuntimeError, ValueError):
                # Uma integração indisponível não encerra a supervisão local.
                continue

    def _maintain_notes(self) -> None:
        from .notes.service import Notes, NotesError

        notes = Notes(self.onmyoji_root)
        while not self.stop_event.is_set():
            try:
                notes.maintain()
            except (NotesError, OSError, sqlite3.Error):
                logging.getLogger(__name__).warning("Não foi possível executar a manutenção de Notas.")
            self.stop_event.wait(3600)

    def _call_service(self, name: str, method: str, params: dict[str, Any], timeout: float = 5, skip_busy: bool = False) -> Any:
        """Serializa chamadas por serviço e permite pular RPCs de negócio ocupados."""
        service = self.services[name]
        acquired = service.outbound_lock.acquire(blocking=not skip_busy)
        if not acquired:
            return None
        try:
            if not service.process or service.process.poll() is not None:
                raise RpcError(f"{name} is not running", "service_unavailable")
            return call(self.host, service.port, service.token, method, params, timeout=timeout)
        finally:
            service.outbound_lock.release()

    def stop(self, name: str) -> dict[str, Any]:
        with self.services[name].lifecycle_lock:
            return self._stop(name)

    def _stop(self, name: str) -> dict[str, Any]:
        service = self.services[name]
        with self.publications.lock:
            service.intentional_stop = True
            service.state = "stopping"
            self.publications.invalidate(name, service.generation)
        if service.process and service.process.poll() is None:
            try:
                grace = 5
                if name == "telegram":
                    from .execution_gateway.execution_policy import read_policy
                    try:
                        grace = read_policy(self.onmyoji_root)["interrupt_grace_seconds"] + 5
                    except (OSError, ValueError):
                        grace = 20
                self._call_service(name, "shutdown", {}, timeout=grace, skip_busy=True)
                service.process.wait(timeout=grace)
            except Exception:
                service.process.terminate()
                try: service.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    service.process.kill(); service.process.wait(timeout=5)
        if service.process_group:
            service.process_group.close()
            service.process_group = None
        service.state = "stopped"; return self.status(name)

    def _cloudflared_executable_version(self) -> dict[str, str]:
        """Sonda somente o executável efetivo no ambiente do Supervisor."""
        from .cloudflare_tunnel.configuration import CloudflaredConfiguration
        from .cloudflare_tunnel.exception import TunnelError
        from .cloudflare_tunnel.installer import asset_name, probe_cloudflared, runtime_cloudflared_path

        try:
            settings = CloudflaredConfiguration(self.onmyoji_root).settings()
            selected = str(settings.get("cloudflared_executable") or "cloudflared")
            resolved = runtime_cloudflared_path(selected, root=self.onmyoji_root)
            if not resolved:
                return {}
            path = Path(resolved)
            # Confira também a origem da resolução, pois o caminho efetivo já pode ser canônico.
            source = Path(shutil.which(selected) or (selected if Path(selected).is_absolute() else resolved))
            native_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
            names = {native_name, asset_name()}
            if source.name.casefold() not in names or path.name.casefold() not in names:
                raise TunnelError("invalid_executable", "A seleção deve apontar para o executável do cloudflared desta plataforma.")
            if os.name == "nt":
                from ctypes import windll

                if any(not re.fullmatch(r"[A-Za-z]:", candidate.drive)
                       or windll.kernel32.GetDriveTypeW(candidate.anchor) not in {2, 3, 6} for candidate in (source, path)):
                    raise TunnelError("invalid_executable", "O executável do cloudflared deve estar em um disco local.")
            if source.resolve() != path:
                raise TunnelError("invalid_executable", "A seleção do executável mudou durante a verificação.")
            environment = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR"}}
            return probe_cloudflared(path, root=self.onmyoji_root, timeout=2, env=environment)
        except TunnelError as error:
            raise RpcError(str(error), error.code) from error
        except (OSError, ValueError, RuntimeError) as error:
            raise RpcError("Não foi possível validar o executável selecionado do cloudflared.", "invalid_executable") from error

    def handle(self, method: str, params: dict[str, Any]) -> Any:
        if method == "mini-apps.catalog.set-external":
            raise RpcError("Vincule o endereço em Hosts da aplicação ou em Túneis.", "unsupported_operation")
        if method == "ping": return {"service": "onmyoji-daemon", "state": "running", **self.process_identity}
        if method == "list-services": return [self.status(name) for name in self.services]
        if method == "cloudflare-management.executable-inventory":
            if params:
                raise RpcError("O inventário de executáveis não recebe parâmetros.", "invalid_arguments")
            from .cloudflare_tunnel.configuration import CloudflaredConfiguration
            from .cloudflare_tunnel.installer import runtime_cloudflared_path, system_cloudflared_paths

            settings = CloudflaredConfiguration(self.onmyoji_root).settings()
            resolved = runtime_cloudflared_path(str(settings.get("cloudflared_executable") or "cloudflared"), root=self.onmyoji_root)
            return {"paths": system_cloudflared_paths(root=self.onmyoji_root), "resolved": resolved}
        if method == "cloudflare-management.executable-version":
            if params:
                raise RpcError("A consulta de versão do executável não recebe parâmetros.", "invalid_arguments")
            return self._cloudflared_executable_version()
        if method.startswith("gateway.publication.") or method in {"notification.transport-rejected", "task.activate", "web-ui.activate", "cloudflare-management.activate", "mini-apps.publication.update", "callbacks.publication.update"}:
            raise RpcError("Operação interna reservada ao Supervisor.", "internal_operation")
        if method in {"start", "stop", "restart", "enable", "disable", "status"}:
            name = str(params.get("service") or "telegram")
            if name not in self.services:
                raise RpcError("O serviço solicitado não está registrado no Daemon.", "service_not_registered")
            if method == "start": return self.start(name)
            if method == "stop": return self.stop(name)
            if method == "restart": self.stop(name); return self.start(name)
            if method == "enable": self.services[name].enabled = True; self._save_state(); return self.status(name)
            if method == "disable": self.services[name].enabled = False; self.stop(name); self._save_state(); return self.status(name)
            return self.status(name)
        if method.startswith("mini-apps.oauth."):
            method = "callbacks." + method.removeprefix("mini-apps.")
        for name, service in self.services.items():
            if method.startswith(service.spec.namespaces):
                if not service.process or service.process.poll() is not None:
                    raise RpcError(f"{name} is not running", "service_unavailable")
                if method == "notification.submit":
                    with service.lifecycle_lock:
                        address = (self.host, service.port, service.token)
                    return call(*address, method, params, timeout=None, abandon=disconnected)
                if method.startswith("notification.monitor-"):
                    timeout = 30
                elif method.startswith("callbacks.oauth."):
                    timeout = 200
                elif method in {"mini-apps.catalog.publish", "mini-apps.catalog.unpublish",
                                "mini-apps.catalog.copy-source", "mini-apps.catalog.copy-data", "mini-apps.catalog.restore-data"}:
                    timeout = 120
                elif method == "mini-apps.catalog.check-backend":
                    timeout = 45
                elif method == "mini-apps.file-review.create":
                    timeout = 30
                elif method in {"cloudflare-management.release-executable", "cloudflare-management.adopt-registered-tunnel"}:
                    timeout = 50
                elif method in {"telegram.outbound.send", "telegram.outbound.send_location", "telegram.reply.send_location"}:
                    timeout = 120
                elif method == "telegram.sync-commands":
                    timeout = 60
                else:
                    timeout = 5
                return self._call_service(name, method, params, timeout=timeout)
        if method == "daemon.restart":
            return self.request_restart(params)
        if method == "shutdown": self.stop_event.set(); return {"state": "stopping"}
        raise RpcError("O Daemon não reconhece o método RPC solicitado.", "rpc_method_not_found")

    def request_restart(self, params: dict[str, Any]) -> dict[str, str]:
        """Aceita um único reinício por vez no RPC autenticado do supervisor."""
        from .supervisor_restart import handoff
        from .windows_update_service import WindowsUpdateServiceError

        if params.keys() - {"migrate"} or not isinstance(params.get("migrate", False), bool):
            raise RpcError("Argumentos inválidos para o reinício do daemon.", "invalid_arguments")
        if self.stop_event.is_set():
            raise RpcError("O daemon já está encerrando.", "daemon_stopping")
        if self.restart_pending and (self.restart_worker is None or self.restart_worker.poll() is None):
            raise RpcError("Já existe um reinício em andamento.", "restart_in_progress")
        instance = self.process_identity["instance"]
        try:
            self.restart_worker = handoff(self.onmyoji_root, instance, migrate=params.get("migrate", False))
        except WindowsUpdateServiceError as error:
            raise RpcError(str(error), error.code) from error
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise RpcError("Não foi possível entregar o reinício ao executor independente.", "restart_handoff_failed") from error
        self.restart_pending = True
        return {"state": "accepted", "instance": instance}

    def _notification_transport_rejected(self, code):
        service = self.services.get("telegram")
        if service and service.process and service.process.poll() is None:
            try:
                self._call_service("telegram", "notification.transport-rejected", {"code": code}, timeout=1, skip_busy=True)
            except (OSError, RpcError):
                pass

    def _report_gitignore_diagnostics(self) -> None:
        """Registra o diagnóstico no log operacional do supervisor."""
        try:
            issues = validate_gitignore(self.onmyoji_root)
        except GitignorePolicyError as error:
            issues = (str(error),)
        if not issues or self.stop_event.is_set():
            return

        timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            with (self.log_root / "supervisor.log").open("a", encoding="utf-8") as output:
                for issue in issues:
                    output.write(f"{timestamp} [WARNING] {issue}\n")
        except OSError:
            logging.getLogger(__name__).warning("Não foi possível gravar o diagnóstico do .gitignore no log do supervisor.")

    def run_forever(self) -> None:
        """Atende RPC enquanto os serviços habilitados ainda estão inicializando.

        Serviços pendentes são publicados como ``starting``. Uma parada recebida
        durante a inicialização impede a partida dos próximos serviços; a limpeza
        aguarda o serviço em preparação antes de encerrar seus processos.
        """
        self._acquire_lock()
        rpc_errors: list[Exception] = []

        def serve_rpc() -> None:
            try:
                self.rpc.serve_forever(self.stop_event)
            except Exception as error:
                rpc_errors.append(error)
            finally:
                self.stop_event.set()

        rpc_thread = threading.Thread(target=serve_rpc, name="onmyoji-rpc", daemon=True)
        gitignore_thread = threading.Thread(target=self._report_gitignore_diagnostics, name="onmyoji-gitignore", daemon=True)
        recovery_thread = threading.Thread(target=self._recover_enabled_services, name="onmyoji-recovery", daemon=True)
        publication_thread = threading.Thread(target=self._reconcile_publications, name="onmyoji-publications", daemon=True)
        notes_thread = threading.Thread(target=self._maintain_notes, name="onmyoji-notes", daemon=True)
        started_threads: list[threading.Thread] = []
        try:
            for service in self.services.values():
                if service.enabled:
                    service.state = "starting"
            self._endpoint(); self._save_state()
            rpc_thread.start()
            started_threads.append(rpc_thread)
            if not self.stop_event.is_set():
                gitignore_thread.start()
            for name, service in self.services.items():
                if self.stop_event.is_set():
                    break
                if service.enabled:
                    self.start(name)
            if not self.stop_event.is_set():
                for thread in (recovery_thread, publication_thread, notes_thread):
                    thread.start()
                    started_threads.append(thread)
            self.stop_event.wait()
            if rpc_errors:
                raise rpc_errors[0]
        finally:
            self.stop_event.set()
            self.rpc.close()
            for thread in started_threads:
                thread.join(timeout=5)
            for name in self.services: self.stop(name)
            self.endpoint_file.unlink(missing_ok=True); self.process_file.unlink(missing_ok=True); self.lock_file.unlink(missing_ok=True)


def endpoint(onmyoji_root: Path) -> tuple[str, int, str]:
    """Lê a publicação local antes de autorizar o envio de uma credencial RPC."""
    root = onmyoji_root.resolve()
    path = (daemon_runtime_path(root) / "endpoint.json").resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("O endpoint RPC não pertence à instância.")
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("O endpoint RPC excede o limite de leitura.")
    values = json.loads(raw.decode("utf-8"))
    if not isinstance(values, dict) or values.get("host") != "127.0.0.1":
        raise ValueError("O endpoint RPC do daemon exige o endereço local 127.0.0.1.")
    port, token = values.get("port"), values.get("token")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("A porta do endpoint RPC é inválida.")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("A credencial do endpoint RPC é inválida.")
    return "127.0.0.1", port, token
