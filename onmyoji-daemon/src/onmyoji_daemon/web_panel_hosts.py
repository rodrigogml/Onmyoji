"""Endereços HTTPS configurados para a Web UI, independentemente do transporte."""
from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def panel_hosts_path(root: Path) -> Path:
    return root.resolve() / "configs" / "web-ui" / "hosts.json"


def https_origin(value: str) -> str:
    """Normaliza uma origem HTTPS exata, incluindo a porta quando for diferente de 443."""
    if (not isinstance(value, str) or not value.isascii() or "?" in value or "#" in value
            or any(c.isspace() or ord(c) < 32 for c in value)):
        raise ValueError("Informe uma origem HTTPS válida para a Web UI.")
    parsed = urlsplit(value)
    host = (parsed.hostname or "").rstrip(".")
    port = parsed.port
    if (parsed.scheme != "https" or not host or parsed.username is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or port == 0):
        raise ValueError("Informe uma origem HTTPS válida para a Web UI.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError("Informe um hostname HTTPS válido para a Web UI.") from None
    else:
        if getattr(ip, "scope_id", None) is not None:
            raise ValueError("Informe o endereço IPv6 sem sufixo de interface.")
        host = f"[{ip}]" if ip.version == 6 else str(ip)
    return "https://" + host + (f":{port}" if port not in {None, 443} else "")


def read_panel_hosts(root: Path) -> tuple[frozenset[str], str | None]:
    """Lê os hosts HTTPS aceitos e a origem canônica opcional de OAuth.

    Um arquivo ausente equivale a nenhuma origem configurada. Configuração
    ilegível ou inválida lança OSError ou ValueError.
    """
    try:
        with panel_hosts_path(root).open("rb") as source:
            raw = source.read(65537)
    except FileNotFoundError:
        return frozenset(), None
    if len(raw) > 65536:
        raise ValueError("Arquivo de hosts da Web UI muito grande.")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("origins"), list):
        raise ValueError("Informe a lista origins no arquivo de hosts da Web UI.")
    origins = frozenset(https_origin(origin) for origin in data["origins"])
    selected = data.get("oauth_origin")
    if selected is not None:
        selected = https_origin(selected)
        if selected not in origins:
            raise ValueError("oauth_origin precisa constar em origins.")
    return origins, selected
