"""Registra a origem HTTPS do painel enquanto o seu lançador está em execução."""

from __future__ import annotations

from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import ssl
import time
from urllib.parse import urlsplit
from uuid import uuid4

from ...state_layout import state_path
from ..configuration import atomic_text, write_local_json
from ..exception import TunnelError
from .catalog import DNS_LABEL, CloudflareManagementCatalog


LEASE_SECONDS = 75
HEARTBEAT_SECONDS = 20
NETWORKS = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
PEM_CERTIFICATE = re.compile(rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----")


def _directory(root: Path) -> Path:
    directory = state_path(root, "web-ui", "panel-origins")
    if directory.resolve() != directory:
        raise OSError("Diretório da origem do painel inválido.")
    return directory


class PanelOriginRegistration:
    """Mantém a escuta HTTPS e a cadeia pública do processo disponíveis ao daemon."""

    def __init__(self, root: Path, host: str, port: int, certificate: Path, hostname: str | None):
        self.root = root.resolve()
        self.catalog = CloudflareManagementCatalog(self.root)
        directory = _directory(self.root)
        self.path = directory / f"{uuid4().hex}.json"
        with certificate.open("rb") as source:
            raw = source.read(2 * 1024 * 1024 + 1)
        chain = "\n".join(block.decode("ascii").replace("\r\n", "\n") for block in PEM_CERTIFICATE.findall(raw))
        if len(raw) > 2 * 1024 * 1024 or not chain:
            raise ValueError("Certificado público do painel indisponível.")
        ssl.create_default_context(cadata=chain)
        digest = sha256(chain.encode("ascii")).hexdigest()
        ca_path = directory / f"{digest}.pem"
        if ca_path.resolve() != ca_path:
            raise OSError("Cadeia pública do painel indisponível.")
        if not ca_path.is_file() or ca_path.read_text(encoding="ascii").rstrip("\n") != chain:
            atomic_text(self.root, ca_path, chain + "\n")
        self.values = {"schema_version": 1, "listen": host, "port": port, "server_name": hostname or host, "certificate": digest}
        self.next_heartbeat = 0.0
        self.refresh()

    def refresh(self) -> None:
        if time.monotonic() >= self.next_heartbeat:
            self.next_heartbeat = time.monotonic() + HEARTBEAT_SECONDS
            write_local_json(self.root, self.path, {**self.values, "observed_at": time.time()})

    def close(self) -> None:
        self.path.unlink(missing_ok=True)

    def allows_public_hostname(self, hostname: str) -> bool:
        """Aceita apenas o hostname público de uma publicação pronta deste painel."""
        return hostname in _published_hostnames(self.catalog)


def _published_hostnames(catalog: CloudflareManagementCatalog) -> set[str]:
    try:
        tunnels = catalog.read()["tunnels"].values()
    except TunnelError:
        return set()
    return {entry["hostname"] for entry in tunnels
            if entry.get("destination_type") == "instance" and entry.get("enabled") is True
            and entry.get("configuration_pending") is False and entry.get("tunnel_id") and entry.get("hostname")}


def _read_lease(directory: Path, lease: Path, now: float) -> dict[str, str] | None:
    if lease.is_symlink() or not re.fullmatch(r"[a-f0-9]{32}", lease.stem):
        return None
    try:
        with lease.open("rb") as source:
            value = json.loads(source.read(2049))
        observed = value["observed_at"]
        if value.get("schema_version") != 1 or not -5 <= now - observed <= LEASE_SECONDS:
            return None
        ip = ipaddress.ip_address(value["listen"])
        if not any(ip in network for network in NETWORKS):
            return None
        port = value["port"]
        server_name = value["server_name"]
        if (type(port) is not int or not 1 <= port <= 65535 or len(server_name) > 253
                or (server_name != str(ip) and not all(DNS_LABEL.fullmatch(part) for part in server_name.split(".")))):
            return None
        digest = value["certificate"]
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            return None
        certificate = directory / f"{digest}.pem"
        if certificate.resolve() != certificate or not certificate.is_file():
            return None
        authority = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
        return {"url": f"https://{authority}", "host_header": authority, "server_name": server_name, "ca_file": str(certificate)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def read_panel_origin(root: Path) -> dict[str, str]:
    """Retorna a origem de um painel ativo ou informa a causa da indisponibilidade."""
    try:
        directory = _directory(root)
        now = time.time()
        origins = [origin for lease in directory.glob("*.json") if (origin := _read_lease(directory, lease, now)) is not None]
    except OSError:
        origins = []
    if not origins:
        raise TunnelError("panel_origin_unavailable", "Inicie o painel web da instância com HTTPS para publicar sua interface.")
    if len(origins) > 1:
        raise TunnelError("panel_origin_ambiguous", "Há mais de um lançador HTTPS ativo para esta instância. Mantenha apenas o painel que deseja publicar.")
    return origins[0]


def read_panel_oauth_origin(root: Path) -> str | None:
    """Resolve o endereço canônico a partir do painel HTTPS e de seu túnel cadastrado.

    Com mais de um hostname público pronto, a origem fica indefinida.
    Sem hostname público, usa o nome e a porta HTTPS registrados na rede local.
    """
    try:
        panel = read_panel_origin(root)
    except TunnelError:
        return None
    public_hosts = _published_hostnames(CloudflareManagementCatalog(root))
    if len(public_hosts) == 1:
        return "https://" + next(iter(public_hosts))
    if public_hosts:
        return None
    server = panel["server_name"]
    port = urlsplit(panel["url"]).port
    authority = f"[{server}]" if ":" in server else server
    return "https://" + (authority if port == 443 else f"{authority}:{port}")
