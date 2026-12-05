"""Serviço administrativo e proprietário único do conector cloudflared."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import threading
from typing import Any
from urllib.parse import urlsplit

from ..mcp.credentials import CredentialError, KeePassCredentialResolver
from ..rpc import RpcError, call
from ..state_layout import cloudflare_tunnel_state_path, gateway_tls_path
from .client import CloudflareClient, gateway_ingress, validated_ingress
from .configuration import TunnelConfiguration, TunnelDefinition, validate_origin
from .exception import TunnelError
from .installer import (
    CloudflaredInstaller, is_managed_cloudflared_path, managed_cloudflared_connector_in_use,
    managed_cloudflared_removal_lock, runtime_cloudflared_path,
)
from .operations import TunnelOperations
from .process import TunnelProcess
from .recovery import PublicationRecovery


def active_binary_revision(settings: dict[str, Any], executable: str) -> str:
    """Vincula a confirmação da atualização à seleção e ao caminho resolvido."""
    if not executable:
        return ""
    configured = str(settings.get("cloudflared_executable") or "cloudflared")
    return hashlib.sha256(f"{configured}\0{executable}".encode()).hexdigest()


def require_active_binary_revision(settings: dict[str, Any], executable: str, revision: str) -> str:
    """Retorna a seleção confirmada ou lança stale_binary_selection se tiver mudado."""
    if not executable or active_binary_revision(settings, executable) != revision:
        raise TunnelError("stale_binary_selection", "O executável selecionado mudou. Atualize a página antes de confirmar novamente.")
    return executable


def release_catalog_executable(executable: str, release) -> None:
    """Pausa usuários do arquivo no catálogo ou confirma que seu serviço está parado."""
    try:
        result = release({"executable": executable, "confirm": True})
        if not isinstance(result, dict) or result.get("released") is not True:
            raise ValueError("release-executable")
    except (RpcError, TunnelError, OSError, TypeError, ValueError) as error:
        if isinstance(error, RpcError) and error.code in {"service_not_registered", "service_unavailable"}:
            return
        raise TunnelError("executable_in_use", "Não foi possível liberar o executável nos conectores do catálogo. Tente novamente.") from error


class TunnelService:
    """Fornece RPC mesmo sem configuração e inicia filhos somente após ativação.

    O Supervisor conclui a contenção do processo e fornece a origem HTTPS do
    Gateway antes de ``activate``. Uma morte inesperada do conector termina o
    wrapper com falha; a recuperação pertence ao Supervisor, sem outro watchdog.
    O histórico fica em ``state/``. Um histórico legado em ``configs/`` lança
    ``legacy_operation_state`` até o setup migrá-lo com o daemon parado.
    """

    def __init__(self, root: Path, data_dir: Path, credentials: KeePassCredentialResolver | None = None):
        self.root, self.data_dir = root.resolve(), data_dir.resolve()
        if not self.data_dir.is_relative_to(self.root / "configs"):
            raise TunnelError("invalid_data_directory", "A configuração do Tunnel deve permanecer em configs/.")
        if (self.data_dir / "operations.json").exists():
            raise TunnelError("legacy_operation_state", "O histórico do Tunnel ainda está em configs/. Pare o daemon e execute setupOnmyoji.py para migrá-lo para state/ antes de iniciar o serviço.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.configuration = TunnelConfiguration(self.root, self.data_dir, credentials)
        self.operations = TunnelOperations(self.root, cloudflare_tunnel_state_path(self.root))
        self.stopped, self.failed = threading.Event(), threading.Event()
        self.closing = threading.Event()
        self.state_lock, self.start_lock = threading.RLock(), threading.Lock()
        self.process: TunnelProcess | None = None
        self.running_identity: tuple[str, str, str] | None = None
        self.origin: dict[str, str] | None = None
        self.last_error: str | None = None
        self.error_code: str | None = None
        self.activated = False
        self.monitor = threading.Thread(target=self._monitor, daemon=True, name="onmyoji-tunnel-monitor")
        self.monitor.start()

    def _token(self, settings: dict[str, Any]) -> str:
        try:
            token = self.configuration.credentials.resolve(settings["credential_profile"], settings["credential_entry_path"], settings.get("credential_field", "password"))
        except (CredentialError, KeyError, TypeError) as error:
            raise TunnelError("credential_unavailable", "O cofre MCP não retornou o token do Tunnel.") from error
        if not isinstance(token, str) or not token:
            raise TunnelError("credential_missing", "O cofre MCP não retornou o token do Tunnel.")
        return token

    def _client(self, settings: dict[str, Any]) -> CloudflareClient:
        if settings.get("catalog_zone_alias"):
            from .management.catalog import CloudflareManagementCatalog
            from .management.remote import zone_api_token

            zone, account = CloudflareManagementCatalog.bound_zone(CloudflareManagementCatalog(self.root).read(), settings)
            token = self._token(account)
            dns_token, _, _ = zone_api_token(self.root, self.configuration.credentials, zone, account, account_token=token)
            return CloudflareClient(token, timeout=settings.get("timeout_seconds", 30), dns_token=dns_token)
        token = self._token(settings)
        if settings.get("dns_credential_profile"):
            dns_token = self._token({"credential_profile": settings["dns_credential_profile"], "credential_entry_path": settings["dns_credential_entry_path"]})
            return CloudflareClient(token, timeout=settings.get("timeout_seconds", 30), dns_token=dns_token)
        return CloudflareClient(token, timeout=settings.get("timeout_seconds", 30))

    @staticmethod
    def _definition(settings: dict[str, Any]) -> TunnelDefinition:
        if not TunnelConfiguration.is_configured(settings):
            raise TunnelError("incomplete_config", "Configure o Tunnel antes de provisioná-lo.")
        definition = TunnelDefinition(*(str(settings.get(key, "")) for key in ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name")))
        definition.validate()
        return definition

    @staticmethod
    def _ingress_ready(settings: dict[str, Any]) -> bool:
        return bool(TunnelConfiguration.is_configured(settings) and settings.get("tunnel_id") and settings.get("ca_file") and
                    settings.get("provisioned_gateway_url") == settings.get("gateway_url") and
                    settings.get("provisioned_ca_file") == settings.get("ca_file"))

    def _has_migrated_ca(self, settings: dict[str, Any]) -> bool:
        legacy_ca = self.root / "configs" / "daemon" / "services" / "gateway" / "tls" / "ca.pem"
        current_ca = gateway_tls_path(self.root) / "ca.pem"
        provisioned, current = settings.get("provisioned_ca_file"), settings.get("ca_file")
        return bool(settings.get("tunnel_id") and isinstance(provisioned, str) and Path(provisioned) == legacy_ca
                    and isinstance(current, str) and Path(current) == current_ca)

    def _verified_migrated_route_token(self, settings: dict[str, Any]) -> str | None:
        """Confirma a rota existente e seu TLS antes de retomar apenas o conector.

        Ausência, mudança ou falha de verificação mantém o conector parado. A
        confirmação da publicação do Gateway continua vinculada ao provisionamento.
        """
        try:
            ca_file = gateway_tls_path(self.root) / "ca.pem"
            if ca_file.resolve(strict=True) != ca_file:
                return None
            definition = self._definition(settings)
            client = self._client(settings)
            remote = client.get_configuration(definition)
            configuration = remote.get("config") if isinstance(remote, dict) else None
            rules = validated_ingress(configuration)
            if len(rules) != 2 or rules[1] != {"service": "http_status:404"}:
                return None
            route = rules[0]
            if route.get("hostname") != definition.hostname or route.get("path"):
                return None
            global_options = configuration.get("originRequest", {})
            route_options = route.get("originRequest", {})
            if not isinstance(global_options, dict) or not isinstance(route_options, dict):
                return None
            options = {**global_options, **route_options}
            if (Path(options.get("caPool") or "") != ca_file or options.get("noTLSVerify", False) is not False
                    or options.get("matchSNItoHost", False) is not False):
                return None
            validate_origin(route["service"], str(ca_file))
            target = urlsplit(route["service"])
            server_name = options.get("originServerName") or target.hostname
            context = ssl.create_default_context(cafile=str(ca_file))
            with socket.create_connection((target.hostname, target.port), timeout=3) as connection:
                with context.wrap_socket(connection, server_hostname=server_name):
                    pass
            return client.tunnel_token(definition.account_id, definition.tunnel_id)
        except (OSError, TypeError, ValueError, TunnelError):
            return None

    def status(self) -> dict[str, Any]:
        """Distingue processo local, conexão Cloudflare e origem provisionada."""
        try:
            settings = self.configuration.settings()
        except TunnelError as error:
            return {"configured": False, "provisioned": False, "running": False, "connected": False, "ingress_ready": False,
                    "error_code": error.code, "last_error": str(error), "activated": self.activated}
        executable = str(settings.get("cloudflared_executable", "cloudflared"))
        resolved = runtime_cloudflared_path(executable, root=self.root)
        with self.state_lock:
            process = self.process
            last_error, error_code = self.last_error, self.error_code
        state = process.status() if process is not None else {"running": False, "connected": False, "pid": None, "last_error": last_error}
        runtime_matches = not state["running"] or self.running_identity == self._identity(settings)
        return {"configured": TunnelConfiguration.is_configured(settings), "provisioned": TunnelConfiguration.is_configured(settings) and bool(settings.get("tunnel_id")), "hostname": settings.get("hostname"),
                "tunnel_id": settings.get("tunnel_id"), "cloudflared_executable": executable,
                "cloudflared_available": bool(resolved), "cloudflared_resolved": resolved,
                "cloudflared_running_executable": process.executable if process is not None and state["running"] else "",
                "gateway_url": settings.get("gateway_url"), "ca_file": settings.get("ca_file"),
                "ingress_ready": self._ingress_ready(settings) and runtime_matches, "activated": self.activated,
                "managed_version": settings.get("managed_version"), "previous_executable": settings.get("previous_executable"),
                "publication_scope": settings.get("publication_scope", "gateway"),
                "error_code": error_code, **state}

    @staticmethod
    def _identity(settings: dict[str, Any]) -> tuple[str, str, str]:
        return tuple(str(settings.get(key, "")) for key in ("account_id", "tunnel_id", "cloudflared_executable"))

    def _start_connector(self) -> dict[str, Any]:
        with self.start_lock:
            settings = self.configuration.settings()
            if TunnelConfiguration.is_configured(settings) and self.origin and any(settings.get(key) != value for key, value in self.origin.items()):
                settings = self.configuration.configure(self.origin, validate_credentials=False)
            if self.closing.is_set() or not self.activated or not TunnelConfiguration.is_configured(settings):
                return self.status()
            ingress_ready = self._ingress_ready(settings)
            if ingress_ready:
                validate_origin(settings["gateway_url"], settings["ca_file"])
            elif not self._has_migrated_ca(settings):
                return self.status()
            with self.state_lock:
                if self.process is not None and self.process.process is not None and self.process.process.poll() is None and self.running_identity == self._identity(settings):
                    return self.status()
            executable = runtime_cloudflared_path(settings["cloudflared_executable"], root=self.root)
            if not executable:
                raise TunnelError("executable_missing", "Selecione um executável cloudflared disponível fora de configs.")
            if ingress_ready:
                token = self._client(settings).tunnel_token(settings["account_id"], settings["tunnel_id"])
            else:
                token = self._verified_migrated_route_token(settings)
                if not token:
                    return self.status()
            if self.closing.is_set():
                return self.status()
            with managed_cloudflared_removal_lock(self.root, timeout=5):
                current = str(self.configuration.settings().get("cloudflared_executable") or "cloudflared")
                if runtime_cloudflared_path(current, root=self.root) != executable:
                    raise TunnelError("executable_missing", "A seleção do cloudflared mudou durante a partida do conector.")
                with self.state_lock:
                    previous, self.process = self.process, None
                if previous is not None:
                    previous.stop()
                process = TunnelProcess(executable, token)
                try:
                    process.start()
                except Exception:
                    process.stop()
                    raise
                with self.state_lock:
                    if self.closing.is_set():
                        process.stop()
                    else:
                        self.process = process
                        self.running_identity = self._identity(settings)
                        self.last_error, self.error_code = None, None
            return self.status()

    def _stop_connector(self) -> None:
        with self.start_lock:
            with self.state_lock:
                process, self.process = self.process, None
            if process is not None:
                process.stop()

    def _activate(self, params: dict[str, Any]) -> dict[str, Any]:
        gateway_url, ca_file = params.get("gateway_url"), params.get("ca_file")
        validate_origin(gateway_url, ca_file)
        self.origin = {"gateway_url": gateway_url, "ca_file": ca_file}
        self.activated = True
        if self.operations.busy:
            return self.status()
        settings = self.configuration.settings()
        if not TunnelConfiguration.is_configured(settings):
            return self.status()
        settings = self.configuration.configure(self.origin, validate_credentials=False)
        if not (self._ingress_ready(settings) or self._has_migrated_ca(settings)):
            return self.status()

        def activate(progress):
            progress("iniciando conector autorizado pelo Supervisor")
            return self._start_with_recovery()

        if self.process is None or self.running_identity != self._identity(settings):
            return self.operations.start("activate", activate)
        return self.status()

    def _configure(self, values: dict[str, Any], progress) -> dict[str, Any]:
        progress("validando configuração e referência KeePass")
        if self.origin:
            values = {**values, **self.origin}
        self.configuration.configure(values)
        return self.status()

    def _provision(self, progress) -> dict[str, Any]:
        settings = self.configuration.settings()
        definition = self._definition(settings)
        self.configuration.check_catalog_ownership(definition)
        if self.origin:
            settings = self.configuration.configure(self.origin, validate_credentials=False)
        validate_origin(settings["gateway_url"], settings.get("ca_file", ""))
        client = self._client(settings)
        if not definition.tunnel_id:
            client.preflight_access(definition, progress)
            progress("consultando o DNS antes de criar um novo Tunnel")
            client.inspect_dns(definition, "")
            progress("criando Tunnel remoto")
            created = client.create_tunnel(definition, True)
            settings = self.configuration.configure({"tunnel_id": str(created["id"])}, validate_credentials=False)
            definition = self._definition(settings)
        progress("verificando hostname e DNS")
        previous = None
        if settings.get("provisioned_gateway_url") and settings.get("provisioned_ca_file"):
            remote = client.get_configuration(definition)
            expected = gateway_ingress(remote.get("config", {}), settings["provisioned_gateway_url"], settings["provisioned_ca_file"])
            expected[0] = {"hostname": definition.hostname, **expected[0]}
            if isinstance(remote, dict) and isinstance(remote.get("config"), dict) and remote["config"].get("ingress") == expected:
                previous = remote
        client.ensure_dns(definition, definition.tunnel_id, True)
        progress("configurando origem única do Gateway")
        client.configure_ingress(definition, definition.tunnel_id, settings["gateway_url"], True, settings["ca_file"], expected_previous=previous)
        self.configuration.configure({"provisioned_gateway_url": settings["gateway_url"], "provisioned_ca_file": settings["ca_file"]}, validate_credentials=False)
        if self.activated and not self.closing.is_set():
            progress("iniciando conector provisionado")
            self._start_with_recovery()
        return self.status()

    def _inspect_publication(self, progress) -> dict[str, Any]:
        settings = self.configuration.settings()
        self._definition(settings)
        if self.origin and any(settings.get(key) != value for key, value in self.origin.items()):
            settings = self.configuration.configure(self.origin, validate_credentials=False)
        progress("obtendo o API Token administrativo na referência KeePass configurada")
        return PublicationRecovery(self.configuration, self._client(settings)).inspect(settings, progress)

    def _recover_publication(self, params: dict[str, Any], progress, rollback: bool = False) -> dict[str, Any]:
        settings = self.configuration.settings()
        self._definition(settings)
        if not rollback and self.origin and any(settings.get(key) != value for key, value in self.origin.items()):
            raise TunnelError("stale_preview", "A origem do Gateway mudou após a prévia; consulte novamente pelo wizard.")
        recovery = PublicationRecovery(self.configuration, self._client(settings))
        if rollback:
            result = recovery.rollback(params.get("preview_id"), settings, progress)
            self._stop_connector()
        else:
            result = recovery.apply(params.get("preview_id"), settings, progress)
        if self.activated and not self.closing.is_set() and self._ingress_ready(self.configuration.settings()):
            progress("iniciando o conector com a publicação confirmada")
            self._start_with_recovery()
        return {**result, "status": self.status()}

    def _install(self, params: dict[str, Any], progress, rollback: bool = False, use_existing: bool = False, *,
                 binary_revision: str | None = None) -> dict[str, Any]:
        installer = CloudflaredInstaller(self.configuration)
        catalog_error = None
        with managed_cloudflared_removal_lock(self.root):
            executable = self._require_active_binary(binary_revision) if binary_revision is not None else None
            if use_existing:
                previous_executable = str(self.configuration.settings().get("cloudflared_executable") or "cloudflared")
                progress("validando e selecionando o executável cloudflared existente")
                verification = {key: params[key] for key in ("expected_version", "expected_digest", "managed_directory") if key in params}
                result = installer.use_existing(True, params.get("executable"), **verification)
                try:
                    unchanged = Path(previous_executable).is_absolute() and Path(previous_executable).resolve() == Path(result["executable"])
                except OSError:
                    unchanged = False
                if unchanged:
                    return result
            elif rollback:
                result = installer.rollback(True)
            else:
                result = installer.install(True, params.get("install_directory"), params.get("adopt") is True, progress, params.get("version"))
                if result.get("status") == "already_current":
                    return result
                if executable is not None:
                    if Path(result["executable"]) == Path(executable):
                        return {**result, "status": "already_current"}
                    try:
                        release_catalog_executable(executable, self._release_catalog_executable)
                    except TunnelError as error:
                        catalog_error = error
                    result["status"] = "updated"
        if self.activated and not self.closing.is_set() and self._ingress_ready(self.configuration.settings()):
            progress("reiniciando conector com o executável selecionado")
            self._stop_connector()
            self._start_with_recovery()
        if catalog_error is not None:
            raise TunnelError("connector_restart_failed", "O cloudflared foi atualizado, mas os conectores do catálogo não reiniciaram.") from catalog_error
        return result

    def _catalog_status(self) -> Any:
        from ..supervisor import endpoint

        try:
            address = endpoint(self.root)
        except FileNotFoundError:
            return {"tunnels": []}
        return call(*address, "cloudflare-management.status", {}, timeout=4)

    def _release_catalog_executable(self, payload: dict[str, Any]) -> Any:
        from ..supervisor import endpoint

        try:
            address = endpoint(self.root)
        except FileNotFoundError:
            return {"released": True}
        return call(*address, "cloudflare-management.release-executable", payload, timeout=45)

    def _require_active_binary(self, revision: str) -> str:
        settings = self.configuration.settings()
        configured = str(settings.get("cloudflared_executable") or "cloudflared")
        return require_active_binary_revision(settings, runtime_cloudflared_path(configured, root=self.root), revision)

    def _update_active_binary(self, revision: str, progress) -> dict[str, Any]:
        """Atualiza a seleção confirmada, preservando o caminho de instalações externas.

        A troca externa pode lançar stale_binary_selection se a seleção mudar ou
        executable_in_use se não for possível pausar os conectores do catálogo.
        connector_restart_failed informa que a nova versão foi gravada e um
        conector não retomou com ela.
        """
        executable = self._require_active_binary(revision)
        if is_managed_cloudflared_path(self.root, executable):
            return self._install({"adopt": True}, progress, binary_revision=revision)

        resume = False
        updated = False
        try:
            with ExitStack() as replacement:
                def before_replace() -> None:
                    nonlocal resume
                    replacement.enter_context(self.start_lock)
                    replacement.enter_context(managed_cloudflared_removal_lock(self.root))
                    self._require_active_binary(revision)
                    progress("liberando o executável nos conectores locais")
                    release_catalog_executable(executable, self._release_catalog_executable)
                    if self.closing.is_set():
                        raise TunnelError("operation_interrupted", "O serviço encerrou antes da troca do executável.")
                    with self.state_lock:
                        process = self.process
                        if (process is None or process.process is None or process.process.poll() is not None
                                or Path(process.executable) != Path(executable)):
                            return
                        progress("pausando o conector da publicação integrada para trocar o executável")
                        self.process = None
                    try:
                        process.stop()
                    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                        with self.state_lock:
                            if process.process.poll() is None:
                                self.process = process
                            else:
                                resume = True
                        raise TunnelError("executable_in_use", "Não foi possível pausar o conector da publicação integrada para atualizar.") from error
                    resume = True
                    if self.closing.is_set():
                        raise TunnelError("operation_interrupted", "O serviço encerrou antes da troca do executável.")

                result = CloudflaredInstaller(self.configuration).update_external(True, executable, progress, before_replace=before_replace)
                updated = result.get("status") == "updated"
                return result
        finally:
            if resume and not self.closing.is_set():
                try:
                    self._start_with_recovery()
                except TunnelError as error:
                    if updated:
                        raise TunnelError("connector_restart_failed", f"O cloudflared foi atualizado, mas o conector não retomou. {error}") from error

    def _managed_executable_in_use(self) -> bool:
        with self.state_lock:
            process = self.process
        if (process is not None and process.process is not None and process.process.poll() is None
                and is_managed_cloudflared_path(self.root, process.executable)):
            return True

        return managed_cloudflared_connector_in_use(self.root, self._catalog_status)

    def _uninstall(self, progress) -> dict[str, str]:
        """Bloqueia a remoção com executable_in_use se um conector usa a instalação."""
        with self.start_lock, managed_cloudflared_removal_lock(self.root):
            if self._managed_executable_in_use():
                raise TunnelError("executable_in_use", "Pare os conectores que usam a instalação gerenciada antes de desinstalar.")
            progress("removendo as versões gerenciadas de cloudflared")
            return CloudflaredInstaller(self.configuration).uninstall(True)

    def _start_with_recovery(self) -> dict[str, Any]:
        try:
            return self._start_connector()
        except TunnelError as error:
            with self.state_lock:
                self.last_error, self.error_code = str(error), error.code
            if error.code not in {"executable_missing", "executable_busy"}:
                self.failed.set()
                self.stopped.set()
            raise

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        """Executa o contrato administrativo; mutações externas exigem confirm=true."""
        if not isinstance(params, dict):
            raise TunnelError("invalid_arguments", "Os parâmetros devem ser um objeto JSON.")
        action = method.removeprefix("cloudflare-tunnel.")
        if action == "status":
            return self.status()
        if action == "activate":
            return self._activate(params)
        if action == "operations.status":
            return self.operations.status(str(params.get("operation_id", "")))
        if action == "inspect-publication":
            return self.operations.start(action, self._inspect_publication)
        if action not in {"configure", "provision", "adopt-publication", "rollback-publication", "install-cloudflared", "update-cloudflared",
                          "update-active-cloudflared",
                          "rollback-cloudflared", "use-cloudflared", "uninstall-cloudflared"}:
            raise TunnelError("unknown_method", "Operação Cloudflare Tunnel não suportada.")
        if params.get("confirm") is not True:
            raise TunnelError("confirmation_required", "A operação administrativa exige confirm=true.")
        if action == "configure":
            values = {key: value for key, value in params.items() if key != "confirm"}
            return self.operations.start(action, lambda progress: self._configure(values, progress))
        if action == "provision":
            return self.operations.start(action, self._provision)
        if action in {"adopt-publication", "rollback-publication"}:
            return self.operations.start(action, lambda progress: self._recover_publication(params, progress, action == "rollback-publication"))
        if action == "uninstall-cloudflared":
            if set(params) != {"confirm"}:
                raise TunnelError("invalid_arguments", "A desinstalação usa somente a pasta gerenciada da instância.")
            return self.operations.start(action, self._uninstall)
        if action == "update-active-cloudflared":
            revision = params.get("binary_revision")
            if set(params) != {"confirm", "binary_revision"} or not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
                raise TunnelError("invalid_arguments", "Informe a revisão da seleção do cloudflared.")
            return self.operations.start(action, lambda progress: self._update_active_binary(revision, progress))
        return self.operations.start(action, lambda progress: self._install(params, progress, action == "rollback-cloudflared", action == "use-cloudflared"))

    def _monitor(self) -> None:
        parent = os.environ.get("ONMYOJI_SUPERVISOR_PID", "")
        expected_parent = int(parent) if parent.isdecimal() else None
        while not self.closing.wait(0.1):
            if os.name != "nt" and expected_parent is not None and os.getppid() != expected_parent:
                self.stopped.set()
                return
            with self.state_lock:
                process = self.process
                if process is not None and process.process is not None and process.process.poll() is not None:
                    self.last_error = "O conector cloudflared encerrou inesperadamente."
                    self.error_code = "connector_exited"
                    self.failed.set()
                    self.stopped.set()
                    return

    def close(self) -> None:
        """Encerra o conector e marca operações pendentes sem repetir suas escritas."""
        self.closing.set()
        self.stopped.set()
        self.operations.close()
        self._stop_connector()
