"""Registra a origem HTTPS do painel enquanto o seu lançador está em execução."""

from __future__ import annotations

from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import ssl
import time
from uuid import uuid4

from .config_publication import write_instance_text
from .state_layout import state_path
from .web_panel_hosts import DNS_LABEL, read_panel_hosts


LEASE_SECONDS = 75
HEARTBEAT_SECONDS = 20
LOOPBACK = frozenset(("127.0.0.1", "::1"))
MANAGED_LEASE = "managed.json"
NETWORKS = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
PEM_CERTIFICATE = re.compile(rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----")


class PanelOriginError(RuntimeError):
    """Identifica uma origem local indisponível ou ambígua."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _directory(root: Path) -> Path:
    directory = state_path(root, "web-ui", "panel-origins")
    if directory.resolve() != directory:
        raise OSError("Diretório da origem do painel inválido.")
    return directory


class PanelOriginRegistration:
    """Mantém a escuta HTTPS e a cadeia pública do processo disponíveis ao daemon."""

    def __init__(self, root: Path, host: str, port: int, certificate: Path, hostname: str | None,
                 loopback: str | None, *, managed: bool = False):
        self.root = root.resolve()
        directory = _directory(self.root)
        # A supervisão garante uma única geração. Substituir seu registro
        # evita que uma queda abrupta deixe duas origens válidas até expirar.
        self.path = directory / (MANAGED_LEASE if managed else f"{uuid4().hex}.json")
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
            write_instance_text(self.root, ca_path, chain + "\n")
        self.values = {"schema_version": 1, "listen": host, "loopback": loopback, "port": port,
                       "server_name": hostname or host, "certificate": digest}
        self.next_heartbeat = 0.0
        self.refresh()

    def refresh(self) -> None:
        if time.monotonic() >= self.next_heartbeat:
            self.next_heartbeat = time.monotonic() + HEARTBEAT_SECONDS
            write_instance_text(self.root, self.path, json.dumps({**self.values, "observed_at": time.time()}) + "\n")

    def close(self) -> None:
        self.path.unlink(missing_ok=True)


def _read_lease(directory: Path, lease: Path, now: float) -> dict[str, str | int | None] | None:
    if lease.is_symlink() or (lease.name != MANAGED_LEASE and not re.fullmatch(r"[a-f0-9]{32}", lease.stem)):
        return None
    try:
        with lease.open("rb") as source:
            value = json.loads(source.read(2049))
        observed = value["observed_at"]
        if value.get("schema_version") != 1 or not -5 <= now - observed <= LEASE_SECONDS:
            return None
        ip = ipaddress.ip_address(value["listen"])
        if str(ip) not in LOOPBACK and not any(ip in network for network in NETWORKS):
            return None
        loopback = value.get("loopback")
        if loopback is not None and loopback not in LOOPBACK:
            return None
        # Lançadores ainda em execução mantêm a origem anterior até reiniciarem.
        origin_host = loopback if "loopback" in value else str(ip)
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
        return {"origin_host": origin_host, "port": port, "server_name": server_name, "ca_file": str(certificate)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _active_panel(root: Path) -> dict[str, str | int | None]:
    try:
        directory = _directory(root)
        now = time.time()
        origins = [origin for lease in directory.glob("*.json") if (origin := _read_lease(directory, lease, now)) is not None]
    except OSError:
        origins = []
    if not origins:
        raise PanelOriginError("panel_origin_unavailable", "Inicie o painel web da instância com HTTPS para publicar sua interface.")
    if len(origins) > 1:
        raise PanelOriginError("panel_origin_ambiguous", "Há mais de um lançador HTTPS ativo para esta instância. Mantenha apenas o painel que deseja publicar.")
    return origins[0]


def _origin_certificate_name(certificate: Path, preferred: str, host: str) -> str:
    try:
        from cryptography import x509

        leaf = x509.load_pem_x509_certificate(certificate.read_bytes())
        try:
            alternatives = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            names = {name.lower() for name in alternatives.get_values_for_type(x509.DNSName)}
            addresses = set(alternatives.get_values_for_type(x509.IPAddress))
        except x509.ExtensionNotFound:
            names = {item.value.lower() for item in leaf.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)}
            addresses = set()
    except (ImportError, OSError, ValueError) as error:
        raise PanelOriginError("panel_origin_certificate", "O certificado da origem HTTPS está indisponível.") from error
    candidates = (preferred, "localhost", host) if host in LOOPBACK else (preferred, host)
    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            name = candidate.lower()
            if name in names or ("." in name and "*." + name.split(".", 1)[1] in names):
                return candidate
        else:
            if address in addresses:
                return candidate
    raise PanelOriginError("panel_origin_certificate", "O certificado da origem HTTPS não cobre o endereço de origem ou o nome do painel.")


def read_panel_origin(root: Path, *, verify_identity: bool = False) -> dict[str, str]:
    """Retorna a escuta HTTPS do painel e, quando solicitado, o nome TLS do certificado."""
    panel = _active_panel(root)
    host = panel["origin_host"]
    if host is None:
        raise PanelOriginError("panel_origin_unavailable", "A escuta HTTPS de loopback da Web UI está indisponível.")
    authority = f"[{host}]:{panel['port']}" if ":" in str(host) else f"{host}:{panel['port']}"
    server_name, ca_file = str(panel["server_name"]), str(panel["ca_file"])
    if verify_identity:
        server_name = _origin_certificate_name(Path(ca_file), server_name, str(host))
    return {"url": "https://" + authority, "host_header": authority,
            "server_name": server_name, "ca_file": ca_file}


def read_panel_oauth_origin(root: Path) -> str | None:
    """Resolve a origem HTTPS para Callbacks a partir da configuração da Web UI."""
    try:
        panel = _active_panel(root)
        origins, selected = read_panel_hosts(root)
    except (PanelOriginError, OSError, ValueError):
        return None
    if selected:
        return selected
    if len(origins) == 1:
        return next(iter(origins))
    if origins:
        return None
    server = str(panel["server_name"])
    port = panel["port"]
    authority = f"[{server}]" if ":" in server else server
    return "https://" + (authority if port == 443 else f"{authority}:{port}")
