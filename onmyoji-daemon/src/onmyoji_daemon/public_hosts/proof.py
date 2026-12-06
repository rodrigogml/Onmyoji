"""Desafios efêmeros para provar a chegada a um listener específico da instância."""
from __future__ import annotations

from contextlib import suppress
import json
from pathlib import Path
import re
import secrets
import time

from ..config_publication import write_instance_text
from .origin import https_origin


CHALLENGE_SECONDS = 120
NONCE = re.compile(r"[a-f0-9]{48}")
HEADER = "X-Onmyoji-Host-Proof"
PREFIXES = {
    "web-ui": "/.well-known/onmyoji-host-proof/",
    "mini-apps": "/a/.well-known/onmyoji-host-proof/",
    "callbacks": "/oauth/.well-known/onmyoji-host-proof/",
}
RESPONSE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<title>Rota confirmada</title><h1>Rota confirmada</h1>
<p>A chamada chegou à instância do Onmyōji. Volte a Hosts da aplicação para consultar o resultado.</p></html>""".encode("utf-8")
RESPONSE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
}


def is_proof_target(service: str, target: str) -> bool:
    prefix = PREFIXES[service]
    return target.startswith(prefix) and NONCE.fullmatch(target[len(prefix):]) is not None


def _directory(root: Path) -> Path:
    path = root.resolve() / "tmp" / "public-host-proofs"
    if path.resolve() != path:
        raise OSError("Diretório de provas inválido.")
    return path


def _read(directory: Path, nonce: str) -> dict | None:
    if not NONCE.fullmatch(nonce):
        return None
    try:
        path = directory / f"{nonce}.json"
        if path.resolve() != path or not path.is_file():
            return None
        with path.open("rb") as source:
            data = json.loads(source.read(4096))
        if (not isinstance(data, dict) or not isinstance(data.get("expires_at"), (int, float))
                or not 0 < data["expires_at"] - time.time() <= CHALLENGE_SECONDS
                or not NONCE.fullmatch(data.get("response", ""))):
            return None
        return data
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _prune(directory: Path) -> None:
    for path in directory.iterdir():
        if path.suffix in {".json", ".hit"} and NONCE.fullmatch(path.stem) and not path.is_symlink():
            with suppress(OSError):
                if time.time() - path.stat().st_mtime > CHALLENGE_SECONDS + 60:
                    path.unlink(missing_ok=True)


def create(root: Path, alias: str, service: str, origin: str, fingerprint: str, mode: str) -> tuple[str, dict]:
    """Registra uma prova de curta duração vinculada à autoridade e ao listener."""
    directory = _directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    _prune(directory)
    nonce = secrets.token_hex(24)
    challenge = {"alias": alias, "service": service, "origin": origin, "fingerprint": fingerprint,
                 "mode": mode, "response": secrets.token_hex(24), "expires_at": time.time() + CHALLENGE_SECONDS}
    write_instance_text(root, directory / f"{nonce}.json", json.dumps(challenge))
    return nonce, challenge


def check(root: Path, nonce: str) -> tuple[dict | None, float | None]:
    """Consulta a prova vigente e a chegada de um pedido compatível."""
    directory = _directory(root)
    data = _read(directory, nonce)
    if data is not None:
        receipt = directory / f"{nonce}.hit"
        with suppress(OSError):
            if receipt.resolve() == receipt and receipt.is_file():
                return data, receipt.stat().st_mtime
    return data, None


def receive(root: Path, service: str, request_target: str, method: str, authority: str) -> str | None:
    """Confirma um GET exato para o serviço e a autoridade vinculados."""
    prefix = PREFIXES[service]
    if method != "GET" or not request_target.startswith(prefix):
        return None
    nonce = request_target.removeprefix(prefix)
    try:
        directory = _directory(root)
        data = _read(directory, nonce)
        if data is None or data.get("service") != service or https_origin("https://" + authority) != data.get("origin"):
            return None
        with (directory / f"{nonce}.hit").open("x"):
            pass
        return data["response"]
    except (OSError, ValueError):
        return None
