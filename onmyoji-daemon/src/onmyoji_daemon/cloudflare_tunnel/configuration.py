"""Configuração local do Tunnel, contendo somente referências de credenciais."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import tomllib
from typing import Any
from urllib.parse import urlsplit

from ..config_publication import publish_instance_file
from ..mcp.credentials import CredentialError, KeePassCredentialResolver
from ..state_layout import cloudflare_tunnel_state_path, cloudflared_bin_path
from .exception import TunnelError
from .installation_paths import ensure_cloudflared_outside_configs, managed_cloudflared_directory, relocated_cloudflared_path


@dataclass(frozen=True)
class TunnelDefinition:
    account_id: str
    zone_id: str
    hostname: str
    tunnel_id: str = ""
    tunnel_name: str = "onmyoji-gateway"

    def validate(self) -> None:
        """Rejeita identificadores incompletos e hostnames que não sejam DNS exato."""
        for value in (self.account_id, self.zone_id):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                raise TunnelError("invalid_definition", "account_id e zone_id são obrigatórios e não podem conter separadores.")
        if not isinstance(self.tunnel_id, str) or (self.tunnel_id and not re.fullmatch(r"[A-Za-z0-9_-]+", self.tunnel_id)):
            raise TunnelError("invalid_definition", "Identificador de Tunnel inválido.")
        if not isinstance(self.hostname, str) or len(self.hostname) > 253 or "." not in self.hostname:
            raise TunnelError("invalid_hostname", "Hostname público inválido.")
        if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in self.hostname.split(".")):
            raise TunnelError("invalid_hostname", "Hostname público deve ser um nome DNS exato em minúsculas.")
        if not isinstance(self.tunnel_name, str) or not self.tunnel_name.strip() or len(self.tunnel_name) > 100:
            raise TunnelError("invalid_definition", "Nome do Tunnel inválido.")


def validate_origin(gateway_url: str, ca_file: str, require_ca: bool = True) -> None:
    """Aceita somente a origem HTTPS de loopback, com CA explícita quando ativa."""
    if not isinstance(gateway_url, str):
        raise TunnelError("invalid_origin", "A origem deve ser uma URL HTTPS de loopback com porta explícita.")
    try:
        value = urlsplit(gateway_url)
        valid = value.scheme == "https" and value.hostname in {"localhost", "127.0.0.1", "::1"} and value.port is not None and value.port > 0
    except (ValueError, TypeError):
        valid = False
        value = None
    if not valid or value.username is not None or value.password is not None or value.path not in {"", "/"} or value.query or value.fragment:
        raise TunnelError("invalid_origin", "A origem deve ser uma URL HTTPS de loopback com porta explícita.")
    if require_ca and (not isinstance(ca_file, str) or not ca_file or not Path(ca_file).is_absolute() or not Path(ca_file).is_file()):
        raise TunnelError("invalid_ca", "O arquivo absoluto da CA privada do Gateway é obrigatório.")


def write_local_json(root: Path, path: Path, value: Any) -> None:
    """Substitui um estado local atomicamente, usando staging exclusivamente em tmp/."""
    atomic_text(root, path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def atomic_text(root: Path, path: Path, content: str) -> None:
    temporary_root = root / "tmp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="cloudflare-tunnel-", dir=temporary_root)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        publish_instance_file(root, Path(temporary), path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class TunnelConfiguration:
    """Mescla alterações locais sem apagar IDs, referências ou versão instalada."""

    STRING_KEYS = ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name", "credential_profile", "credential_entry_path", "credential_field",
                   "dns_credential_profile", "dns_credential_entry_path", "catalog_zone_alias", "publication_scope", "cloudflared_executable", "gateway_url",
                   "ca_file", "provisioned_gateway_url", "provisioned_ca_file", "managed_version", "managed_digest", "install_directory", "previous_executable",
                   "previous_version", "previous_digest")
    EXECUTABLE_KEYS = frozenset(("cloudflared_executable", "managed_version", "managed_digest", "install_directory", "previous_executable", "previous_version", "previous_digest"))
    VERIFIED_EXTERNAL_KEYS = ("verified_external_executable", "verified_external_version", "verified_external_digest")
    DEFAULTS = {"schema_version": 1, "tunnel_id": "", "tunnel_name": "onmyoji-gateway", "credential_field": "password", "cloudflared_executable": "cloudflared", "gateway_url": "https://localhost:39390", "ca_file": "", "timeout_seconds": 30}

    def __init__(self, root: Path, data_dir: Path | None = None, credentials: KeePassCredentialResolver | None = None):
        self.root = root.resolve()
        self.path = (data_dir or self.root / "configs" / "daemon" / "services" / "cloudflare-tunnel") / "tunnel.toml"
        self.verified_external_path = cloudflare_tunnel_state_path(self.root) / "verified-external.json"
        self.credentials = credentials or KeePassCredentialResolver(self.root)
        self.lock = threading.RLock()

    def settings(self) -> dict[str, Any]:
        # A substituição atômica permite consultar status durante validação do cofre.
        try:
            values = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._verified_external_settings()
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise TunnelError("invalid_config", "Não foi possível ler a configuração do Tunnel.") from error
        if type(values.get("schema_version")) is not int or values["schema_version"] != 1:
            raise TunnelError("unsupported_config", "Versão de configuração do Tunnel não suportada.")
        for key in ("cloudflared_executable", "previous_executable", "install_directory"):
            if isinstance(values.get(key), str):
                values[key] = relocated_cloudflared_path(self.root, values[key])
        for key in self.VERIFIED_EXTERNAL_KEYS:
            values.pop(key, None)
        values.update(self._verified_external_settings())
        return values

    def _verified_external_settings(self) -> dict[str, str]:
        try:
            if not stat.S_ISREG(self.verified_external_path.lstat().st_mode):
                return {}
            with self.verified_external_path.open("rb") as stream:
                payload = stream.read(8193)
            if len(payload) > 8192:
                return {}
            record = json.loads(payload)
        except (OSError, ValueError, RecursionError):
            return {}
        if not isinstance(record, dict) or type(record.get("schema_version")) is not int or record["schema_version"] != 1:
            return {}
        values = {key: record.get(key) for key in self.VERIFIED_EXTERNAL_KEYS}
        if not all(isinstance(value, str) for value in values.values()):
            return {}
        executable, version, digest = values.values()
        path = Path(executable)
        if (not path.is_absolute() or ".." in path.parts or "\0" in executable
                or path.is_relative_to(self.root / "configs") or path.is_relative_to(cloudflared_bin_path(self.root))
                or not re.fullmatch(r"\d{4}\.\d+\.\d+", version) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            return {}
        return values

    def record_verified_external(self, executable: Path, version: str, digest: str) -> None:
        """Registra a versão externa cujo caminho e SHA-256 o instalador confirmou."""
        path = ensure_cloudflared_outside_configs(self.root, executable)
        version = version.removeprefix("v")
        if (path != executable or path.is_relative_to(cloudflared_bin_path(self.root))
                or not re.fullmatch(r"\d{4}\.\d+\.\d+", version) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            raise TunnelError("invalid_executable", "Dados inválidos para o registro da versão externa verificada.")
        values = dict(zip(self.VERIFIED_EXTERNAL_KEYS, (str(path), version, digest), strict=True))
        with self.lock:
            if self._verified_external_settings() != values:
                write_local_json(self.root, self.verified_external_path, {"schema_version": 1, **values})

    def _validate_executable_paths(self, supplied: dict[str, Any], settings: dict[str, Any]) -> None:
        for key in ("cloudflared_executable", "previous_executable"):
            if key in supplied and settings.get(key) and settings[key] != "cloudflared":
                ensure_cloudflared_outside_configs(self.root, settings[key])
        if "install_directory" in supplied and settings.get("install_directory"):
            managed_cloudflared_directory(self.root, settings["install_directory"])

    @classmethod
    def is_configured(cls, values: dict[str, Any]) -> bool:
        """Distingue um Tunnel definido de metadados locais apenas do instalador."""
        effective = {**cls.DEFAULTS, **values}
        if any(not isinstance(effective.get(key), str) or not effective[key].strip() for key in ("account_id", "zone_id", "hostname", "credential_profile", "credential_entry_path")):
            return False
        try:
            TunnelDefinition(*(effective[key] for key in ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name"))).validate()
        except TunnelError:
            return False
        dns = (effective.get("dns_credential_profile"), effective.get("dns_credential_entry_path"))
        return (effective.get("credential_field") == "password" and
                (not any(dns) or all(isinstance(value, str) and value.strip() for value in dns)) and
                effective.get("publication_scope", "gateway") in ("gateway", "mini-apps"))

    def _persist(self, values: dict[str, Any]) -> None:
        lines = ["schema_version = 1"]
        lines.extend(f"{key} = {json.dumps(values[key], ensure_ascii=False)}" for key in self.STRING_KEYS if key in values)
        lines.append(f"timeout_seconds = {values['timeout_seconds']}")
        atomic_text(self.root, self.path, "\n".join(lines) + "\n")

    def configure_executable(self, values: dict[str, Any]) -> dict[str, Any]:
        """Persiste somente a seleção do binário, sem exigir Tunnel, Gateway ou cofre.

        Campos de identidade, origem e credenciais continuam exclusivos de
        ``configure``. Isso permite instalar e reverter versões antes de iniciar
        a configuração de uma publicação externa.
        """
        if not isinstance(values, dict) or set(values) - self.EXECUTABLE_KEYS:
            raise TunnelError("invalid_config", "A instalação aceita somente metadados do executável cloudflared.")
        with self.lock:
            merged = {**self.DEFAULTS, **self.settings(), **values}
            for key in self.EXECUTABLE_KEYS:
                if key in merged:
                    if not isinstance(merged[key], str):
                        raise TunnelError("invalid_config", "Os metadados do executável devem ser strings.")
                    merged[key] = merged[key].strip()
            if not merged["cloudflared_executable"]:
                raise TunnelError("invalid_executable", "Executável cloudflared obrigatório.")
            self._validate_executable_paths(values, merged)
            for key in ("managed_version", "previous_version"):
                if merged.get(key) and not re.fullmatch(r"v?\d{4}\.\d+\.\d+", merged[key]):
                    raise TunnelError("invalid_release", "Identificador da versão oficial inválido.")
            for key in ("managed_digest", "previous_digest"):
                if merged.get(key) and not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", merged[key]):
                    raise TunnelError("invalid_digest", "SHA-256 registrado do executável inválido.")
            self._persist(merged)
            return merged

    def configure(self, values: dict[str, Any], validate_credentials: bool = True) -> dict[str, Any]:
        """Persiste a configuração mesclada; nunca aceita tokens ou campos desconhecidos."""
        if not isinstance(values, dict) or set(values) - {*self.STRING_KEYS, "schema_version", "timeout_seconds"}:
            raise TunnelError("invalid_config", "Configuração contém campos desconhecidos ou credenciais diretas.")
        if values.get("catalog_zone_alias"):
            from .management.catalog import CloudflareManagementCatalog
            catalog = CloudflareManagementCatalog(self.root)
            with catalog.transaction() as state:
                return self._configure(values, validate_credentials, state)
        return self._configure(values, validate_credentials)

    def _configure(self, values: dict[str, Any], validate_credentials: bool, catalog_state: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.lock:
            previous = self.settings()
            merged = {**self.DEFAULTS, **previous, **values}
            if type(merged.get("schema_version")) is not int or merged["schema_version"] != 1:
                raise TunnelError("unsupported_config", "Versão de configuração do Tunnel não suportada.")
            for key in self.STRING_KEYS:
                if key in merged:
                    if not isinstance(merged[key], str):
                        raise TunnelError("invalid_config", "Os campos textuais da configuração devem ser strings.")
                    merged[key] = merged[key].strip()
            for key in ("account_id", "zone_id", "hostname", "credential_profile", "credential_entry_path"):
                if not merged.get(key):
                    raise TunnelError("incomplete_config", "Configuração do Tunnel incompleta.")
            merged["hostname"] = merged["hostname"].lower()
            if previous.get("catalog_zone_alias") and catalog_state is None and any(
                key in values and previous.get(key) != merged.get(key) for key in (
                    "account_id", "zone_id", "hostname", "catalog_zone_alias", "publication_scope",
                    "credential_profile", "credential_entry_path", "dns_credential_profile", "dns_credential_entry_path",
                )
            ):
                raise TunnelError("publication_bind_required", "Use o vínculo das Mini Apps para alterar os dados do catálogo Cloudflare.")
            if previous.get("tunnel_id") and (previous.get("catalog_zone_alias") or merged.get("catalog_zone_alias")):
                fields = ("account_id", "zone_id", "hostname")
                if any(merged[key] != previous.get(key) for key in fields):
                    raise TunnelError("publication_migration_required", "A publicação está provisionada. Mantenha o hostname atual até migrar os links e callbacks.")
                if merged.get("publication_scope", "gateway") != previous.get("publication_scope", "gateway"):
                    raise TunnelError("publication_migration_required", "Mantenha o escopo da publicação existente durante o vínculo ao catálogo.")
            alias = merged.get("catalog_zone_alias", "")
            dns_profile, dns_entry = merged.get("dns_credential_profile", ""), merged.get("dns_credential_entry_path", "")
            if (alias and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", alias)) or bool(dns_profile) != bool(dns_entry) or (alias and not dns_profile):
                raise TunnelError("invalid_credential_reference", "O vínculo ao catálogo exige uma referência KeePass de DNS completa.")
            if merged.get("publication_scope", "gateway") not in {"gateway", "mini-apps"}:
                raise TunnelError("invalid_publication_scope", "Escopo de publicação do Gateway inválido.")
            bound = self._validate_catalog_binding(catalog_state, previous, merged) if catalog_state is not None else None
            if any(key in values and merged[key] != previous.get(key) for key in ("account_id", "zone_id", "hostname", "tunnel_id")):
                # Um ID preservado não comprova que a nova origem já foi aplicada.
                for key in ("provisioned_gateway_url", "provisioned_ca_file"):
                    if key not in values:
                        merged.pop(key, None)
            TunnelDefinition(*(merged[key] for key in ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name"))).validate()
            if merged["credential_field"] not in {"password"}:
                raise TunnelError("invalid_credential_field", "O token do Tunnel deve usar o campo password protegido do KeePass.")
            if type(merged["timeout_seconds"]) is not int or not 1 <= merged["timeout_seconds"] <= 120:
                raise TunnelError("invalid_timeout", "Timeout Cloudflare deve ficar entre 1 e 120 segundos.")
            if not merged["cloudflared_executable"]:
                raise TunnelError("invalid_executable", "Executável cloudflared obrigatório.")
            self._validate_executable_paths(values, merged)
            validate_origin(merged["gateway_url"], merged["ca_file"], require_ca=False)
            if validate_credentials:
                try:
                    references = [(merged["credential_profile"], merged["credential_entry_path"])]
                    # A entrada padrão legada pode exigir uma consulta de ausência no cofre.
                    from .management.catalog import legacy_zone_uses_standard_entry
                    legacy_dns = bool(bound and legacy_zone_uses_standard_entry(self.root, bound[0]))
                    if dns_profile and not legacy_dns:
                        references.append((dns_profile, dns_entry))
                    available = all(self.credentials.password_exists(profile, entry) for profile, entry in dict.fromkeys(references))
                    if available and legacy_dns and bound is not None:
                        from .management.remote import zone_api_token
                        zone_api_token(self.root, self.credentials, *bound)
                except CredentialError as error:
                    raise TunnelError("credential_unavailable", "Não foi possível validar a referência KeePass do Tunnel.") from error
                if not available:
                    raise TunnelError("credential_missing", "A entrada do cofre MCP não contém o token do Tunnel.")
            self._persist(merged)
            return merged

    @staticmethod
    def _validate_catalog_binding(state: dict[str, Any], previous: dict[str, Any], settings: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Confirma a associação do catálogo ao gravar sob o lock de escrita."""
        from .management.catalog import CloudflareManagementCatalog, zone_credential_reference

        zone_alias, hostname = settings["catalog_zone_alias"], settings["hostname"]
        zone, account = CloudflareManagementCatalog.bound_zone(state, settings)
        dns_reference = zone_credential_reference(zone, account)
        expected = {"credential_profile": account["credential_profile"], "credential_entry_path": account["credential_entry_path"],
                    "dns_credential_profile": dns_reference["credential_profile"], "dns_credential_entry_path": dns_reference["credential_entry_path"]}
        if any(settings[key] != value for key, value in expected.items()):
            raise TunnelError("stale_catalog", "A conta ou zona do catálogo mudou. Revise o vínculo antes de salvar.")
        definition = TunnelDefinition(*(settings[key] for key in ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name")))
        TunnelConfiguration._check_catalog_ownership(state, definition)
        registered = state["hostnames"].get(hostname)
        if (registered and registered["zone"] != zone_alias) or (not registered and previous.get("hostname") != hostname):
            raise TunnelError("hostname_not_registered", "Cadastre este hostname na zona selecionada antes de vinculá-lo.")
        return zone, account

    def check_catalog_ownership(self, definition: TunnelDefinition) -> None:
        """Valida a reserva do Gateway antes de acessar um túnel remoto."""
        from .management.catalog import CloudflareManagementCatalog

        self._check_catalog_ownership(CloudflareManagementCatalog(self.root).read(), definition)

    @staticmethod
    def _check_catalog_ownership(state: dict[str, Any], definition: TunnelDefinition) -> None:
        from .management.catalog import CloudflareManagementCatalog

        if definition.hostname in state["routes"]:
            raise TunnelError("hostname_in_use", "O hostname pertence a uma rota externa do catálogo.")
        CloudflareManagementCatalog.assert_tunnel_hostname_available(state, definition.hostname)
        for entry in state["tunnels"].values():
            account = state["accounts"].get(entry.get("account"), {})
            if account.get("account_id") != definition.account_id:
                continue
            if (definition.tunnel_id and definition.tunnel_id == entry.get("tunnel_id")
                    or definition.tunnel_name.casefold() == str(entry.get("name", "")).casefold()):
                raise TunnelError("external_tunnel_owned", "O túnel pertence à gestão de túneis externos da instância.")
