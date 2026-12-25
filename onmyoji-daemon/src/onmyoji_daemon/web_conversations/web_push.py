"""Transporte Web Push do portal. Nunca registrar a inscrição nem o corpo da resposta."""
from __future__ import annotations

import asyncio
import base64
from datetime import timezone
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
import json
from pathlib import Path
import re
import socket
import threading
import time
from urllib.parse import urlsplit

import aiohttp
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from yarl import URL

from ..config_publication import write_instance_bytes
from ..state_layout import web_push_key_path


# O endpoint é um dado do navegador. Ele nunca pode virar um proxy HTTP arbitrário.
_PROVIDERS = re.compile(
    r"(?:fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com"
    r"|(?:[a-z0-9-]+\.)*push\.apple\.com|(?:[a-z0-9-]+\.)+notify\.windows\.com)"
)
_KEY_LOCK = threading.Lock()


def _base64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _key(value, length: int) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise ValueError
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(decoded) != length or _base64(decoded) != value:
        raise ValueError
    return decoded


def validate_subscription(subscription: dict) -> str:
    """Valida a forma canônica enviada por PushSubscription e devolve a audiência."""
    if not isinstance(subscription, dict) or subscription.keys() != {"endpoint", "keys"}:
        raise ValueError
    endpoint, keys = subscription["endpoint"], subscription["keys"]
    if (not isinstance(endpoint, str) or not re.fullmatch(r"https://[a-z0-9.-]+/[!-~]{1,3072}", endpoint)
            or "#" in endpoint or "\\" in endpoint):
        raise ValueError
    target = urlsplit(endpoint)
    if not _PROVIDERS.fullmatch(target.netloc) or target.path in {"", "/"}:
        raise ValueError
    if not isinstance(keys, dict) or keys.keys() != {"p256dh", "auth"}:
        raise ValueError
    _key(keys["auth"], 16)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _key(keys["p256dh"], 65))
    return "https://" + target.netloc


def contact(host: str) -> str:
    """O contato VAPID usa apenas o host do portal, sem usuário, porta ou caminho."""
    if host in ("[::1]", "::1"):
        host = "localhost"
    if not isinstance(host, str) or len(host) > 253 or not re.fullmatch(
            r"localhost|[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", host):
        raise ValueError
    return "https://" + host.lower()


class _PublicResolver(aiohttp.ThreadedResolver):
    """Confere os próprios endereços usados pelo conector, sem segunda resolução DNS."""

    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        addresses = await super().resolve(host, port, family=family)
        for record in addresses:
            address = ip_address(record["host"])
            if not address.is_global or address.is_multicast:
                raise OSError("Destino Web Push indisponível.")
        return addresses


def _retry_after(value: str | None) -> int:
    if not value:
        return 0
    if re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0, int(when.timestamp() - time.time()) + 1)
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


async def _post(endpoint: str, body: bytes, headers: dict[str, str]) -> tuple[int, int]:
    connector = aiohttp.TCPConnector(resolver=_PublicResolver(), use_dns_cache=False)
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=10),
                                     trust_env=False, auto_decompress=False) as session:
        async with session.post(URL(endpoint, encoded=True), data=body, headers=headers,
                                allow_redirects=False) as response:
            return response.status, _retry_after(response.headers.get("Retry-After"))


class WebPush:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self._key = None
        self._tokens = {}

    def _identity(self, create=False):
        from py_vapid import Vapid02

        with _KEY_LOCK:
            if self._key is None:
                path = web_push_key_path(self.root)
                if path.resolve() != path or path.is_symlink():
                    raise ValueError
                if create and not path.exists():
                    key = Vapid02()
                    key.generate_keys()
                    write_instance_bytes(self.root, path, key.private_pem())
                self._key = Vapid02.from_pem(path.read_bytes())
            return self._key

    def public_key(self, *, create=False) -> str:
        from pywebpush import WebPusher  # noqa: F401 - verificar o transporte antes do cadastro.

        key = self._identity(create)
        return _base64(key.public_key.public_bytes(serialization.Encoding.X962,
                                                   serialization.PublicFormat.UncompressedPoint))

    def _headers(self, audience: str, subject: str) -> dict[str, str]:
        # APNs limita a frequência de renovação. O cache pertence ao único entregador.
        now = int(time.time())
        cache_key = (audience, subject)
        if self._tokens.get(cache_key, (0,))[0] <= now:
            headers = self._identity().sign({"aud": audience, "sub": subject, "exp": now + 12 * 3600})
            self._tokens[cache_key] = (now + 11 * 3600, headers)
        return self._tokens[cache_key][1].copy()

    def send(self, subscription: dict, subject: str, payload: dict, ttl: int) -> tuple[int, int]:
        from pywebpush import WebPusher

        audience = validate_subscription(subscription)
        headers = self._headers(audience, subject)
        headers.update({"Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm",
                        "TTL": str(ttl), "Topic": payload["id"]})
        encoded = WebPusher(subscription).encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return asyncio.run(_post(subscription["endpoint"], encoded["body"], headers))
