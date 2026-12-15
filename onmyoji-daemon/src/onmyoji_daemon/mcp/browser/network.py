"""Proxy local autenticado que conecta apenas a destinos validados."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import ipaddress
import re
import secrets
import socket
from urllib.parse import urlsplit

from .configuration import BrowserError, origin


_PRIVATE = tuple(ipaddress.ip_network(item) for item in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def allowed_address(value: str, *, portal: bool) -> bool:
    """Permite endereços privados convencionais somente no contexto de portal."""
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (address.is_loopback or address.is_link_local or address.is_reserved or address.is_unspecified
            or address.is_multicast or getattr(address, "scope_id", None)):
        return False
    return address.is_global or (portal and any(address in network for network in _PRIVATE))


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await asyncio.wait_for(reader.read(64 * 1024), 120):
        writer.write(data)
        await writer.drain()
    # A outra direção pode ainda ter uma resposta pendente.
    if writer.can_write_eof():
        writer.write_eof()


class BrowserProxy:
    """Uma política por contexto Chrome, aplicada a cada conexão original."""

    def __init__(self, origins: list[str] | None):
        self.origins = frozenset(origins) if origins is not None else None
        self.password = secrets.token_urlsafe(24)
        self.authorization = b"Basic " + base64.b64encode(f"browser:{self.password}".encode("ascii"))
        self.server = None
        self.clients: set[asyncio.Task] = set()

    async def start(self) -> dict:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0, limit=48 * 1024)
        port = self.server.sockets[0].getsockname()[1]
        return {"server": f"http://127.0.0.1:{port}", "username": "browser", "password": self.password}

    async def close(self) -> None:
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        for task in self.clients.copy():
            task.cancel()
        await asyncio.gather(*self.clients, return_exceptions=True)

    async def _connect(self, target: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self.origins is not None and target not in self.origins:
            raise BrowserError("destination_denied")
        parsed = urlsplit(target)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        loop = asyncio.get_running_loop()
        addresses = await asyncio.wait_for(loop.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM), 5)
        if not addresses or any(not allowed_address(item[4][0], portal=self.origins is not None) for item in addresses):
            raise BrowserError("destination_denied")
        for family, kind, protocol, _, endpoint in addresses:
            connection = socket.socket(family, kind, protocol)
            connection.setblocking(False)
            try:
                await asyncio.wait_for(loop.sock_connect(connection, endpoint), 4)
                return await asyncio.open_connection(sock=connection)
            except OSError:
                connection.close()
            except BaseException:
                connection.close()
                raise
        raise BrowserError("destination_unavailable")

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self.clients.add(task)
        upstream = None
        responded = False
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            request, *headers = raw[:-4].split(b"\r\n")
            method, target, version = request.decode("ascii").split(" ")
            if version not in ("HTTP/1.0", "HTTP/1.1") or not re.fullmatch(r"[A-Z]{3,12}", method):
                raise ValueError
            values = {}
            for header in headers:
                key, value = header.split(b":", 1)
                normalized = key.lower()
                if not re.fullmatch(rb"[a-z0-9-]+", normalized) or any(byte < 32 and byte != 9 for byte in value):
                    raise ValueError
                if normalized in values and normalized in {b"proxy-authorization", b"content-length", b"host"}:
                    raise ValueError
                values.setdefault(normalized, []).append(value.strip())
            if not hmac.compare_digest(values.get(b"proxy-authorization", [b""])[0], self.authorization):
                writer.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="Onmyoji"\r\n'
                             b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                responded = True
                await writer.drain()
                return
            if method == "CONNECT":
                if not re.fullmatch(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\]):[0-9]{1,5}", target):
                    raise ValueError
                destination = origin(f"https://{target}")
            else:
                destination = origin(target)
                if not destination.startswith("http://") or values.keys() & {b"upgrade", b"transfer-encoding", b"expect"}:
                    raise ValueError
            remote, upstream = await self._connect(destination)
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                responded = True
                await writer.drain()
                forward = asyncio.create_task(_pipe(reader, upstream))
                reverse = asyncio.create_task(_pipe(remote, writer))
                try:
                    await asyncio.gather(forward, reverse)
                finally:
                    forward.cancel()
                    reverse.cancel()
                    await asyncio.gather(forward, reverse, return_exceptions=True)
                return

            parsed = urlsplit(target)
            path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
            drop = {b"host", b"proxy-authorization", b"proxy-connection", b"connection", b"keep-alive", b"te", b"trailer"}
            drop.update(name.strip().lower() for value in values.get(b"connection", []) for name in value.split(b","))
            length = values.get(b"content-length", [b"0"])[0]
            if not re.fullmatch(rb"[0-9]{1,8}", length) or int(length) > 8 * 1024 * 1024:
                raise ValueError
            upstream.write(f"{method} {path} HTTP/1.1\r\nHost: {urlsplit(destination).netloc}\r\n".encode("ascii"))
            for name, entries in values.items():
                if name not in drop or name == b"content-length":
                    for value in entries:
                        upstream.write(name + b": " + value + b"\r\n")
            upstream.write(b"Connection: close\r\n\r\n")
            remaining = int(length)
            while remaining:
                chunk = await asyncio.wait_for(reader.readexactly(min(remaining, 64 * 1024)), 15)
                upstream.write(chunk)
                await upstream.drain()
                remaining -= len(chunk)
            await upstream.drain()
            responded = True
            await _pipe(remote, writer)
        except (ValueError, BrowserError, OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            if not responded:
                with contextlib.suppress(OSError, RuntimeError):
                    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
        finally:
            if upstream is not None:
                upstream.close()
            writer.close()
            self.clients.discard(task)
