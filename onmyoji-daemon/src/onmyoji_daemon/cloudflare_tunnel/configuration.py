"""Identidade remota de um túnel e configuração local do executável cloudflared."""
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

from ..config_publication import publish_instance_file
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


class CloudflaredConfiguration:
    """Persiste a seleção do binário compartilhada pelos conectores do catálogo."""

    STRING_KEYS = ("cloudflared_executable", "managed_version", "managed_digest", "install_directory",
                   "previous_executable", "previous_version", "previous_digest")
    EXECUTABLE_KEYS = frozenset(STRING_KEYS)
    VERIFIED_EXTERNAL_KEYS = ("verified_external_executable", "verified_external_version", "verified_external_digest")
    DEFAULTS = {"schema_version": 1, "cloudflared_executable": "cloudflared"}

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / "configs" / "daemon" / "services" / "cloudflare-management" / "cloudflared.toml"
        self.verified_external_path = cloudflare_tunnel_state_path(self.root) / "verified-external.json"
        self.lock = threading.RLock()

    def settings(self) -> dict[str, Any]:
        try:
            path = self.path if self.path.is_file() else self.path.parent.parent / "cloudflare-tunnel" / "tunnel.toml"
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._verified_external_settings()
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise TunnelError("invalid_config", "Não foi possível ler a configuração do cloudflared.") from error
        if type(values.get("schema_version")) is not int or values["schema_version"] != 1:
            raise TunnelError("unsupported_config", "Versão de configuração do cloudflared não suportada.")
        settings = {key: values[key] for key in self.STRING_KEYS if key in values}
        for key in ("cloudflared_executable", "previous_executable", "install_directory"):
            if isinstance(settings.get(key), str):
                settings[key] = relocated_cloudflared_path(self.root, settings[key])
        return {**settings, **self._verified_external_settings()}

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

    def _persist(self, values: dict[str, Any]) -> None:
        lines = ["schema_version = 1"]
        lines.extend(f"{key} = {json.dumps(values[key], ensure_ascii=False)}" for key in self.STRING_KEYS if key in values)
        atomic_text(self.root, self.path, "\n".join(lines) + "\n")

    def configure_executable(self, values: dict[str, Any]) -> dict[str, Any]:
        """Valida e grava os metadados da seleção do executável."""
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
