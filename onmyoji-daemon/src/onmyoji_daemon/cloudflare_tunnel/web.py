"""Contrato JSON privado da página local de publicação Cloudflare no setup."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import hmac
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any
from urllib.parse import urlsplit

from ..mcp.configuration import McpConfiguration, McpConfigurationError
from ..mcp.credentials import CredentialError, KeePassEntryRemoval, KeePassLogin
from ..publication_diagnostics import diagnose
from ..rpc import RpcError, call
from ..setup_initial import InitialSetupError, initial_installation_lock, load_system
from ..state_layout import cloudflare_tunnel_state_path, cloudflared_bin_path
from ..supervisor import endpoint
from .configuration import TunnelConfiguration, TunnelDefinition
from .exception import TunnelError
from .installer import (
    CloudflaredInstaller, asset_name, is_managed_cloudflared_path, managed_cloudflared_binaries,
    managed_cloudflared_connector_in_use, managed_cloudflared_removal_lock, probe_cloudflared, runtime_cloudflared_path,
    system_cloudflared_paths, windows_program_files,
)
from .installation_paths import ensure_cloudflared_outside_configs
from .management.catalog import (
    TUNNEL_ID, TUNNEL_REGISTRATION_FIELDS, TUNNEL_UPDATE_FIELDS, CloudflareManagementCatalog,
    alias, cloudflare_keepass_entry_path, dns_name, field,
)
from .management.remote import ManagementCloudflareClient, zone_api_token
from .recovery import publication_backup_files
from .service import active_binary_revision, release_catalog_executable, require_active_binary_revision
from .web_miniapps import miniapps_bind, miniapps_status, publication_choices


CONFIG_FIELDS = ("account_id", "zone_id", "hostname", "credential_profile", "credential_entry_path")
CATALOG_FIELDS = {
    "save_account": ("alias", "account_id", "credential_profile", "credential_entry_path"),
    "save_zone": ("alias", "account", "zone_id", "domain", "credential_profile", "credential_entry_path", "credential_source"),
    "save_tunnel": ("alias", "account", "name", "tunnel_id"),
}
ACCOUNT_REFERENCE_FIELDS = ("alias", "credential_profile", "credential_entry_path", "credential_path_mode")
ACCOUNT_CREDENTIAL_FIELDS = ("credential_mode", "credential_path_mode", "api_token", "keepass_ticket")
ACCOUNT_CONFIRMATION_TTL = 300
ACCOUNT_KEEPASS_TTL = 600
ACCOUNT_REMOTE_ERRORS = {"cloudflare_http_error", "cloudflare_rejected", "cloudflare_unavailable", "cloudflare_token_inactive", "invalid_response"}
REGISTERED_TUNNEL_ACTIONS = {
    "update_tunnel": ("update-registered-tunnel", TUNNEL_UPDATE_FIELDS),
    "set_tunnel_active": ("set-registered-tunnel-active", ("alias", "revision", "active", "confirm")),
    "delete_registered_tunnel": ("delete-registered-tunnel", ("alias", "revision", "confirm")),
    "test_registered_tunnel": ("test-registered-tunnel", ("alias", "revision")),
    "repair_registered_tunnel": ("repair-registered-tunnel", ("alias", "revision", "repair_id", "confirm")),
}
MANAGEMENT_ACTIONS = {
    "diagnose_access": ("diagnose", ("account", "zone")),
    "list_tunnels": ("list-tunnels", ("account",)),
    "inspect_remote_tunnel": ("inspect-remote-tunnel", ("account", "tunnel_id")),
    "list_dns_records": ("list-dns-records", ("zone", "query", "record_type", "page")),
    "prepare_remote_tunnel_delete": ("prepare-delete-remote-tunnel", ("account", "tunnel_id")),
    "cleanup_remote_tunnel_connections": ("cleanup-remote-tunnel-connections", ("account", "tunnel_id", "cleanup_ticket", "confirm")),
    "delete_remote_tunnel": ("delete-remote-tunnel", ("account", "tunnel_id", "delete_ticket", "confirm")),
    "import_gateway": ("import-gateway", ("confirm",)),
    "start_connector": ("start-connector", ("tunnel", "confirm")),
    "stop_connector": ("stop-connector", ("tunnel", "confirm")),
    "restart_connector": ("restart-connector", ("tunnel", "confirm")),
    "management_operation_status": ("operations.status", ("operation_id",)),
    **REGISTERED_TUNNEL_ACTIONS,
}
ACTIONS = {
    "status": ("inspect_versions",),
    "inspect_binary": ("path", "version", "online"),
    "use_binary": ("path", "version", "confirm"),
    "install_binary": ("path", "version", "confirm"),
    "update_binary": ("binary_revision", "confirm"),
    "uninstall_binary": ("confirm",),
    "configure": (*CONFIG_FIELDS, "revision", "confirm"),
    "diagnose": (),
    "diagnose_executable": (),
    "inspect_publication": ("confirm",),
    "adopt_publication": ("preview_id", "confirm"),
    "provision": ("preview_id", "confirm"),
    "rollback_publication": ("preview_id", "confirm"),
    "rollback_binary": ("confirm",),
    "operation_status": ("operation_id",),
    "miniapps_status": (),
    "miniapps_bind": ("revision", "zone_alias", "hostname", "confirm", "register_hostname"),
    **{action: (*fields, "revision", "confirm") for action, fields in CATALOG_FIELDS.items()},
    "save_account": (*CATALOG_FIELDS["save_account"], *ACCOUNT_CREDENTIAL_FIELDS, "revision", "confirm", "confirmation_key", "confirmation_ticket"),
    "save_zone": (*CATALOG_FIELDS["save_zone"], "credential_path_mode", "revision", "confirm"),
    "test_account_credentials": (*CATALOG_FIELDS["save_account"], *ACCOUNT_CREDENTIAL_FIELDS, "revision", "confirmation_key"),
    "test_zone_credentials": (*CATALOG_FIELDS["save_zone"], "credential_path_mode", "revision"),
    "validate_account_keepass": (*ACCOUNT_REFERENCE_FIELDS, "revision", "confirmation_key"),
    "test_saved_account": ("alias", "revision", "credential_profile", "credential_entry_path"),
    "delete_account": ("alias", "revision", "confirm", "delete_keepass"),
    "delete_zone": ("alias", "revision", "confirm"),
    "register_tunnel": TUNNEL_REGISTRATION_FIELDS,
    **{action: spec[1] for action, spec in MANAGEMENT_ACTIONS.items()},
}
CONFIRMED = frozenset(ACTIONS) - {"status", "miniapps_status", "inspect_binary", "diagnose", "diagnose_executable", "test_account_credentials", "test_zone_credentials", "validate_account_keepass",
                                 "test_saved_account", "diagnose_access", "list_tunnels", "list_dns_records", "operation_status", "management_operation_status",
                                 "test_registered_tunnel", "inspect_remote_tunnel", "prepare_remote_tunnel_delete"}
ID = re.compile(r"[a-f0-9]{32}")
VERSION = re.compile(r"v?\d{4}\.\d+\.\d+")
MAX_BINARY = 256 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
PUBLICATION_STATES = {"applied", "applying", "failed", "rolling_back"}
OPERATION_STATES = {"queued", "running", "succeeded", "failed", "interrupted", "cancelled"}
TOKEN_TEXT = re.compile(r"(?i)\b(?:Bearer\s+\S+|(?:token|secret|password)\s*[=:]\s*\S+|cf[uat]t?_[a-z0-9_-]{12,}|eyJ[a-z0-9_=-]{40,})")


class AccountRemoteError(TunnelError):
    """Falha sanitizada de uma verificação da conta na API remota."""


class AccountConfirmationRequired(TunnelError):
    """Oferece nova confirmação para um cadastro cuja verificação remota falhou."""

    def __init__(self, error: AccountRemoteError, ticket: str):
        super().__init__("confirmation_required", str(error) + " Confirme se deseja cadastrar a conta sem acesso verificado.")
        self.ticket = ticket


def _text(value: Any, maximum: int = 1024) -> str:
    if not isinstance(value, str):
        return ""
    return TOKEN_TEXT.sub("[redigido]", value[:maximum])


def _url(value: Any) -> str:
    """Publica somente URLs de origens HTTP sem parâmetros ou autenticação."""
    try:
        url = urlsplit(value) if isinstance(value, str) else None
        if url and url.scheme in {"http", "https"} and url.hostname and not (url.username or url.password or url.query or url.fragment):
            return _text(url.geturl(), 512)
    except ValueError:
        pass
    return ""


def _field(payload: dict[str, Any], name: str, maximum: int = 1024) -> str:
    value = payload.get(name, "")
    if not isinstance(value, str) or len(value) > maximum or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise TunnelError("invalid_arguments", f"Valor inválido para {name}.")
    return value.strip()


def _id(payload: dict[str, Any], name: str) -> str:
    value = _field(payload, name, 32)
    if not ID.fullmatch(value):
        raise TunnelError("invalid_arguments", f"Identificador inválido para {name}.")
    return value


def _version(payload: dict[str, Any]) -> str | None:
    version = _field(payload, "version", 20)
    if version and not VERSION.fullmatch(version):
        raise TunnelError("invalid_release", "Informe uma versão estável do cloudflared no formato AAAA.M.N.")
    return version or None


def _active_binary(settings: dict[str, Any], root: Path) -> str:
    configured = settings.get("cloudflared_executable") or "cloudflared"
    return runtime_cloudflared_path(configured, root=root) if isinstance(configured, str) else ""


def _local_path(value: str | Path, *, allow_missing: bool = False) -> Path:
    """Restringe a seleção a caminhos locais normais, sem redirecionamentos."""
    path = Path(value)
    invalid = not path.is_absolute() or ".." in path.parts
    if os.name == "nt":
        invalid = invalid or not re.fullmatch(r"[A-Za-z]:", path.drive) or any(
            ":" in component or component.rstrip(" .") != component for component in path.parts[1:]
        ) or path.is_reserved()
        if not invalid:
            from ctypes import windll
            # DRIVE_REMOVABLE, DRIVE_FIXED e DRIVE_RAMDISK são locais.
            invalid = windll.kernel32.GetDriveTypeW(path.anchor) not in {2, 3, 6}
    elif path.parts[1:2] in {("dev",), ("proc",), ("sys",)} or str(value).startswith("//"):
        invalid = True
    if invalid:
        raise TunnelError("invalid_path", "Informe um caminho absoluto em disco local, sem links ou dispositivos.")
    for component in (*reversed(path.parents), path):
        if component.is_symlink() or (hasattr(component, "is_junction") and component.is_junction()):
            raise TunnelError("invalid_path", "O caminho não pode passar por links ou junctions.")
        try:
            attributes = getattr(component.lstat(), "st_file_attributes", 0)
        except FileNotFoundError:
            if allow_missing:
                return path
            raise
        if attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise TunnelError("invalid_path", "O caminho não pode passar por um ponto de redirecionamento.")
    return path


def _binary_path(value: str | Path, root: Path) -> Path:
    ensure_cloudflared_outside_configs(root, value)
    path = _local_path(value)
    ordinary = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    if path.name.casefold() not in {ordinary, asset_name()}:
        raise TunnelError("invalid_executable", "Selecione cloudflared ou o executável da release oficial desta plataforma.")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BINARY:
        raise TunnelError("invalid_executable", "O cloudflared deve ser um arquivo regular de até 256 MiB.")
    if os.name != "nt" and not os.access(path, os.X_OK):
        raise TunnelError("invalid_executable", "O usuário atual não pode executar o arquivo encontrado.")
    return path


def _official_release(requested: str | None) -> tuple[str, str, int]:
    release = CloudflaredInstaller._release(requested)
    version, name = release.get("tag_name"), asset_name()
    if not isinstance(version, str) or not VERSION.fullmatch(version) or release.get("draft") or release.get("prerelease"):
        raise TunnelError("invalid_release", "A fonte oficial não confirmou uma versão estável.")
    assets = release.get("assets")
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name] if isinstance(assets, list) else []
    if len(matches) != 1:
        raise TunnelError("asset_unavailable", "A versão oficial não oferece o binário desta plataforma.")
    asset = matches[0]
    digest, size = asset.get("digest"), asset.get("size")
    expected_url = f"https://github.com/cloudflare/cloudflared/releases/download/{version}/{name}"
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest) or type(size) is not int or not 0 < size <= MAX_BINARY or asset.get("browser_download_url") != expected_url:
        raise TunnelError("invalid_release", "A fonte oficial não confirmou tamanho e SHA-256 para o binário.")
    if requested is not None and version.removeprefix("v") != requested.removeprefix("v"):
        raise TunnelError("invalid_release", "A fonte oficial não confirmou a versão solicitada.")
    return version, digest.lower(), size


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def _same_path(path: Path, candidate: Any) -> bool:
    return isinstance(candidate, str) and Path(candidate).is_absolute() and path == Path(candidate)


def _registered_binary(path: Path, settings: dict[str, Any], *, managed: bool) -> tuple[str, str] | None:
    records = [("cloudflared_executable", "managed_version", "managed_digest"),
               ("previous_executable", "previous_version", "previous_digest")]
    if not managed:
        records.insert(0, ("verified_external_executable", "verified_external_version", "verified_external_digest"))
    for executable, release, fingerprint in records:
        version, digest = settings.get(release), settings.get(fingerprint)
        if (_same_path(path, settings.get(executable)) and isinstance(version, str) and VERSION.fullmatch(version)
                and isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)):
            return version.removeprefix("v"), digest.lower()
    return None


def _trusted_system_binary(path: Path) -> bool:
    if os.name == "nt":
        return any(path.is_relative_to(base) for base in windows_program_files())
    if path.parent not in {Path("/usr/bin"), Path("/usr/local/bin"), Path("/bin"), Path("/usr/local/sbin"), Path("/usr/sbin"), Path("/opt/cloudflared")}:
        return False
    return all(info.st_uid == 0 and not info.st_mode & 0o022 for info in (path.stat(), *(parent.stat() for parent in path.parents)))


def _known_binary(path: Path, settings: dict[str, Any], *, managed: bool, probe_timeout: float = 10) -> dict[str, str] | None:
    """Identifica bytes oficiais ou sonda somente um executável já autorizado localmente."""
    registered = _registered_binary(path, settings, managed=managed)
    stale_external = TunnelError("checksum_mismatch", "O arquivo externo mudou desde a última verificação e sua versão atual não foi confirmada.")
    if registered:
        version, digest = registered
        if _digest(path) == digest:
            return {"executable": str(path), "version": version, "digest": digest}
        if managed:
            raise TunnelError("checksum_mismatch", "O executável gerenciado foi alterado desde a instalação.")

    authorized = False
    for key, fingerprint in (("cloudflared_executable", "managed_digest"), ("previous_executable", "previous_digest")):
        if _same_path(path, settings.get(key)):
            digest = settings.get(fingerprint)
            if managed and digest:
                if _digest(path) != str(digest).lower():
                    raise TunnelError("checksum_mismatch", "O executável gerenciado foi alterado desde a instalação.")
                return probe_cloudflared(path, timeout=probe_timeout)
            authorized = not managed
            break
    if authorized or (not managed and _trusted_system_binary(path)):
        try:
            return probe_cloudflared(path, timeout=probe_timeout)
        except (OSError, TunnelError) as error:
            if registered:
                raise stale_external from error
            raise
    if registered:
        raise stale_external
    return None


def _binary_candidate_error(path: str | Path, error: OSError | RpcError | TunnelError) -> dict[str, str]:
    if isinstance(error, (RpcError, TunnelError)):
        code, message = error.code or "invalid_executable", _text(str(error), 400)
    elif isinstance(error, FileNotFoundError):
        code, message = "executable_missing", "O executável não foi encontrado nesse caminho."
    else:
        code, message = "invalid_executable", "Não foi possível ler o executável."
    return {"executable": str(path), "code": code, "message": message}


def _binary_names() -> tuple[str, str]:
    return ("cloudflared.exe" if os.name == "nt" else "cloudflared", asset_name())


def _managed_layout(path: Path) -> tuple[Path, str] | None:
    if path.name.casefold() in _binary_names() and path.parent.parent.name == "versions" and VERSION.fullmatch(path.parent.name):
        return path.parent.parent.parent, path.parent.name
    return None


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.removeprefix("v").split(".")))


def _verified_binary(path: Path, release: tuple[str, str, int]) -> dict[str, str]:
    version, digest, size = release
    if path.stat().st_size != size or _digest(path) != digest:
        raise TunnelError("checksum_mismatch", "O arquivo não corresponde ao SHA-256 da release oficial consultada.")
    return {"executable": str(path), "version": version.removeprefix("v")}


def _revision(settings: dict[str, Any]) -> str:
    keys = (*CONFIG_FIELDS, "catalog_zone_alias", "publication_scope", "dns_credential_profile", "dns_credential_entry_path")
    values = {key: settings.get(key) for key in keys}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _public_settings(settings: dict[str, Any]) -> dict[str, str]:
    keys = (*CONFIG_FIELDS, "tunnel_id", "tunnel_name", "cloudflared_executable", "managed_version", "previous_executable", "previous_version")
    return {key: _text(settings.get(key)) for key in keys}


def _public_tunnel(values: dict[str, Any]) -> dict[str, Any]:
    keys = ("configured", "provisioned", "running", "connected", "ingress_ready", "activated", "cloudflared_available")
    return {**{key: values.get(key) is True for key in keys},
            "gateway_url": _url(values.get("gateway_url")), "ca_configured": bool(values.get("ca_file")),
            "error_code": _text(values.get("error_code"), 80), "last_error": _text(values.get("last_error"), 400)}


def _public_operation(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not ID.fullmatch(str(raw.get("operation_id", ""))) or raw.get("state") not in OPERATION_STATES:
        raise TunnelError("invalid_response", "O Daemon não retornou o estado de uma operação Cloudflare.")
    data = {key: _text(raw[key], 420) for key in ("operation_id", "operation", "state", "progress", "error_code", "error") if key in raw}
    result = raw.get("result")
    if isinstance(result, dict):
        fields = ("status", "preview_id", "hostname", "tunnel_id", "tunnel_name", "configured_tunnel_id", "dns_action", "token_verification",
                  "version", "executable", "previous_executable", "message")
        public = {key: _text(result[key], 512) for key in fields if isinstance(result.get(key), str)}
        public.update({key: _url(result[key]) for key in ("current_origin", "new_origin") if key in result})
        for key in ("configuration_changes", "running", "connected", "ingress_ready", "provisioned", "configured"):
            if type(result.get(key)) is bool:
                public[key] = result[key]
        data["result"] = public
    return data


class CloudflareWebSetup:
    """Lê configuração offline e delega operações de publicação ao Supervisor."""

    def __init__(self, root: Path):
        self.root = root
        self.configuration = TunnelConfiguration(root)

    def _call(self, method: str, payload: dict[str, Any] | None = None, *, timeout: int = 4) -> Any:
        try:
            address = endpoint(self.root)
            if address[0] not in LOCAL_HOSTS or not 1 <= address[1] <= 65535 or not address[2]:
                raise ValueError("endpoint")
            return call(*address, method, payload or {}, timeout=timeout)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise TunnelError("daemon_unavailable", "O Daemon local não respondeu. Confira o Processo/Serviço do Daemon e consulte seu estado antes de repetir.") from error

    def _service(self, name: str, *, start: bool = False) -> dict[str, Any]:
        status = self._call("status", {"service": name})
        if start and isinstance(status, dict) and status.get("state") != "running":
            status = self._call("start", {"service": name}, timeout=25)
        if not isinstance(status, dict) or (start and status.get("state") != "running"):
            raise TunnelError("service_unavailable", f"O serviço {name} não confirmou a inicialização. Consulte o diagnóstico.")
        return status

    def _started_operation(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        return _public_operation(self._call("cloudflare-tunnel." + action, params))

    def _operation(self, identifier: str) -> Any:
        try:
            return self._call("cloudflare-tunnel.operations.status", {"operation_id": identifier})
        except (TunnelError, RpcError) as error:
            if error.code not in {None, "daemon_unavailable", "service_unavailable"}:
                raise
        # Uma operação pode ter sido registrada antes do encerramento do serviço.
        try:
            path = cloudflare_tunnel_state_path(self.root) / "operations.json"
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("operation history size")
            history = json.loads(path.read_text(encoding="utf-8"))
            result = history["operations"][identifier]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise TunnelError("operation_unavailable", "O estado da operação não está disponível. Consulte o diagnóstico antes de repetir.") from error
        if not isinstance(result, dict) or result.get("operation_id") != identifier:
            raise TunnelError("invalid_operation_state", "O histórico da operação Cloudflare é inválido.")
        return result

    def _default_entry(self) -> str:
        identity = load_system(self.root).get("shikigami_identity") or self.root.name
        for prefix in ("Shikigami-", "Onmyoji-", "Onmyōji-"):
            if isinstance(identity, str) and identity.startswith(prefix) and identity == self.root.name:
                identity = identity.removeprefix(prefix)
                break
        return _text(f"{identity or 'Shikigami'}/Serviço/CloudflareTunnel:APIToken")

    def _keepass_entry_path(self, entry_kind: str, entry_alias: str) -> str:
        return cloudflare_keepass_entry_path(self.root, entry_kind, entry_alias)

    def _install_directory(self) -> Path:
        return cloudflared_bin_path(self.root)

    def _system_inventory(self, settings: dict[str, Any]) -> tuple[str, list[Path]]:
        paths: list[str] = []
        resolved = _active_binary(settings, self.root)
        try:
            runtime = self._call("cloudflare-tunnel.executable-inventory", timeout=3)
            if isinstance(runtime, dict) and isinstance(runtime.get("paths"), list) and isinstance(runtime.get("resolved"), str):
                paths.extend(path for path in runtime["paths"] if isinstance(path, str))
                if runtime["resolved"]:
                    resolved = str(ensure_cloudflared_outside_configs(self.root, runtime["resolved"]))
                else:
                    resolved = ""
        except (TunnelError, RpcError):
            pass
        paths.extend(system_cloudflared_paths(root=self.root))
        result = []
        for path in dict.fromkeys(Path(value) for value in paths if Path(value).is_absolute()):
            try:
                ensure_cloudflared_outside_configs(self.root, path)
                result.append(path)
            except TunnelError:
                continue
        return resolved, result

    @staticmethod
    def _version_paths(directory: Path) -> list[Path]:
        try:
            folder = _local_path(directory / "versions")
            versions = [path for path in islice(folder.iterdir(), 200) if VERSION.fullmatch(path.name)]
        except (OSError, TunnelError):
            return []
        return [version / name for version in sorted(versions, key=lambda item: _version_key(item.name), reverse=True) for name in _binary_names()]

    def _read_candidate_version(self, path: Path, settings: dict[str, Any], *, managed: bool,
                                active_in_daemon: bool) -> dict[str, str] | None:
        """Consulta o Supervisor só para a seleção ativa, sem enviar um caminho."""
        local_error = None
        try:
            known = _known_binary(path, settings, managed=managed, probe_timeout=2)
            if known is not None:
                return known
        except (OSError, TunnelError) as error:
            if managed or not active_in_daemon:
                raise
            local_error = error

        if active_in_daemon and not managed:
            try:
                reported = self._call("cloudflare-tunnel.executable-version", timeout=3)
            except (RpcError, TunnelError) as error:
                if local_error is not None:
                    raise local_error from error
                raise
            if (isinstance(reported, dict) and _same_path(path, reported.get("executable"))
                    and isinstance(version := reported.get("version"), str) and VERSION.fullmatch(version)):
                return {"executable": str(path), "version": version.removeprefix("v")}
        if local_error is not None:
            raise local_error
        return None

    def _binary_candidates(
        self, settings: dict[str, Any], active: str, previous: str, *, inspect_versions: bool,
        managed_paths: list[Path], daemon_running: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        candidates, errors = [], []
        directory = self._install_directory()
        paths = [Path(value) for value in (active, previous) if value]
        if inspect_versions:
            paths.extend(sorted(managed_paths, key=lambda path: _version_key(path.parent.name), reverse=True))
        for value in dict.fromkeys(paths):
            try:
                path = _binary_path(value, self.root)
                layout = _managed_layout(path)
                managed_version = layout[1].removeprefix("v") if layout and layout[0] == directory else None
                is_active = _same_path(path, active)
                is_previous = _same_path(path, previous)
                system = _trusted_system_binary(path)
            except (OSError, TunnelError) as error:
                if inspect_versions:
                    errors.append(_binary_candidate_error(value, error))
                continue
            recorded = any(_same_path(path, settings.get(key)) for key in ("cloudflared_executable", "previous_executable"))
            verified = False
            selectable = bool(managed_version) or system or recorded
            if inspect_versions:
                version = None
                try:
                    identified = self._read_candidate_version(path, settings, managed=bool(managed_version),
                                                              active_in_daemon=is_active and daemon_running)
                    if identified:
                        version, verified = identified["version"], True
                        selectable |= "digest" in identified
                    elif managed_version:
                        version = managed_version
                    else:
                        raise TunnelError("unverified_executable", "Use Verificar caminho para comparar o executável com a release oficial.")
                except (OSError, RpcError, TunnelError) as error:
                    errors.append(_binary_candidate_error(path, error))
                    selectable = False
            else:
                registration = _registered_binary(path, settings, managed=True) if managed_version else None
                version = registration[0] if registration else managed_version
            system_source = (system or (is_active and (settings.get("cloudflared_executable") or "cloudflared") == "cloudflared")
                             or (is_previous and settings.get("previous_executable") == "cloudflared"))
            source = "managed" if managed_version else "system" if system_source else "manual"
            candidates.append({"executable": str(path), "version": version, "source": source,
                               "verified": verified, "selectable": selectable,
                               "active": is_active, "previous": is_previous})
        if inspect_versions:
            for value, key in ((active, "cloudflared_executable"), (previous, "previous_executable")):
                configured = settings.get(key)
                if not value and isinstance(configured, str) and Path(configured).is_absolute():
                    try:
                        _binary_path(configured, self.root)
                    except (OSError, TunnelError) as error:
                        errors.append(_binary_candidate_error(configured, error))
                    else:
                        errors.append(_binary_candidate_error(configured, TunnelError(
                            "executable_unavailable", "O executável configurado está indisponível no ambiente atual.")))
        return candidates, errors

    def _management_status(self, daemon_running: bool) -> dict[str, Any]:
        try:
            if daemon_running and self._service("cloudflare-management").get("state") == "running":
                return self._call("cloudflare-management.status")
        except (TunnelError, RpcError):
            pass
        try:
            return CloudflareManagementCatalog(self.root).status()
        except TunnelError as error:
            return {"error": _text(str(error))}

    def _rollback_previews(self) -> list[dict[str, str]]:
        backups = []
        for path in publication_backup_files(self.configuration):
            try:
                if path.stat().st_size > 1024 * 1024:
                    continue
                snapshot = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(snapshot, dict) or snapshot.get("preview_id") != path.stem or snapshot.get("state") not in PUBLICATION_STATES:
                continue
            settings = snapshot.get("settings_before")
            backups.append({"preview_id": path.stem, "state": snapshot["state"], "tunnel_name": _text(snapshot.get("tunnel_name")),
                            "hostname": _text(settings.get("hostname")) if isinstance(settings, dict) else ""})
            if len(backups) == 20:
                break
        return backups

    def status(self, *, include_management: bool = True, inspect_versions: bool = False) -> dict[str, Any]:
        """Fornece o estado local e, quando solicitado, verifica versões de binários conhecidos."""
        issue = None
        try:
            settings = self.configuration.settings()
        except TunnelError as error:
            settings, issue = {}, {"code": error.code, "message": str(error)}
        try:
            profiles = McpConfiguration(self.root).vault_profile_names()
        except (McpConfigurationError, KeyError, TypeError, OSError):
            profiles = []
        binary = _active_binary(settings, self.root)
        tunnel = {
            "configured": TunnelConfiguration.is_configured(settings),
            "provisioned": TunnelConfiguration.is_configured(settings) and bool(settings.get("tunnel_id")),
            "cloudflared_available": bool(binary),
            "gateway_url": settings.get("gateway_url"),
            "ca_file": settings.get("ca_file"),
        }
        service, gateway, daemon_running = {}, {}, False
        try:
            ping = self._call("ping", timeout=2)
            daemon_running = isinstance(ping, dict) and ping.get("state") == "running"
            if daemon_running:
                service = self._service("cloudflare-tunnel")
                if service.get("state") == "running":
                    live = self._call("cloudflare-tunnel.status")
                    if isinstance(live, dict):
                        tunnel.update(live)
                        resolved = live.get("cloudflared_resolved")
                        if isinstance(resolved, str):
                            binary = resolved if resolved and Path(resolved).is_absolute() else ""
                else:
                    try:
                        runtime = self._call("cloudflare-tunnel.executable-inventory", timeout=2)
                    except (TunnelError, RpcError):
                        runtime = None
                    if isinstance(runtime, dict) and isinstance(resolved := runtime.get("resolved"), str):
                        binary = resolved if resolved and Path(resolved).is_absolute() else ""
                        tunnel["cloudflared_available"] = bool(binary)
                if self._service("gateway").get("state") == "running":
                    live = self._call("gateway.status")
                    if isinstance(live, dict):
                        gateway = {
                            "ready": live.get("ready") is True, "http_url": _url(live.get("http_url")),
                            "public_origin": _url(live.get("public_origin")),
                            "publication_health": live.get("publication_health") if isinstance(live.get("publication_health"), dict) else {},
                        }
        except (TunnelError, RpcError):
            pass
        directory = self._install_directory()
        previous = str(settings.get("previous_executable") or "")
        previous_path = _active_binary({"cloudflared_executable": previous}, self.root) if previous else ""
        try:
            managed_paths = managed_cloudflared_binaries(self.root)
        except (OSError, TunnelError):
            managed_paths = []
        candidates, candidate_errors = self._binary_candidates(
            settings, binary, previous_path, inspect_versions=inspect_versions,
            managed_paths=managed_paths, daemon_running=daemon_running,
        )
        active = next((item for item in candidates if item["active"]), {})
        binary_source = active.get("source", "")
        if binary and not binary_source:
            binary_source = "system" if (settings.get("cloudflared_executable") or "cloudflared") == "cloudflared" else "manual"
        result = {
            "settings": _public_settings(settings), "configuration_issue": issue, "revision": _revision(settings),
            "vault_profiles": [_text(profile, 100) for profile in profiles], "default_entry_path": self._default_entry(),
            "account_entry_path_template": _text(self._keepass_entry_path("Conta", "{alias}"), 512),
            "zone_entry_path_template": _text(self._keepass_entry_path("Zona", "{domain}"), 512),
            "install_directory": str(directory), "inspection_path": "", "daemon_running": daemon_running,
            "managed_installed": bool(managed_paths),
            "managed_uninstall_blocked": tunnel.get("running") is True and
            is_managed_cloudflared_path(self.root, str(tunnel.get("cloudflared_running_executable") or binary)),
            "active_binary": binary, "active_binary_version": active.get("version") or "",
            "active_binary_revision": active_binary_revision(settings, binary) if issue is None else "",
            "active_binary_source": binary_source, "active_binary_available": bool(binary), "previous_binary_available": bool(previous_path),
            "binary_candidates": candidates, "binary_candidate_errors": candidate_errors,
            "tunnel": _public_tunnel(tunnel), "state": _text(service.get("state"), 30), "enabled": service.get("enabled") is True,
            "gateway": gateway, "rollback_previews": self._rollback_previews(),
        }
        if include_management:
            management = result["management"] = self._management_status(daemon_running)
            result["managed_uninstall_blocked"] |= any(
                item.get("running") is True and is_managed_cloudflared_path(self.root, str(item.get("executable") or ""))
                for item in management.get("tunnels", [])
            )
            publication_choices(self, result)
        return result

    def _diagnose_executable(self) -> dict[str, Any]:
        """Inspeciona somente a seleção local do binário e os pré-requisitos de instalação."""
        settings = self.configuration.settings()
        checks = []
        verified = None
        selected, _paths = self._system_inventory(settings)
        if selected:
            try:
                verified = _known_binary(_binary_path(selected, self.root), settings,
                                         managed=is_managed_cloudflared_path(self.root, selected))
                checks.append({"state": "ok" if verified else "warning", "label": "Executável",
                               "detail": f"{selected} · versão {verified['version']}" if verified else selected,
                               "action": "" if verified else "Use Verificar executável para conferir o SHA-256 da versão oficial."})
            except (TunnelError, OSError) as error:
                checks.append({"state": "failed", "label": "Executável", "detail": _text(str(error))})
        else:
            detail = "Executável ainda não encontrado."
            try:
                if configured := settings.get("cloudflared_executable"):
                    ensure_cloudflared_outside_configs(self.root, configured)
            except TunnelError as error:
                detail = str(error)
            checks.append({"state": "missing", "label": "Executável", "detail": detail,
                           "action": "Selecione uma instalação existente ou instale a versão oficial."})
        try:
            checks.append({"state": "ok", "label": "Plataforma", "detail": asset_name()})
            directory = _local_path(self._install_directory(), allow_missing=True)
            existing = next((path for path in (directory, *directory.parents) if path.exists()), directory)
            ready = existing.is_dir() and os.access(existing, os.W_OK | os.X_OK)
            checks.append({"state": "ok" if ready else "failed", "label": "Pasta gerenciada", "detail": str(directory),
                           "action": "" if ready else "Verifique o acesso de escrita da conta operacional."})
        except (TunnelError, OSError) as error:
            checks.append({"state": "failed", "label": "Instalação gerenciada", "detail": _text(str(error))})
        return {"checks": checks, "active_binary": selected, "active_binary_version": verified["version"] if selected and verified else ""}

    def _inspect_binary(self, payload: dict[str, Any]) -> dict[str, Any]:
        requested_path = _field(payload, "path", 4096)
        settings = self.configuration.settings()
        requested, online = _version(payload), payload.get("online", True)
        if type(online) is not bool:
            raise TunnelError("invalid_arguments", "online deve ser um valor booleano.")
        active, system_paths = self._system_inventory(settings)
        directory = self._install_directory()
        previous = settings.get("previous_executable")
        errors = []
        requested_file = None
        managed_paths = self._version_paths(directory)
        if requested_path:
            ensure_cloudflared_outside_configs(self.root, requested_path)
            path = _local_path(requested_path, allow_missing=True)
            if path.is_dir():
                paths = [folder / name for folder in (path, path / "bin") for name in _binary_names()]
                paths.extend(self._version_paths(path))
                paths.extend(Path(value) for value in (active, previous) if isinstance(value, str) and Path(value).is_absolute() and Path(value).is_relative_to(path))
            else:
                paths = [path]
                requested_file = path
            paths.extend(managed_paths)
        else:
            paths = [Path(value) for value in (active, previous) if isinstance(value, str) and Path(value).is_absolute()]
            paths.extend(directory / name for name in _binary_names())
            paths.extend(managed_paths)
            paths.extend(system_paths)
        release, latest_error = None, None
        if online:
            try:
                release = _official_release(requested)
            except TunnelError as error:
                latest_error = str(error)
        candidates = []
        for candidate in dict.fromkeys(paths):
            enabled, confirmed, version, source = False, False, None, "manual"
            try:
                if not candidate.exists() and not candidate.is_symlink():
                    if candidate == requested_file:
                        errors.append(_binary_candidate_error(candidate, FileNotFoundError()))
                    continue
                binary = _binary_path(candidate, self.root)
                layout = _managed_layout(binary)
                managed = layout is not None and layout[0] == directory
                configured = settings.get("cloudflared_executable") or "cloudflared"
                recorded = any(_same_path(binary, value) for value in (configured, previous))
                discovered = _trusted_system_binary(binary) or (not recorded and binary in system_paths)
                discovered |= _same_path(binary, active) and configured == "cloudflared"
                source = "managed" if managed else "system" if discovered else "manual"
                try:
                    verified = _known_binary(binary, settings, managed=managed)
                except TunnelError as error:
                    if managed or release is None or error.code != "checksum_mismatch":
                        raise
                    verified = None
                if verified is None and release is not None and (not managed or layout is None or _version_key(layout[1]) == _version_key(release[0])):
                    verified = _verified_binary(binary, release)
                confirmed = verified is not None
                version = verified["version"] if verified else layout[1].removeprefix("v") if managed and layout else None
                enabled = confirmed or bool(managed and layout)
                if not enabled:
                    errors.append(_binary_candidate_error(candidate, TunnelError(
                        "unverified_executable", "Use Verificar caminho para comparar o executável com a release oficial.")))
            except (OSError, TunnelError) as error:
                errors.append(_binary_candidate_error(candidate, error))
                if not isinstance(error, TunnelError) or error.code != "checksum_mismatch":
                    continue
            candidates.append({"executable": str(candidate), "version": version, "source": source, "verified": confirmed,
                               "selectable": enabled, "active": _same_path(candidate, active), "previous": _same_path(candidate, previous)})
        latest = release[0].removeprefix("v") if release and requested is None else None
        current = next((item["version"] for item in candidates if item["active"] and item["verified"]), None)
        return {"path": requested_path, "candidates": candidates, "errors": errors, "latest_version": latest, "latest_error": latest_error,
                "update_available": _version_key(current) < _version_key(latest) if latest and current else None}

    def _configure(self, payload: dict[str, Any]) -> dict[str, Any]:
        values = {key: _field(payload, key) for key in CONFIG_FIELDS}
        for key in ("account_id", "zone_id", "hostname"):
            values[key] = values[key].lower()
        if not ID.fullmatch(values["account_id"]) or not ID.fullmatch(values["zone_id"]):
            raise TunnelError("invalid_definition", "Account ID e Zone ID precisam de 32 caracteres hexadecimais.")
        TunnelDefinition(values["account_id"], values["zone_id"], values["hostname"]).validate()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", values["credential_profile"]) or not values["credential_entry_path"] or TOKEN_TEXT.search(values["credential_entry_path"]):
            raise TunnelError("invalid_credential_reference", "Informe o perfil e o caminho da entrada KeePass que armazena o API Token.")
        return self._save_configuration(values, _field(payload, "revision", 64))

    def _save_configuration(self, values: dict[str, Any], revision: str, *, register_hostname: bool = False) -> dict[str, Any]:
        """Aplica a configuração integrada pela autoridade local responsável."""
        with initial_installation_lock(self.root):
            current = self.configuration.settings()
            if not re.fullmatch(r"[a-f0-9]{64}", revision) or revision != _revision(current):
                raise TunnelError("stale_config", "A configuração foi alterada. Recarregue a página antes de salvar.")
            if current.get("tunnel_id") and any(values.get(key, current.get(key)) != current.get(key)
                                                for key in ("account_id", "zone_id", "hostname")):
                raise TunnelError("publication_migration_required", "A publicação já está ativa. Preserve o endereço atual dos links e callbacks.")
            if not current.get("account_id") and (self.configuration.path.parent.parent / "mini-apps" / "tunnel.toml").is_file():
                raise TunnelError("legacy_configuration", "Migre a configuração de publicação antiga pelo setup para preservar o Tunnel e seu endereço.")
            try:
                service = self._service("cloudflare-tunnel")
            except TunnelError as error:
                # Somente a ausência de endpoint permite escrever por fora do
                # serviço. Uma RPC indisponível pode ocultar um daemon ativo.
                if error.code != "daemon_unavailable" or not isinstance(error.__cause__, FileNotFoundError):
                    raise
                service = {}
            if service.get("state") == "running":
                if register_hostname:
                    self._register_miniapps_hostname(values)
                return self._started_operation("configure", {**values, "confirm": True})
            if service.get("state") == "starting":
                raise TunnelError("service_starting", "Aguarde a inicialização do serviço antes de salvar.")
            if register_hostname:
                self._register_miniapps_hostname(values)
            saved = self.configuration.configure(values)
            return {"settings": _public_settings(saved), "revision": _revision(saved)}

    def _register_miniapps_hostname(self, values: dict[str, Any]) -> None:
        catalog = CloudflareManagementCatalog(self.root)
        catalog.save("hostname", {"hostname": values["hostname"], "zone": values["catalog_zone_alias"],
                                  "revision": catalog.read()["revision"], "confirm": True})

    def _binary_operation(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        """Delega ao serviço ativo ou prepara o binário antes de haver um daemon."""
        try:
            self._service("cloudflare-tunnel", start=True)
        except TunnelError as error:
            if error.code != "daemon_unavailable" or not isinstance(error.__cause__, FileNotFoundError):
                raise
            installer = CloudflaredInstaller(self.configuration)
            with initial_installation_lock(self.root):
                if action == "use-cloudflared":
                    verification = {key: params[key] for key in ("expected_version", "expected_digest", "managed_directory") if key in params}
                    return installer.use_existing(True, params["executable"], **verification)
                if action == "rollback-cloudflared":
                    return installer.rollback(True)
                return installer.install(True, params["install_directory"], params.get("adopt", False),
                                         version=params.get("version"))
        return self._started_operation(action, params)

    def _uninstall_binary(self) -> dict[str, Any]:
        """Remove localmente com o serviço parado ou delega ao serviço ativo.

        executable_in_use indica uso por um conector do catálogo. Uma transição
        do serviço impede a remoção local até que seu estado seja estável.
        """
        installer = CloudflaredInstaller(self.configuration)
        with initial_installation_lock(self.root), managed_cloudflared_removal_lock(self.root):
            try:
                service = self._service("cloudflare-tunnel")
            except TunnelError as error:
                if error.code != "daemon_unavailable" or not isinstance(error.__cause__, FileNotFoundError):
                    raise
                return installer.uninstall(True)
            if service.get("state") in {"stopped", "failed"} and not service.get("pid"):
                if managed_cloudflared_connector_in_use(self.root, lambda: self._call("cloudflare-management.status")):
                    raise TunnelError("executable_in_use", "Pare os conectores que usam a instalação gerenciada antes de desinstalar.")
                return installer.uninstall(True)
            if service.get("state") != "running":
                raise TunnelError("executable_status_unavailable", "Aguarde o serviço Cloudflare estabilizar antes de desinstalar.")
        return self._started_operation("uninstall-cloudflared", {"confirm": True})

    def _update_service_status(self) -> dict[str, Any] | None:
        try:
            return self._service("cloudflare-tunnel")
        except TunnelError as error:
            if error.code != "daemon_unavailable" or not isinstance(error.__cause__, FileNotFoundError):
                raise
            return None

    def _require_stopped_active_binary(self, revision: str, service: dict[str, Any] | None) -> str:
        if service is not None and (service.get("state") not in {"stopped", "failed"} or service.get("pid")):
            raise TunnelError("executable_status_unavailable", "Aguarde o serviço Cloudflare estabilizar antes de atualizar.")
        settings = self.configuration.settings()
        if service is None:
            executable = _active_binary(settings, self.root)
        else:
            inventory = self._call("cloudflare-tunnel.executable-inventory")
            executable = inventory.get("resolved") if isinstance(inventory, dict) else None
            if not isinstance(executable, str) or (executable and not Path(executable).is_absolute()):
                raise TunnelError("executable_status_unavailable", "O Daemon não confirmou o executável ativo.")
            if executable:
                executable = str(ensure_cloudflared_outside_configs(self.root, executable))
        return require_active_binary_revision(settings, executable, revision)

    def _update_binary(self, revision: str) -> dict[str, Any]:
        """Atualiza apenas a seleção confirmada, sem iniciar serviços que estão parados."""
        with initial_installation_lock(self.root):
            service = self._update_service_status()
            if service is not None and service.get("state") == "running":
                return self._started_operation("update-active-cloudflared", {"confirm": True, "binary_revision": revision})

            executable = self._require_stopped_active_binary(revision, service)
            installer = CloudflaredInstaller(self.configuration)

            def release(payload: dict[str, Any]) -> Any:
                return self._call("cloudflare-management.release-executable", payload, timeout=45)

            if is_managed_cloudflared_path(self.root, executable):
                with managed_cloudflared_removal_lock(self.root):
                    service = self._update_service_status()
                    self._require_stopped_active_binary(revision, service)
                    result = installer.install(True, adopt=True)
                    if result.get("status") == "already_current" or Path(result["executable"]) == Path(executable):
                        return {**result, "status": "already_current"}
                    if service is not None:
                        try:
                            release_catalog_executable(executable, release)
                        except TunnelError as error:
                            raise TunnelError("connector_restart_failed", "O cloudflared foi atualizado, mas os conectores do catálogo não reiniciaram.") from error
                    return {**result, "status": "updated"}

            with ExitStack() as replacement:
                def before_replace() -> None:
                    replacement.enter_context(managed_cloudflared_removal_lock(self.root))
                    current_service = self._update_service_status()
                    self._require_stopped_active_binary(revision, current_service)
                    if current_service is not None:
                        release_catalog_executable(executable, release)

                return installer.update_external(True, executable, before_replace=before_replace)

    def _management_operation(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Preserva as falhas do serviço e reconhece respostas de Supervisores anteriores."""
        method, _ = MANAGEMENT_ACTIONS[action]
        params = {key: value for key, value in payload.items() if value != ""}
        if action == "update_tunnel" and "origin_windows_service" in payload:
            params["origin_windows_service"] = payload["origin_windows_service"]
        if action in REGISTERED_TUNNEL_ACTIONS:
            params["alias"] = alias(payload, "alias")
            if action != "test_registered_tunnel" or "revision" in payload:
                if type(revision := payload.get("revision")) is not int or revision < 0:
                    raise TunnelError("invalid_arguments", "Atualize a aba antes de executar esta ação sobre o túnel.")
            if action == "set_tunnel_active" and type(payload.get("active")) is not bool:
                raise TunnelError("invalid_arguments", "Informe se o túnel deve ficar ativo ou inativo.")
            if action == "repair_registered_tunnel":
                repair_id = payload.get("repair_id")
                if not isinstance(repair_id, str) or not ID.fullmatch(repair_id):
                    raise TunnelError("invalid_repair", "Faça um novo diagnóstico e selecione uma correção disponível.")
        if action in {"inspect_remote_tunnel", "prepare_remote_tunnel_delete", "cleanup_remote_tunnel_connections"}:
            params["account"] = alias(payload, "account")
            tunnel_id = field(payload, "tunnel_id", 36)
            if not TUNNEL_ID.fullmatch(tunnel_id):
                raise TunnelError("invalid_inventory_selection", "Consulte novamente os túneis da conta e selecione o túnel.")
            params["tunnel_id"] = tunnel_id
        try:
            if action != "management_operation_status":
                self._service("cloudflare-management", start=True)
            if action in {"start_connector", "restart_connector"} or (action == "set_tunnel_active" and params["active"]):
                self._call("enable", {"service": "cloudflare-management"})
            return self._call("cloudflare-management." + method, params)
        except RpcError as error:
            # Uma atualização no disco não altera o Supervisor já carregado na memória.
            if error.code == "service_not_registered" or (error.code is None and str(error) == "unknown registered service"):
                retry = "tente importar novamente" if action == "import_gateway" else "tente novamente"
                raise TunnelError("service_not_registered", "O Daemon em execução não tem o serviço de gestão Cloudflare (cloudflare-management) registrado. "
                                  f"Reinicie o serviço do Daemon para carregar a versão instalada e {retry}.") from error
            outdated_inventory = (action in {"inspect_remote_tunnel", "prepare_remote_tunnel_delete", "cleanup_remote_tunnel_connections"} and error.code == "invalid_arguments"
                                  and str(error) == "Ação ou parâmetros inválidos para a gestão Cloudflare.")
            if outdated_inventory:
                if action == "inspect_remote_tunnel":
                    raise TunnelError("rpc_method_not_found", "O daemon em execução ainda não reconhece a consulta de detalhes. "
                                      "Reinicie o daemon atualizado e clique novamente em Detalhes.") from error
                raise TunnelError("rpc_method_not_found", "O daemon em execução ainda não reconhece a verificação de exclusão. "
                                  "Reinicie o daemon atualizado e clique novamente na lixeira.") from error
            if error.code == "rpc_method_not_found" or (error.code is None and str(error) == "unknown method"):
                raise TunnelError("rpc_method_not_found", "O Daemon em execução não reconhece o comando de gestão Cloudflare. "
                                  "Reinicie o serviço do Daemon para carregar a versão instalada.") from error
            if error.code == "service_unavailable" or (error.code is None and str(error) == "cloudflare-management is not running"):
                raise TunnelError("service_unavailable", "O serviço de gestão Cloudflare parou antes de responder. "
                                  "Confira o estado do serviço no Daemon antes de repetir a ação.") from error
            raise

    def _save_catalog(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if type(revision := payload.get("revision")) is not int or revision < 0:
            raise TunnelError("invalid_arguments", "Atualize a aba antes de salvar a configuração.")
        if action == "save_account":
            if any(field_name in payload for field_name in ACCOUNT_CREDENTIAL_FIELDS):
                return self._save_new_account(payload, revision)
            key = CloudflareManagementCatalog(self.root).save_existing_account(payload, revision)
            return {"alias": key, "saved": True}
        if action == "save_zone" and {"credential_path_mode", "credential_source"}.intersection(payload):
            catalog = CloudflareManagementCatalog(self.root)
            state = self._catalog_state_at_revision(catalog, payload)
            zone = catalog.prepare_web_zone(state, self._zone_form_params(payload))
            payload = {**zone, "revision": revision, "confirm": True}
        try:
            service = self._service("cloudflare-management")
        except TunnelError as error:
            if error.code != "daemon_unavailable" or not isinstance(error.__cause__, FileNotFoundError):
                raise
            service = {}
        if service.get("state") == "running":
            return self._call("cloudflare-management." + action.replace("_", "-"), payload)
        if service.get("state") == "starting":
            raise TunnelError("service_starting", "Aguarde a inicialização do serviço antes de salvar.")
        return CloudflareManagementCatalog(self.root).save(action.removeprefix("save_"), payload)

    def _account_reference(self, payload: dict[str, Any], state: dict[str, Any]) -> dict[str, str]:
        key = CloudflareManagementCatalog.assert_new_account_alias(state, payload)
        return {"alias": key, **self._reference_for_entry_mode(payload, "Conta", key)}

    def _zone_form_params(self, payload: dict[str, Any]) -> dict[str, Any]:
        domain = dns_name(field(payload, "domain", 254))
        if "credential_path_mode" in payload and payload.get("credential_source") in (None, "zone"):
            payload = {**payload, **self._reference_for_entry_mode(payload, "Zona", domain, literal_custom_path=True)}
        return {**payload, "domain": domain}

    def _reference_for_entry_mode(self, payload: dict[str, Any], entry_kind: str, entry_alias: str, *,
                                  literal_custom_path: bool = False) -> dict[str, str]:
        path_mode = payload.get("credential_path_mode")
        if path_mode == "standard":
            path = self._keepass_entry_path(entry_kind, entry_alias)
        elif path_mode == "custom":
            path = _field(payload, "credential_entry_path", 512)
        else:
            raise TunnelError("invalid_credential_path", "Escolha a entrada padrão ou informe uma entrada personalizada do KeePass.")
        entry = path if path_mode == "custom" and literal_custom_path else path.replace("\\", "/").strip("/")
        relative = entry.removeprefix("/")
        if relative == "__DATABASE__" or any(part in {"", ".", ".."} or part.startswith("-") for part in relative.split("/")):
            raise TunnelError("invalid_credential_path", "Informe um caminho válido para uma entrada KeePass.")
        return CloudflareManagementCatalog.credential_reference({**payload, "credential_entry_path": entry})

    @staticmethod
    def _catalog_state_at_revision(catalog: CloudflareManagementCatalog, payload: dict[str, Any]) -> dict[str, Any]:
        state = catalog.read()
        if type(revision := payload.get("revision")) is not int or revision < 0:
            raise TunnelError("invalid_arguments", "Atualize a aba antes de consultar o catálogo.")
        if revision != state["revision"]:
            raise TunnelError("stale_config", "O catálogo Cloudflare mudou. Atualize a consulta e revise os dados.")
        return state

    @staticmethod
    def _keepass_entry_changed() -> TunnelError:
        return TunnelError("keepass_entry_changed", "A entrada KeePass mudou. Valide a entrada novamente antes de continuar.")

    @staticmethod
    def _account_vault_error(error: CredentialError) -> TunnelError:
        if error.code == "entry_changed":
            return CloudflareWebSetup._keepass_entry_changed()
        if error.code == "secret_already_exists":
            return TunnelError("credential_already_exists", "A entrada KeePass já contém um token diferente. Indique outra entrada.")
        if error.code == "username_conflict":
            return TunnelError("credential_username_conflict", "O usuário da entrada KeePass é diferente do Account ID informado. Use outra entrada.")
        if error.code == "entry_denied":
            return TunnelError("credential_entry_denied", "A entrada KeePass não está nas raízes autorizadas para este perfil.")
        messages = {
            "profile_not_found": "O perfil KeePass selecionado não existe na configuração da instância.",
            "vault_not_found": "O cofre associado ao perfil KeePass não foi encontrado.",
            "vault_unavailable": "Não foi possível acessar o arquivo do cofre KeePass.",
            "secret_not_found": "A entrada KeePass selecionada não contém um API Token no campo Senha.",
            "entry_not_unique": "Há mais de uma entrada KeePass com esse caminho ou título. Use um caminho de entrada único.",
            "auth_unavailable": "Não foi possível obter a senha mestra no provedor configurado para o KeePass.",
            "keepass_error": "O KeePassXC recusou o acesso ao cofre. Confira o perfil, o arquivo e a senha mestra configurados.",
            "cli_not_found": "O keepassxc-cli não foi encontrado. Confira a configuração do KeePass da instância.",
            "timeout": "O KeePass excedeu o tempo limite ao acessar o cofre.",
            "vault_busy": "Outra integração está atualizando o cofre KeePass. Tente novamente.",
            "vault_write_failed": "Não foi possível gravar a credencial no cofre KeePass.",
            "vault_permissions": "Não foi possível confirmar as permissões do KeePass após alterar o cofre.",
        }
        if error.code in messages:
            return TunnelError(error.code, messages[error.code])
        return TunnelError("credential_unavailable", "Não foi possível acessar a entrada KeePass. Confira o perfil e o caminho da credencial.")

    def _read_account_login(self, reference: dict[str, str]) -> KeePassLogin:
        try:
            return self.configuration.credentials.read_login(reference["credential_profile"], reference["credential_entry_path"])
        except CredentialError as error:
            raise self._account_vault_error(error) from None

    @staticmethod
    def _account_login_usable(login: KeePassLogin) -> bool:
        return bool(ID.fullmatch(login.username.strip().lower()) and CloudflareWebSetup._account_token_valid(login.password))

    @staticmethod
    def _account_token_valid(token: str) -> bool:
        return 0 < len(token) <= 512 and all(33 <= ord(char) < 127 for char in token)

    @staticmethod
    def _keepass_session_key(payload: dict[str, Any]) -> bytes:
        key = payload.get("confirmation_key", "")
        if key == "":
            raise TunnelError("keepass_validation_required", "Valide a entrada KeePass antes de continuar.")
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
            raise TunnelError("keepass_validation_invalid", "A validação perdeu a validade. Valide a entrada KeePass novamente.")
        return bytes.fromhex(key)

    @staticmethod
    def _keepass_fingerprint(key: bytes, login: KeePassLogin) -> str:
        context = ["onmyoji-cloudflare-keepass-login-v1", str(login.database), login.exists, login.username, login.password]
        message = json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hmac.digest(key, message, "sha256").hex()

    def _keepass_signature(self, key: bytes, payload: dict[str, Any], reference: dict[str, str], expires: int, fingerprint: str) -> str:
        context = ["onmyoji-cloudflare-keepass-validation-v1", str(self.root), payload["revision"], payload["credential_path_mode"],
                   reference, expires, fingerprint]
        message = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hmac.digest(key, message, "sha256").hex()

    def _validate_account_keepass(self, payload: dict[str, Any]) -> dict[str, Any]:
        state = self._catalog_state_at_revision(CloudflareManagementCatalog(self.root), payload)
        reference = self._account_reference(payload, state)
        key = self._keepass_session_key(payload)
        login = self._read_account_login(reference)
        expires = int(time.time()) + ACCOUNT_KEEPASS_TTL
        fingerprint = self._keepass_fingerprint(key, login)
        signature = self._keepass_signature(key, payload, reference, expires, fingerprint)
        return {"alias": reference["alias"], "credential_entry_path": reference["credential_entry_path"],
                "has_values": bool(login.username or login.password), "can_reuse": self._account_login_usable(login),
                "keepass_ticket": f"{expires}.{fingerprint}.{signature}"}

    def _confirmed_keepass_login(self, payload: dict[str, Any], reference: dict[str, str]) -> KeePassLogin:
        ticket = payload.get("keepass_ticket", "")
        if ticket == "":
            raise TunnelError("keepass_validation_required", "Valide a entrada KeePass antes de continuar.")
        key = self._keepass_session_key(payload)
        now = int(time.time())
        match = re.fullmatch(r"(\d{1,12})\.([a-f0-9]{64})\.([a-f0-9]{64})", ticket) if isinstance(ticket, str) else None
        if not match or not now <= (expires := int(match[1])) <= now + ACCOUNT_KEEPASS_TTL or not hmac.compare_digest(
                match[3], self._keepass_signature(key, payload, reference, expires, match[2])):
            raise TunnelError("keepass_validation_invalid", "A validação perdeu a validade ou os dados mudaram. Valide a entrada KeePass novamente.")
        login = self._read_account_login(reference)
        if not hmac.compare_digest(match[2], self._keepass_fingerprint(key, login)):
            raise self._keepass_entry_changed()
        return login

    def _account_request(self, payload: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, str], str, str, KeePassLogin]:
        reference = self._account_reference(payload, state)
        login = self._confirmed_keepass_login(payload, reference)
        mode = payload.get("credential_mode")
        account = _field(payload, "account_id", 32)
        token = _field(payload, "api_token", 512)
        if mode == "existing":
            if account or token:
                raise TunnelError("invalid_credential_mode", "Use os dados da entrada KeePass ou selecione a substituição.")
            if not self._account_login_usable(login):
                raise TunnelError("keepass_credentials_incomplete", "A entrada KeePass precisa de um Account ID e API Token válidos para reutilização.")
            account, token = login.username, login.password
        elif mode in ("provided", "replace"):
            occupied = bool(login.username or login.password)
            if occupied and mode == "provided":
                raise TunnelError("keepass_replacement_required", "Confirme se deseja substituir os valores da entrada KeePass.")
            if not occupied and mode == "replace":
                raise TunnelError("keepass_invalid_choice", "A entrada KeePass está vazia. Valide-a novamente para informar os dados.")
            if mode == "replace" and any(
                    item["credential_profile"] == reference["credential_profile"]
                    and item["credential_entry_path"].replace("\\", "/").strip("/") == reference["credential_entry_path"]
                    for item in state["accounts"].values()):
                raise TunnelError("keepass_entry_in_use", "Outra conta Cloudflare usa essa entrada KeePass. Escolha outra entrada para cadastrar a conta.")
        else:
            raise TunnelError("invalid_credential_mode", "Escolha usar as credenciais salvas ou informar novas credenciais.")
        values = {**reference, "account_id": account}
        if not self._account_token_valid(token):
            raise TunnelError("invalid_api_token", "Informe o API Token Cloudflare sem espaços.")
        if any(token in value for value in values.values()):
            raise TunnelError("invalid_credential_reference", "Use o API Token somente no campo da chave de autenticação.")
        return values, mode, token, login

    @staticmethod
    def _verify_account(entry: dict[str, str], token: str) -> str:
        try:
            client = ManagementCloudflareClient(token, timeout=8)
            return client.verify_account_access(entry["account_id"])
        except TunnelError as error:
            account_id = entry["account_id"]
            redacted = re.sub(re.escape(account_id), "[redigido]", str(error).replace(token, "[redigido]"), flags=re.IGNORECASE)
            message = _text(redacted, 620)
            code = error.code if isinstance(error.code, str) and token not in error.code and account_id not in error.code.lower() else "cloudflare_access_failed"
            error_type = AccountRemoteError if error.code in ACCOUNT_REMOTE_ERRORS else TunnelError
            raise error_type(code, message) from None
        except (OSError, RuntimeError, TypeError, ValueError):
            raise TunnelError("cloudflare_access_failed", "Não foi possível confirmar o acesso à conta Cloudflare.") from None

    def _account_confirmation(self, payload: dict[str, Any], entry: dict[str, str], mode: str, token: str, revision: int) -> tuple[bool, str]:
        key = _field(payload, "confirmation_key", 64)
        ticket = _field(payload, "confirmation_ticket", 80)
        if (key and not re.fullmatch(r"[a-f0-9]{64}", key)) or (ticket and not key):
            raise TunnelError("confirmation_invalid", "A confirmação perdeu a validade. Clique em Salvar para verificar a conta novamente.")
        if not key:
            return False, ""
        now = int(time.time())

        def sign(expires: int) -> str:
            context = ["onmyoji-cloudflare-account-v1", str(self.root.resolve()), revision, mode,
                       payload["credential_path_mode"], entry, token, expires]
            message = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            return f"{expires}.{hmac.digest(bytes.fromhex(key), message, 'sha256').hex()}"

        if ticket:
            match = re.fullmatch(r"(\d{1,12})\.[a-f0-9]{64}", ticket)
            expires = int(match[1]) if match else 0
            if not now <= expires <= now + ACCOUNT_CONFIRMATION_TTL or not hmac.compare_digest(ticket, sign(expires)):
                raise TunnelError("confirmation_invalid", "Os dados ou a validade da confirmação mudaram. Clique em Salvar para verificar a conta novamente.")
            return True, ""
        return False, sign(now + ACCOUNT_CONFIRMATION_TTL)

    def _test_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        catalog = CloudflareManagementCatalog(self.root)
        state = self._catalog_state_at_revision(catalog, payload)
        values, _, token, _ = self._account_request(payload, state)
        _key, entry = catalog.prepare_new_account(state, values)
        token_status = self._verify_account(entry, token)
        return {"alias": entry["alias"], "authenticated": True, "token_status": token_status}

    def _test_saved_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        catalog = CloudflareManagementCatalog(self.root)
        state = self._catalog_state_at_revision(catalog, payload)
        key = alias(payload, "alias")
        account = catalog.require(state, "accounts", key)
        reference = CloudflareManagementCatalog.credential_reference(
            payload if {"credential_profile", "credential_entry_path"}.intersection(payload) else account,
        )
        try:
            token = self.configuration.credentials.resolve(reference["credential_profile"], reference["credential_entry_path"], "password")
        except CredentialError as error:
            raise self._account_vault_error(error) from None
        if not self._account_token_valid(token):
            raise TunnelError("invalid_api_token", "A senha da entrada KeePass precisa conter um API Token Cloudflare válido.")
        status = self._verify_account(account, token)
        return {"alias": key, "authenticated": True, "token_status": status}

    def _test_zone_credentials(self, payload: dict[str, Any]) -> dict[str, Any]:
        catalog = CloudflareManagementCatalog(self.root)
        state = self._catalog_state_at_revision(catalog, payload)
        if payload.keys() <= {"alias", "revision"}:
            zone = catalog.require(state, "zones", alias(payload, "alias"))
        else:
            zone = catalog.zone_definition(state, self._zone_form_params({"credential_source": "zone", **payload}))
        account = catalog.require(state, "accounts", alias(zone, "account"))
        account_id = _field(account, "account_id", 32).lower()
        zone_id = _field(zone, "zone_id", 32).lower()
        if not ID.fullmatch(account_id) or not ID.fullmatch(zone_id):
            raise TunnelError("invalid_definition", "Confira o Account ID e o Zone ID cadastrados na Cloudflare.")
        domain = dns_name(field(zone, "domain", 254))
        token, source, fallback = zone_api_token(self.root, self.configuration.credentials, zone, account,
                                                 diagnose_missing_entry=True)
        if not self._account_token_valid(token):
            raise TunnelError("invalid_api_token", "A senha da entrada KeePass precisa conter um API Token Cloudflare válido.")
        try:
            client = ManagementCloudflareClient(token, timeout=8)
            client.check_zone({"zone_id": zone_id, "domain": domain}, account_id)
            client.check_zone_dns(zone_id)
        except TunnelError as error:
            redacted = re.sub(f"{account_id}|{zone_id}", "[redigido]", str(error).replace(token, "[redigido]"), flags=re.IGNORECASE)
            code = error.code
            if not isinstance(code, str) or token in code or account_id in code.lower() or zone_id in code.lower():
                code = "cloudflare_access_failed"
            if source == "account" and code in {"cloudflare_http_error", "cloudflare_rejected"}:
                redacted += " Confirme que o API Token da conta permite ler a zona e seus registros DNS."
            raise TunnelError(code, _text(redacted, 620)) from None
        return {"authenticated": True, "domain": domain, "dns_read": True, "credential_source": source,
                "credential_fallback": fallback}

    def _delete_zone(self, payload: dict[str, Any]) -> dict[str, Any]:
        if type(revision := payload.get("revision")) is not int or revision < 0:
            raise TunnelError("invalid_arguments", "Atualize a aba antes de excluir a zona.")
        key = alias(payload, "alias")
        CloudflareManagementCatalog(self.root).delete_zone(key, revision)
        return {"alias": key, "deleted": True}

    def _assert_account_entry_unused(self, catalog: CloudflareManagementCatalog, state: dict[str, Any], key: str, profile: str,
                                     removal: KeePassEntryRemoval) -> None:
        try:
            profiles = McpConfiguration(self.root).cloudflare().get("profiles", {})
            if not isinstance(profiles, dict) or any(not isinstance(item, dict) for item in profiles.values()):
                raise McpConfigurationError("Configure os perfis do MCP Cloudflare.")
        except McpConfigurationError:
            raise TunnelError("keepass_reference_unverified", "Não foi possível verificar as referências ao KeePass nos perfis do MCP Cloudflare.") from None
        references = [*catalog.other_credential_references(state, key),
                      *((item.get("credential_profile", ""), item.get("credential_entry_path", "")) for item in profiles.values())]
        selected = removal.entry_path.lstrip("/")
        title = selected.rpartition("/")[2]
        credentials = self.configuration.credentials
        for other_profile, entry in references:
            if not other_profile or not isinstance(entry, str):
                continue
            path = entry.strip()
            if path.removeprefix("/") != selected and ("/" in path or path != title):
                continue
            try:
                shares_database = other_profile == profile or credentials.database_path(other_profile) == removal.database
            except CredentialError:
                raise TunnelError("keepass_reference_unverified", "Não foi possível verificar se outro perfil usa a mesma entrada KeePass.") from None
            if shares_database:
                raise TunnelError("keepass_entry_in_use", "Outra conta, zona, publicação ou perfil MCP usa essa entrada KeePass. Desmarque a exclusão da entrada para remover apenas a conta.")

    def _delete_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        revision = payload.get("revision")
        delete_keepass = payload.get("delete_keepass", False)
        if type(revision) is not int or revision < 0 or type(delete_keepass) is not bool:
            raise TunnelError("invalid_arguments", "Confira a revisão e a opção de exclusão da conta.")
        catalog = CloudflareManagementCatalog(self.root)
        key = alias(payload, "alias")
        credentials = self.configuration.credentials
        removal = None
        result: dict[str, Any] = {"alias": key, "deleted": True, "keepass_deleted": False}

        def remove_keepass_entry() -> None:
            if removal is None or not removal.entry_path:
                return
            try:
                self._assert_account_entry_unused(catalog, state, key, profile, removal)
                result["keepass_deleted"] = credentials.remove_entry(profile, removal)
            except (CredentialError, TunnelError) as error:
                sanitized = self._account_vault_error(error) if isinstance(error, CredentialError) else error
                if isinstance(error, CredentialError) and error.code == "vault_permissions":
                    result["keepass_deleted"] = True
                result["keepass_error"] = {"code": sanitized.code, "message": str(sanitized)}

        with catalog.transaction(revision, after_commit=remove_keepass_entry if delete_keepass else None) as state:
            account = catalog.require_account_removable(state, key)
            if delete_keepass:
                profile, path = account["credential_profile"], account["credential_entry_path"]
                try:
                    removal = credentials.prepare_entry_removal(profile, path)
                except CredentialError as error:
                    raise self._account_vault_error(error) from None
                if removal.entry_path:
                    self._assert_account_entry_unused(catalog, state, key, profile, removal)
            del state["accounts"][key]
        return result

    def _save_new_account(self, payload: dict[str, Any], revision: int) -> dict[str, Any]:
        catalog = CloudflareManagementCatalog(self.root)
        credential_saved = False
        verified = True
        try:
            with catalog.transaction(revision) as state:
                values, mode, token, login = self._account_request(payload, state)
                key, entry = catalog.prepare_new_account(state, values)
                confirmed, ticket = self._account_confirmation(payload, entry, mode, token, revision)
                try:
                    self._verify_account(entry, token)
                except AccountRemoteError as error:
                    if not confirmed:
                        if ticket:
                            raise AccountConfirmationRequired(error, ticket) from None
                        raise
                    verified = False
                if mode == "existing":
                    if self._read_account_login(entry) != login:
                        raise self._keepass_entry_changed()
                else:
                    try:
                        self.configuration.credentials.save_password_with_username(
                            entry["credential_profile"], entry["credential_entry_path"], entry["account_id"], token,
                            expected=login, replace=mode == "replace",
                        )
                    except CredentialError as error:
                        raise self._account_vault_error(error) from None
                    credential_saved = True
                state["accounts"][key] = entry
        except TunnelError as error:
            if credential_saved and error.code == "catalog_write_failed":
                raise TunnelError("credential_saved_account_pending",
                                  "A credencial está salva no KeePass, mas a conta não pôde ser cadastrada. "
                                  "Valide novamente a mesma entrada e escolha usar os valores salvos.") from None
            raise
        return {"alias": key, "saved": True, "verified": verified}

    def _prepare_publication(self) -> dict[str, Any]:
        settings = self.configuration.settings()
        if not TunnelConfiguration.is_configured(settings):
            raise TunnelError("incomplete_config", "Configure a conta, a zona, o hostname e a referência KeePass primeiro.")
        if not _active_binary(settings, self.root):
            raise TunnelError("executable_missing", "Selecione ou instale cloudflared antes de preparar a publicação.")
        self._service("gateway", start=True)
        self._service("cloudflare-tunnel", start=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = self._call("cloudflare-tunnel.status")
            if isinstance(status, dict) and status.get("activated") is True and status.get("ca_file"):
                return status
            time.sleep(0.25)
        raise TunnelError("gateway_not_ready", "O Supervisor não confirmou a origem HTTPS do Gateway. Consulte o diagnóstico.")

    def perform(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) - set(ACTIONS[action]):
            raise TunnelError("invalid_arguments", "A solicitação contém campos não aceitos pela ação.")
        if action in CONFIRMED and payload.get("confirm") is not True:
            raise TunnelError("confirmation_required", "Confirme esta ação antes de enviá-la.")
        if action == "status":
            inspect_versions = payload.get("inspect_versions", False)
            if type(inspect_versions) is not bool:
                raise TunnelError("invalid_arguments", "inspect_versions deve ser um valor booleano.")
            return self.status(inspect_versions=inspect_versions)
        if action == "miniapps_status":
            return miniapps_status(self)
        if action == "miniapps_bind":
            return miniapps_bind(self, payload)
        if action == "validate_account_keepass":
            return self._validate_account_keepass(payload)
        if action == "test_account_credentials":
            return self._test_account(payload)
        if action == "test_zone_credentials":
            return self._test_zone_credentials(payload)
        if action == "test_saved_account":
            return self._test_saved_account(payload)
        if action == "delete_account":
            return self._delete_account(payload)
        if action == "delete_zone":
            return self._delete_zone(payload)
        if action == "register_tunnel":
            return CloudflareManagementCatalog(self.root).register_tunnel(payload)
        if action in CATALOG_FIELDS:
            return self._save_catalog(action, payload)
        if action in MANAGEMENT_ACTIONS:
            return self._management_operation(action, payload)
        if action == "configure":
            return self._configure(payload)
        if action == "inspect_binary":
            return self._inspect_binary(payload)
        if action == "diagnose_executable":
            return self._diagnose_executable()
        if action == "diagnose":
            return {"checks": [{key: _text(value) for key, value in check.items() if key in {"state", "label", "detail", "action"}}
                               for check in diagnose(self.root)]}
        if action == "operation_status":
            return _public_operation(self._operation(_id(payload, "operation_id")))
        if action == "use_binary":
            executable = _binary_path(_field(payload, "path", 4096), self.root)
            settings = self.configuration.settings()
            layout = _managed_layout(executable)
            managed = bool(layout and layout[0] == self._install_directory())
            arguments: dict[str, Any] = {"executable": str(executable), "confirm": True}
            try:
                identified = _known_binary(executable, settings, managed=managed)
            except TunnelError as error:
                if managed or error.code != "checksum_mismatch":
                    raise
                identified = None
            if identified is None:
                release = _official_release(_version(payload) or (layout[1] if managed else None))
                verified = _verified_binary(executable, release)
                arguments.update(expected_version=verified["version"], expected_digest=release[1])
            elif "digest" in identified:
                arguments.update(expected_version=identified["version"], expected_digest=identified["digest"])
            if managed and "expected_digest" in arguments:
                arguments["managed_directory"] = str(layout[0])
            return self._binary_operation("use-cloudflared", arguments)
        if action == "install_binary":
            directory = _local_path(self._install_directory(), allow_missing=True)
            path = _field(payload, "path")
            if path and _local_path(path, allow_missing=True) != directory:
                raise TunnelError("invalid_install_directory", "A instalação Web usa a pasta gerenciada da instância.")
            version = _version(payload)
            arguments: dict[str, Any] = {"install_directory": str(directory), "confirm": True}
            settings = self.configuration.settings()
            if settings.get("cloudflared_executable") not in {None, "", "cloudflared"} and not settings.get("managed_version"):
                arguments["adopt"] = True  # O instalador preserva o binário externo ao selecionar a nova versão.
            if version:
                arguments["version"] = version
            _local_path(directory / "versions", allow_missing=True)
            return self._binary_operation("install-cloudflared", arguments)
        if action == "uninstall_binary":
            return self._uninstall_binary()
        if action == "update_binary":
            revision = _field(payload, "binary_revision", 64)
            if not re.fullmatch(r"[a-f0-9]{64}", revision):
                raise TunnelError("invalid_arguments", "Informe a revisão da seleção do cloudflared.")
            return self._update_binary(revision)
        if action == "rollback_binary":
            previous = self.configuration.settings().get("previous_executable")
            if not isinstance(previous, str) or not previous:
                raise TunnelError("rollback_unavailable", "Não há executável anterior registrado.")
            if previous != "cloudflared":
                _binary_path(previous, self.root)
            return self._binary_operation("rollback-cloudflared", {"confirm": True})
        if action == "inspect_publication":
            self._prepare_publication()
            return self._started_operation("inspect-publication", {})
        identifier = _id(payload, "preview_id")
        if action == "provision":
            inspection = self._operation(identifier)
            preview = inspection.get("result") if isinstance(inspection, dict) else None
            settings = self.configuration.settings()
            if (not isinstance(preview, dict) or inspection.get("operation") != "inspect-publication" or inspection.get("state") != "succeeded"
                    or type(inspection.get("finished_at")) not in {float, int} or not 0 <= time.time() - inspection["finished_at"] <= 900
                    or preview.get("status") != "new" or preview.get("hostname") != settings.get("hostname")
                    or preview.get("new_origin") != settings.get("gateway_url") or settings.get("tunnel_id")):
                raise TunnelError("stale_preview", "Consulte novamente a publicação e confirme uma prévia de criação válida.")
            available = self._prepare_publication()
            current = self.configuration.settings()
            if (available.get("gateway_url") != preview["new_origin"] or _revision(current) != _revision(settings)
                    or current.get("tunnel_id")):
                raise TunnelError("stale_preview", "O Gateway ou a configuração local mudou após a prévia. Consulte novamente a publicação.")
            return self._started_operation("provision", {"confirm": True})
        if action == "adopt_publication":
            self._prepare_publication()
        else:
            self._service("cloudflare-tunnel", start=True)
        return self._started_operation(action.replace("_", "-"), {"preview_id": identifier, "confirm": True})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=ACTIONS)
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(16385) if args.action != "status" else b""
        if len(raw) > 16384:
            raise TunnelError("invalid_arguments", "A solicitação excede o tamanho aceito.")
        try:
            payload = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except (ValueError, RecursionError) as error:
            raise TunnelError("invalid_arguments", "A solicitação precisa ser JSON UTF-8 válido.") from error
        if not isinstance(payload, dict):
            raise TunnelError("invalid_arguments", "A solicitação deve ser um objeto JSON.")
        response = {"ok": True, "data": CloudflareWebSetup(args.home.resolve()).perform(args.action, payload)}
    except (TunnelError, RpcError, InitialSetupError) as error:
        code = error.code if isinstance(error.code, str) and re.fullmatch(r"[a-z0-9_-]{1,80}", error.code) else "operation_failed"
        message = str(error) if not isinstance(error, RpcError) or error.code else "O Daemon não pôde concluir a ação solicitada."
        response = {"ok": False, "error": {"code": code, "message": _text(message, 700)}}
        if isinstance(error, AccountConfirmationRequired):
            response["error"]["details"] = {"confirmation_ticket": error.ticket}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        response = {"ok": False, "error": {"code": "operation_failed", "message": "A solicitação Cloudflare não pôde ser concluída. Confira a configuração local e o diagnóstico."}}
    sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0 if response["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
