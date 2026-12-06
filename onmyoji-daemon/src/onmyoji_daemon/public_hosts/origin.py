"""Normalização de autoridades HTTPS compartilhada pelas publicações locais."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit


DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def https_origin(value: str) -> str:
    """Normaliza uma origem HTTPS. Lança ValueError para uma autoridade inválida."""
    if (not isinstance(value, str) or not value.isascii() or "?" in value or "#" in value
            or any(char.isspace() or ord(char) < 32 for char in value)):
        raise ValueError("Informe uma origem HTTPS válida.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ValueError("Informe uma origem HTTPS válida.") from error
    host = (parsed.hostname or "").rstrip(".")
    if (parsed.scheme != "https" or not host or parsed.username is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or port == 0):
        raise ValueError("Informe uma origem HTTPS válida.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError("Informe um hostname HTTPS válido.") from None
    else:
        if getattr(ip, "scope_id", None) is not None:
            raise ValueError("Informe o endereço IPv6 sem sufixo de interface.")
        host = f"[{ip}]" if ip.version == 6 else str(ip)
    return "https://" + host + (f":{port}" if port not in {None, 443} else "")
