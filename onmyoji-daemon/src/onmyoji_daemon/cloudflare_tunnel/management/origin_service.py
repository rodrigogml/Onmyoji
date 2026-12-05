"""Partida de uma origem local explicitamente vinculada a um serviço Windows."""
from __future__ import annotations

from contextlib import closing
from ipaddress import ip_address
import re
from urllib.parse import urlsplit

from ..exception import TunnelError


def validate_service_binding(url: str, name: str) -> None:
    """Limita a associação a um nome de SCM e a um endereço loopback literal."""
    try:
        host = ip_address(urlsplit(url).hostname or "")
        valid = host.is_loopback and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,127}", name)
    except ValueError:
        valid = False
    if not valid:
        raise TunnelError("invalid_origin_service", "Informe o nome do serviço Windows e um IP de loopback literal no destino.")


def start_stopped_service(name: str) -> str:
    """Inicia somente um serviço parado, usando as permissões atuais do daemon."""
    try:
        import win32service
    except ImportError:
        return "unsupported"
    try:
        with closing(win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)) as manager:
            with closing(win32service.OpenService(manager, name, win32service.SERVICE_QUERY_STATUS)) as service:
                state = win32service.QueryServiceStatus(service)[1]
            if state != win32service.SERVICE_STOPPED:
                return "running" if state == win32service.SERVICE_RUNNING else "pending"
            with closing(win32service.OpenService(manager, name, win32service.SERVICE_QUERY_STATUS | win32service.SERVICE_START)) as service:
                if win32service.QueryServiceStatus(service)[1] != win32service.SERVICE_STOPPED:
                    return "pending"
                win32service.StartService(service, None)
                return "start_requested"
    except (OSError, win32service.error) as error:
        code = getattr(error, "winerror", None)
        return {5: "access_denied", 1056: "pending", 1058: "disabled", 1060: "missing"}.get(code, "failed")
