"""Endereços HTTPS configurados para a Web UI, independentemente do transporte."""
from __future__ import annotations

import json
from pathlib import Path

from .public_hosts.origin import DNS_LABEL as DNS_LABEL, https_origin as https_origin


def panel_hosts_path(root: Path) -> Path:
    return root.resolve() / "configs" / "web-ui" / "hosts.json"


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
