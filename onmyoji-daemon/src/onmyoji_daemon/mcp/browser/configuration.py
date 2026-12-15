"""Valida o catálogo administrativo e publica revisões completas do navegador."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import UUID

from ...config_publication import write_instance_text


PORTAL_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
PROFILE = re.compile(r"[A-Za-z0-9_-]{1,1024}")
EMPTY = {"revision": 0, "enabled": False, "projects": {}, "portals": {}}


class BrowserError(RuntimeError):
    """Erro estável para a WebUI e o MCP, sem detalhes oriundos da página."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def origin(url: object, *, secure: bool = False) -> str:
    """Retorna origem canônica e rejeita credenciais na URL e esquemas locais."""
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\x7f\\]", url):
        raise BrowserError("invalid_url")
    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if (scheme not in ({"https"} if secure else {"http", "https"}) or not host
                or parsed.username is not None or parsed.password is not None
                or "%" in parsed.netloc or parsed.netloc.endswith(":")):
            raise ValueError
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host)}]"
        elif not host or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                             for label in host.split(".")):
            raise ValueError
        default = 443 if scheme == "https" else 80
        port = parsed.port if parsed.port is not None else default
        if not port:
            raise ValueError
    except (ValueError, UnicodeError):
        raise BrowserError("invalid_url") from None
    return f"{scheme}://{host}" + (f":{port}" if port != default else "")


def public_url(url: str) -> str:
    """Projeta a origem sem parâmetros, fragmentos ou identificadores de caminho."""
    try:
        return origin(url)
    except BrowserError:
        return ""


def _selector(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise BrowserError("invalid_selector")
    return value.strip()


def _target(value: object) -> dict:
    if not isinstance(value, dict) or value.keys() - {"selector", "frame"}:
        raise BrowserError("invalid_selector")
    frame = value.get("frame", [])
    if not isinstance(frame, list) or len(frame) > 5:
        raise BrowserError("invalid_selector")
    return {"selector": _selector(value.get("selector")), "frame": [_selector(item) for item in frame]}


def _credential(value: object) -> dict:
    if not isinstance(value, dict) or value.keys() != {"profile", "entry"}:
        raise BrowserError("invalid_credential")
    profile, entry = value["profile"], value["entry"]
    if not isinstance(profile, str) or not PROFILE.fullmatch(profile) or not isinstance(entry, str):
        raise BrowserError("invalid_credential")
    try:
        return {"profile": profile, "entry": str(UUID(entry))}
    except ValueError:
        raise BrowserError("invalid_credential") from None


def portal_definition(value: object, *, draft: bool = False) -> dict:
    if not isinstance(value, dict):
        raise BrowserError("invalid_portal")
    label, url, origins = value.get("label"), value.get("url"), value.get("origins")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 120:
        raise BrowserError("invalid_portal")
    start = origin(url, secure=True)
    if not isinstance(origins, list) or not 1 <= len(origins) <= 32:
        raise BrowserError("invalid_origins")
    canonical = []
    for item in origins:
        candidate = origin(item, secure=True)
        if urlsplit(item).path not in ("", "/") or urlsplit(item).query or urlsplit(item).fragment:
            raise BrowserError("invalid_origins")
        if candidate not in canonical:
            canonical.append(candidate)
    if start not in canonical:
        raise BrowserError("invalid_origins")
    result = {"label": label.strip(), "url": url, "origins": canonical}
    if draft:
        return result
    policy, steps = value.get("policy"), value.get("steps")
    if policy not in ("approval", "automatic") or not isinstance(steps, list) or not 1 <= len(steps) <= 5:
        raise BrowserError("invalid_portal")
    fields_seen = set()
    normalized = []
    for step in steps:
        if not isinstance(step, dict) or step.keys() != {"origin", "destination", "fields", "submit"}:
            raise BrowserError("invalid_step")
        current = origin(step["origin"], secure=True)
        destination = origin(step["destination"], secure=True)
        fields = step["fields"]
        if (current not in canonical or destination not in canonical or not isinstance(fields, dict)
                or not fields or fields.keys() - {"username", "password", "totp"} or fields_seen & fields.keys()):
            raise BrowserError("invalid_step")
        fields_seen.update(fields)
        normalized.append({
            "origin": current, "destination": destination, "submit": _target(step["submit"]),
            "fields": {key: _target(target) for key, target in fields.items()},
        })
    if not {"username", "password"} <= fields_seen:
        raise BrowserError("invalid_step")
    success = value.get("success")
    if not isinstance(success, dict) or success.keys() != {"origin", "target"}:
        raise BrowserError("invalid_success")
    success_origin = origin(success["origin"], secure=True)
    if success_origin not in canonical:
        raise BrowserError("invalid_success")
    login = _credential(value.get("login"))
    totp = value.get("totp")
    if totp is not None and "totp" not in fields_seen:
        raise BrowserError("invalid_credential")
    return result | {
        "policy": policy, "steps": normalized, "login": login,
        "totp": _credential(totp) if totp is not None else None,
        "success": {"origin": success_origin, "target": _target(success["target"])},
    }


def normalize(value: object) -> dict:
    if (not isinstance(value, dict) or value.keys() != EMPTY.keys()
            or type(value["revision"]) is not int or value["revision"] < 0 or type(value["enabled"]) is not bool):
        raise BrowserError("invalid_configuration")
    portals = value["portals"]
    projects = value["projects"]
    if not isinstance(portals, dict) or len(portals) > 100 or not isinstance(projects, dict) or len(projects) > 1000:
        raise BrowserError("invalid_configuration")
    configured = {}
    for key, portal in portals.items():
        if not isinstance(key, str) or not PORTAL_ID.fullmatch(key):
            raise BrowserError("invalid_portal")
        configured[key] = portal_definition(portal)
    grants = {}
    for key, grant in projects.items():
        if (not isinstance(key, str) or not PROJECT_ID.fullmatch(key) or not isinstance(grant, dict)
                or grant.keys() != {"public", "portals"} or type(grant["public"]) is not bool
                or not isinstance(grant["portals"], list) or len(grant["portals"]) > len(configured)
                or any(not isinstance(item, str) or item not in configured for item in grant["portals"])):
            raise BrowserError("invalid_grant")
        granted = list(dict.fromkeys(grant["portals"]))
        if grant["public"] or granted:
            grants[key] = {"public": grant["public"], "portals": granted}
    return {"revision": value["revision"], "enabled": value["enabled"], "projects": grants, "portals": configured}


class BrowserConfiguration:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / "configs" / "mcp" / "browser.json"

    def load(self) -> dict:
        try:
            if self.path.resolve() != self.path:
                raise BrowserError("invalid_configuration")
            with self.path.open("rb") as stream:
                content = stream.read(512 * 1024 + 1)
            if len(content) > 512 * 1024:
                raise BrowserError("invalid_configuration")
            return normalize(json.loads(content))
        except FileNotFoundError:
            return normalize(EMPTY)
        except (OSError, ValueError, RecursionError):
            raise BrowserError("invalid_configuration", 503) from None

    def save(self, value: dict, current: dict) -> dict:
        candidate = normalize(value)
        if candidate["revision"] != current["revision"]:
            raise BrowserError("revision_conflict", 409)
        candidate["revision"] += 1
        write_instance_text(self.root, self.path, json.dumps(candidate, ensure_ascii=False, indent=2) + "\n")
        return candidate
