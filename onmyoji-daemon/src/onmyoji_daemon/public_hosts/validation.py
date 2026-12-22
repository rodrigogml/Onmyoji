"""Prova HTTPS e observações de alcance para hosts cadastrados."""
from __future__ import annotations

from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import json
from queue import Empty, Queue
import secrets
import socket
import ssl
from threading import Thread
import time
from typing import Callable
from urllib.parse import urlsplit

from ..cloudflare_tunnel.management.catalog import BLOCKED_ORIGIN_PORTS, origin_address_allowed
from ..config_publication import write_instance_text
from ..state_layout import state_path
from . import proof
from .catalog import PublicHostCatalog
from .exception import PublicHostError


EVIDENCE_SECONDS = 24 * 60 * 60
TIMEOUT = 5
MESSAGES = {
    "dns_failed": "O nome não foi resolvido dentro do prazo.",
    "address_blocked": "O destino está fora do escopo permitido para o teste HTTPS.",
    "connection_failed": "A conexão com a porta HTTPS não foi confirmada.",
    "certificate_invalid": "O certificado não é confiável ou não cobre o hostname ou IP.",
    "tls_failed": "A negociação HTTPS não foi concluída.",
    "http_failed": "O servidor HTTPS não retornou uma resposta válida.",
    "redirected": "A rota da prova respondeu com um redirecionamento.",
    "route_unavailable": "A rota da prova está indisponível ou foi recusada pela borda.",
    "wrong_instance": "A resposta HTTPS não confirmou a identidade desta instância nessa rota.",
    "verified": "A chamada chegou ao listener esperado desta instância.",
}


def _addresses(host: str, port: int) -> tuple:
    try:
        return (ip_address(host),)
    except ValueError:
        pass
    result = Queue(maxsize=1)

    def resolve() -> None:
        try:
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            result.put(tuple(dict.fromkeys(ip_address(item[4][0]) for item in addresses)))
        except (OSError, ValueError):
            result.put(())

    Thread(target=resolve, daemon=True).start()
    try:
        return result.get(timeout=TIMEOUT)
    except Empty:
        return ()


def _probe(origin: str, path: str, expected: str) -> tuple[str, str, int | None]:
    """Sonda apenas a URL vinculada ao desafio, com TLS e sem seguir redirecionamentos."""
    url = urlsplit(origin)
    port, host = url.port or 443, url.hostname
    addresses = _addresses(host, port)
    if not addresses:
        return "dns_failed", "server", None
    if port in BLOCKED_ORIGIN_PORTS or any(not origin_address_allowed(address) for address in addresses):
        return "address_blocked", "server", None
    tls = ssl.create_default_context()
    deadline = time.monotonic() + TIMEOUT
    last_failure = ("connection_failed", "server", None)
    for address in addresses[:3]:
        if (remaining := deadline - time.monotonic()) <= 0:
            break
        scope = "server_public_address" if address.is_global else "server_local_address"
        connection = HTTPConnection(host, port, timeout=remaining)
        stage = "connection_failed"
        try:
            connection.sock = socket.create_connection((str(address), port), timeout=remaining)
            stage = "tls_failed"
            connection.sock.settimeout(max(0.1, deadline - time.monotonic()))
            connection.sock = tls.wrap_socket(connection.sock, server_hostname=host)
            stage = "http_failed"
            connection.sock.settimeout(max(0.1, deadline - time.monotonic()))
            connection.request("GET", path, headers={"Host": url.netloc, "Connection": "close"})
            response = connection.getresponse()
            status = response.status
            header = response.getheader(proof.HEADER) or ""
            if 300 <= status < 400:
                return "redirected", scope, status
            if status != 200:
                return "route_unavailable", scope, status
            if proof.NONCE.fullmatch(header) and secrets.compare_digest(header, expected):
                return "verified", scope, status
            return "wrong_instance", scope, status
        except ssl.SSLCertVerificationError:
            last_failure = ("certificate_invalid", scope, None)
        except (OSError, HTTPException):
            last_failure = (stage, scope, None)
        finally:
            connection.close()
    return last_failure


def _fingerprint(host: dict) -> str:
    definition = [host["alias"], host["origin"], host["access"], host.get("tunnel_revision"), host["state"]]
    return sha256(json.dumps(definition, sort_keys=True).encode("utf-8")).hexdigest()


