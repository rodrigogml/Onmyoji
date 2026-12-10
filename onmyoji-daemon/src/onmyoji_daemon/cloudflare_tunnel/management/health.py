"""Sondagem HTTP limitada a endereços autorizados e sem seguir redirecionamentos."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import socket
import ssl
from typing import Any
from urllib.parse import urlsplit

from ..exception import TunnelError
from .catalog import origin_address_allowed


def _addresses(host: str, port: int, *, public: bool = False):
    addresses = tuple(dict.fromkeys(ip_address(item[4][0]) for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if not addresses or any(not origin_address_allowed(address) or public and not address.is_global for address in addresses):
        raise TunnelError("invalid_origin", "O DNS do destino retornou um endereço fora do escopo da sondagem.")
    return addresses


def validate_origin_address(url: str) -> None:
    """Verifica os endereços antes de entregar uma origem externa ao cloudflared."""
    target = urlsplit(url)
    try:
        _addresses(target.hostname or "", target.port or (443 if target.scheme == "https" else 80))
    except OSError as error:
        raise TunnelError("origin_dns_unavailable", "O endereço da origem não pôde ser resolvido neste host.") from error


def check_http(url: str, label: str, *, public: bool = False, ca_file: str = "", host_header: str = "",
               server_name: str = "", timeout: float = 3, max_addresses: int = 3, path: str = "/",
               expected_status: int | None = None) -> dict[str, Any]:
    try:
        target = urlsplit(url)
        host = target.hostname
        tls = target.scheme == "https"
        port = target.port or (443 if tls else 80)
        if not host:
            raise ValueError
        try:
            addresses = _addresses(host, port, public=public)
        except socket.gaierror as error:
            missing = error.errno in {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)}
            return {"state": "error", "label": label,
                    "error_code": "dns_name_missing" if missing else "dns_lookup_failed",
                    "detail": "O endereço ainda não resolve neste host." if missing else "A consulta ao DNS falhou neste host."}
        context = ssl.create_default_context(cafile=ca_file or None) if tls else None
        if context is not None and ca_file:
            context.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
        candidates = addresses[:max_addresses]
        refused = 0
        tls_failure = None
        for address in candidates:
            connection = HTTPConnection(host, port, timeout=timeout)
            try:
                try:
                    sock = socket.create_connection((str(address), port), timeout=timeout)
                except ConnectionRefusedError:
                    refused += 1
                    continue
                connection.sock = sock
                if context is not None:
                    connection.sock = context.wrap_socket(sock, server_hostname=server_name or host)
                connection.request("HEAD", path, headers={"Host": host_header} if host_header else {})
                status = connection.getresponse().status
            except ssl.SSLError as error:
                tls_failure = error
                continue
            except (OSError, HTTPException):
                continue
            finally:
                connection.close()
            success = status == expected_status if expected_status is not None else status < 500
            return {"state": "ok" if success else "error", "label": label,
                    "detail": f"O destino respondeu HTTP {status}.", "http_status": status}
        if refused == len(candidates) == len(addresses) and refused:
            return {"state": "error", "label": label, "detail": "O destino recusou a conexão TCP.",
                    "error_code": "tcp_connection_refused"}
        if isinstance(tls_failure, ssl.SSLCertVerificationError):
            identity = server_name or host
            if tls_failure.verify_code in {62, 64}:  # OpenSSL: nome DNS ou IP incompatível.
                return {"state": "error", "label": label, "error_code": "tls_name_mismatch",
                        "detail": f"O certificado apresentado pela origem não cobre o nome TLS {identity}."}
            return {"state": "error", "label": label, "error_code": "tls_certificate_invalid",
                    "detail": f"O certificado HTTPS da origem não pôde ser validado para {identity}."}
        if tls_failure is not None:
            return {"state": "error", "label": label, "error_code": "tls_handshake_failed",
                    "detail": "A conexão TCP foi aberta, mas a negociação TLS com a origem falhou."}
    except TunnelError as error:
        return {"state": "error", "label": label, "detail": str(error)}
    except (OSError, ValueError):
        pass
    return {"state": "error", "label": label, "detail": "A sondagem HTTP(S) não confirmou conexão e resposta válidas."}
