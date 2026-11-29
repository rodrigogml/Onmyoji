"""Sondagem HTTP limitada a endereços autorizados e sem seguir redirecionamentos."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import socket
import ssl
from typing import Any
from urllib.parse import urlsplit

from .catalog import origin_address_allowed


def check_http(url: str, label: str, *, public: bool = False) -> dict[str, Any]:
    target = urlsplit(url)
    host = target.hostname
    tls = target.scheme == "https"
    port = target.port or (443 if tls else 80)
    try:
        if not host:
            raise ValueError
        addresses = tuple(dict.fromkeys(ip_address(item[4][0]) for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
        if not addresses or any(not origin_address_allowed(address) or public and not address.is_global for address in addresses):
            return {"state": "error", "label": label, "detail": "O DNS do destino retornou um endereço fora do escopo da sondagem."}
        context = ssl.create_default_context() if tls else None
        for address in addresses[:3]:
            connection = HTTPConnection(host, port, timeout=3)
            try:
                sock = socket.create_connection((str(address), port), timeout=3)
                connection.sock = sock
                if context is not None:
                    connection.sock = context.wrap_socket(sock, server_hostname=host)
                connection.request("HEAD", "/")
                status = connection.getresponse().status
            except (OSError, HTTPException):
                continue
            finally:
                connection.close()
            return {"state": "ok" if status < 500 else "error", "label": label,
                    "detail": f"O destino respondeu HTTP {status}.", "http_status": status}
    except (OSError, ValueError):
        pass
    return {"state": "error", "label": label, "detail": "A sondagem HTTP(S) não confirmou conexão e resposta válidas."}