class HostValidation:
    """Mantém evidências por host, rota e ponto de observação."""

    def __init__(self, catalog: PublicHostCatalog, *, inspect_host: Callable[[str], dict] | None = None):
        self.catalog = catalog
        self.root = catalog.root
        # Túneis da Web UI podem ser testados antes de persistir o vínculo no catálogo.
        self.inspect_host = inspect_host or catalog.inspect

    def _host(self, alias: str, service: str, revision: int) -> dict:
        if service not in proof.PREFIXES:
            raise PublicHostError("service_route_unavailable", "O serviço ainda não oferece uma rota de validação.")
        host = self.inspect_host(alias)
        if type(revision) is not int or revision != host["revision"]:
            raise PublicHostError("stale_revision", "O catálogo de hosts mudou. Consulte a revisão atual.")
        if host["state"] != "configured":
            raise PublicHostError(host["reason_code"], host["message"])
        return host

    def _path(self, alias: str, service: str, source: str):
        path = state_path(self.root, "public-hosts", alias, f"{service}-{source}.json")
        if path.resolve() != path:
            raise OSError("Diretório de evidências inválido.")
        return path

    def _record(self, host: dict, service: str, fingerprint: str, source: str, scope: str,
                code: str, status: int | None, observed_at: float) -> dict:
        current = self.inspect_host(host["alias"])
        if _fingerprint(current) != fingerprint:
            raise PublicHostError("stale_probe", "O host mudou durante o teste. Inicie outra validação.")
        result = {"service": service, "origin": host["origin"], "scope": scope, "code": code, "message": MESSAGES[code],
                  "http_status": status, "observed_at": observed_at, "expires_at": observed_at + EVIDENCE_SECONDS}
        write_instance_text(self.root, self._path(host["alias"], service, source),
                            json.dumps({**result, "fingerprint": fingerprint}, indent=2))
        return result

    def probe(self, alias: str, service: str, revision: int) -> dict:
        """Testa da rede do servidor e registra separadamente DNS, TLS e resultado da rota."""
        host = self._host(alias, service, revision)
        fingerprint = _fingerprint(host)
        nonce, attempt = proof.create(self.root, alias, service, host["origin"], fingerprint, "server")
        code, scope, status = _probe(host["origin"], proof.PREFIXES[service] + nonce, attempt["response"])
        return self._record(host, service, fingerprint, "server", scope, code, status, time.time())

    def start_external(self, alias: str, service: str, revision: int) -> dict:
        """Gera um link temporário para confirmação em um navegador fora da rede."""
        host = self._host(alias, service, revision)
        nonce, attempt = proof.create(self.root, alias, service, host["origin"], _fingerprint(host), "external")
        return {"nonce": nonce, "url": host["origin"] + proof.PREFIXES[service] + nonce,
                "expires_at": attempt["expires_at"], "alias": alias, "service": service}

    def confirm_external(self, alias: str, service: str, revision: int, nonce: str) -> dict:
        """Registra a confirmação declarada pelo operador após o recebimento do desafio."""
        host = self._host(alias, service, revision)
        attempt, observed_at = proof.check(self.root, nonce)
        if (attempt is None or attempt.get("mode") != "external" or attempt.get("alias") != alias
                or attempt.get("service") != service):
            raise PublicHostError("invalid_probe", "O link de validação foi encerrado ou expirou.")
        if observed_at is None:
            raise PublicHostError("probe_waiting", "A chamada do navegador ainda não chegou à rota.")
        return self._record(host, service, attempt["fingerprint"], "external", "external_browser",
                            "verified", 200, observed_at)

    def _current_evidence(self, host: dict):
        fingerprint = _fingerprint(host)
        for service in proof.PREFIXES:
            for source in ("server", "external"):
                try:
                    with self._path(host["alias"], service, source).open("rb") as file:
                        data = json.loads(file.read(4096))
                    if (data.get("fingerprint") == fingerprint and time.time() < data["expires_at"]
                            and data.get("code") in MESSAGES and data["service"] == service):
                        data.pop("fingerprint")
                        yield source, data
                except (OSError, ValueError, TypeError, AttributeError, KeyError):
                    continue

    def evidence(self, host: dict) -> list[dict]:
        """Retorna somente observações vigentes da definição consultada."""
        return [data for _, data in self._current_evidence(host)]

    def copy_evidence(self, host: dict, previous_alias: str) -> None:
        """Preserva observações concluídas para a mesma rota antes de publicar o novo alias."""
        fingerprint = _fingerprint(host)
        for source, data in self._current_evidence({**host, "alias": previous_alias}):
            write_instance_text(self.root, self._path(host["alias"], data["service"], source),
                                json.dumps({**data, "fingerprint": fingerprint}, indent=2))
