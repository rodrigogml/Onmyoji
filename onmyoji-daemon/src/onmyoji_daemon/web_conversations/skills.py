"""Catálogo e seleção explícita de skills no App Server do Gateway de Conversas."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
import re
import threading
import time
from typing import Any

from ..codex_app_server import CodexProtocolError
from .repository import PUBLIC_ID, WebConversationError


MAX_SELECTED_SKILLS = 12
_CACHE_TTL = 30
_FAILURE_TTL = 2
_CATALOG_WAIT = 0.75
_RPC_TIMEOUT = 6
_SKILL_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]*(?::[A-Za-z0-9][A-Za-z0-9_-]*)*"
_NAME = re.compile(_SKILL_NAME)
_MENTION = re.compile(rf"(?<![\w$/\\.'\"-])\$({_SKILL_NAME})(?![\w/\\-]|[.:][\w])")
_CODE = re.compile(r"(?m)^[ \t]{0,3}~{3,}|`+")
_SCOPES = frozenset({"admin", "repo", "system", "user", "plugin"})
_CATALOG_LOCK = threading.Lock()


def _mentioned_names(text: str) -> list[str]:
    """Reconhece tokens em texto livre e preserva código e menções escapadas."""
    if not isinstance(text, str) or "$" not in text:
        return []
    names: dict[str, None] = {}
    position = 0
    delimiter = ""
    for match in _CODE.finditer(text):
        marker = match.group().strip()
        if not delimiter:
            names.update(dict.fromkeys(_MENTION.findall(text, position, match.start())))
            delimiter = marker
        elif marker[0] == delimiter[0] and (
            len(marker) == len(delimiter) or len(delimiter) >= 3 and len(marker) >= len(delimiter)
        ):
            delimiter = ""
        position = match.end()
    if not delimiter:
        names.update(dict.fromkeys(_MENTION.findall(text, position)))
    return [name for name in names if len(name) <= 128]


def validate_skill_ids(value: object) -> list[str]:
    if value is None:
        return []
    if (not isinstance(value, list) or len(value) > MAX_SELECTED_SKILLS
            or any(not isinstance(identifier, str) or not PUBLIC_ID.fullmatch(identifier) for identifier in value)
            or len(set(value)) != len(value)):
        raise WebConversationError("invalid_skills", "Lista de skills inválida.")
    return value


def _canonical_skill(filename: object) -> Path | None:
    if not isinstance(filename, str) or len(filename) > 4096 or not filename.isprintable():
        return None
    path = Path(filename)
    if not path.is_absolute() or path.name.casefold() != "skill.md":
        return None
    try:
        canonical = path.resolve(strict=True)
        return canonical if canonical == path and canonical.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _digest(path: Path) -> str | None:
    if _canonical_skill(str(path)) is None:
        return None
    try:
        with path.open("rb") as source:
            return file_digest(source, "sha256").hexdigest()
    except OSError:
        return None


def _display_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join("".join(char for char in value[:limit] if char.isprintable() or char.isspace()).split())


@dataclass(frozen=True)
class _Skill:
    id: str
    name: str
    path: Path
    description: str
    scope: str | None
    title: str

    def public(self) -> dict[str, str]:
        result = {"id": self.id, "name": self.name, "description": self.description}
        if self.scope:
            result["scope"] = self.scope
        if self.title:
            result["title"] = self.title
        return result


def _catalogue(client, workspace: Path) -> tuple[_Skill, ...]:
    epoch = client.process_epoch
    if not isinstance(epoch, str) or not epoch:
        raise ValueError("Instância Codex indisponível.")
    result = client.request("skills/list", {"cwds": [str(workspace)], "forceReload": True},
                            timeout=_RPC_TIMEOUT, process_epoch=epoch)
    if not isinstance(result, dict) or not isinstance(result.get("data"), list) or client.process_epoch != epoch:
        raise ValueError("Catálogo de skills indisponível.")
    found: dict[str, _Skill] = {}
    matched_workspace = False
    for row in result["data"]:
        if not isinstance(row, dict) or not isinstance(row.get("cwd"), str) or Path(row["cwd"]) != workspace:
            continue
        matched_workspace = True
        if not isinstance(row.get("skills"), list):
            raise ValueError("Catálogo de skills inválido.")
        for skill in row["skills"]:
            if not isinstance(skill, dict) or skill.get("enabled") is not True:
                continue
            name, path = skill.get("name"), _canonical_skill(skill.get("path"))
            if not isinstance(name, str) or len(name) > 128 or not _NAME.fullmatch(name) or path is None:
                continue
            identifier = sha256(f"{workspace}\0{path}\0{name}".encode("utf-8", errors="surrogatepass")).hexdigest()
            interface = skill.get("interface")
            title = _display_text(interface.get("displayName"), 100) if isinstance(interface, dict) else ""
            description = _display_text(skill.get("description"), 500)
            scope = skill.get("scope")
            found[identifier] = _Skill(identifier, name, path, description,
                                       scope if isinstance(scope, str) and scope in _SCOPES else None, title)
    if result["data"] and not matched_workspace:
        raise ValueError("O Codex não consultou o workspace configurado.")
    return tuple(sorted(found.values(), key=lambda skill: (skill.name.casefold(), skill.id)))


def _matching_skills(catalogue: tuple[_Skill, ...], requested_names: list[str]) -> list[_Skill]:
    matches: dict[str, list[_Skill]] = {}
    for skill in catalogue:
        matches.setdefault(skill.name, []).append(skill)
    return [matches[name][0] for name in requested_names if len(matches.get(name, ())) == 1]


class WebSkillCatalog:
    """Limita a publicação ao workspace efetivo e mantém caminhos no Gateway."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.loading = {}
        self.catalogues = {}
        self.revision = 0

    def _key(self, workspace):
        settings = self.gateway.settings
        client = self.gateway.app_server
        epoch = client.process_epoch if client is not None and client.running() else None
        return (workspace or Path(settings.project)).resolve(), settings.executable, epoch

    def invalidate(self) -> None:
        with self.lock:
            self.revision += 1
            self.catalogues.clear()

    def _load(self, key, revision, ready):
        catalogue = None
        current = key
        try:
            client = self.gateway._app_client()
            current = key[:2] + (client.process_epoch,)
            catalogue = _catalogue(client, key[0])
        except (OSError, RuntimeError, ValueError):
            pass  # O portal nunca recebe um erro privado de descoberta.
        finally:
            with self.lock:
                if revision == self.revision and current == self._key(key[0]) and current[2] is not None:
                    self.catalogues.pop(current, None)
                    self.catalogues[current] = catalogue, time.monotonic() + (_CACHE_TTL if catalogue is not None else _FAILURE_TTL)
                    if len(self.catalogues) > 32:
                        self.catalogues.pop(next(iter(self.catalogues)))
                self.loading.pop(key, None)
                ready.set()

    def _get(self, refresh=False, workspace=None):
        if not self.gateway.settings.app_server_enabled or self.gateway.stop_event.is_set():
            return None, False
        with self.lock:
            key = self._key(workspace)
            cached = self.catalogues.get(key)
            if not refresh and cached and time.monotonic() < cached[1]:
                return cached[0], False
            if key not in self.loading:
                self.catalogues.pop(key, None)
                self.loading[key] = threading.Event()
                threading.Thread(target=self._load, args=(key, self.revision, self.loading[key]),
                                 daemon=True, name="web-codex-skills").start()
            ready = self.loading[key]
        ready.wait(_CATALOG_WAIT)
        with self.lock:
            cached = self.catalogues.get(self._key(workspace))
            if cached and time.monotonic() < cached[1]:
                return cached[0], False
            return None, key in self.loading

    def public(self, *, refresh=False, workspace=None) -> dict[str, Any]:
        catalogue, loading = self._get(refresh, workspace)
        result = {"available": catalogue is not None, "items": [skill.public() for skill in catalogue or ()]}
        if loading:
            result["loading"] = True
        return result

    def prepare(self, text: str, skill_ids: list[str] | None, *, workspace=None):
        """Resolve fora da transação, com erro aplicado apenas a um envio novo."""
        skill_ids = validate_skill_ids(skill_ids)
        mentions = _mentioned_names(text)[:MAX_SELECTED_SKILLS]
        if not mentions and not skill_ids:
            return None

        def resolve():
            catalogue, _ = self._get(workspace=workspace)
            if catalogue is None:
                if skill_ids:
                    raise WebConversationError("skills_unavailable", "O catálogo de skills do Codex está indisponível.")
                return [{"name": name} for name in mentions]
            by_id = {skill.id: skill for skill in catalogue}
            explicit = [by_id.get(identifier) for identifier in skill_ids or ()]
            if None in explicit:
                raise WebConversationError("invalid_skills", "Uma skill selecionada já não está disponível. Selecione-a novamente.")
            selected = dict.fromkeys([*explicit, *_matching_skills(catalogue, mentions)])
            if len(selected) > MAX_SELECTED_SKILLS:
                raise WebConversationError("invalid_skills", "Há muitas skills selecionadas para esta mensagem.")
            snapshot = []
            for skill in selected:
                digest = _digest(skill.path)
                if digest is None:
                    raise WebConversationError("invalid_skills", "Não foi possível validar uma skill selecionada.")
                snapshot.append({"id": skill.id, "name": skill.name, "path": str(skill.path), "digest": digest})
            return snapshot

        return resolve


def web_skill_catalog(gateway) -> WebSkillCatalog:
    with _CATALOG_LOCK:
        catalogue = getattr(gateway, "_web_skill_catalog", None)
        if catalogue is None:
            catalogue = gateway._web_skill_catalog = WebSkillCatalog(gateway)
        return catalogue


def selected_skill_inputs(gateway, client, text: str, turn_context: dict | None) -> tuple[str, list[dict[str, str]]]:
    """Reconfirma escolhas admitidas no processo que receberá o turno."""
    snapshot = (turn_context or {}).get("web_skills")
    if not snapshot:
        return text, []
    if (not isinstance(snapshot, list) or len(snapshot) > MAX_SELECTED_SKILLS
            or any(not isinstance(entry, dict) or set(entry) not in ({"name"}, {"id", "name", "path", "digest"})
                   or not all(isinstance(value, str) for value in entry.values()) for entry in snapshot)):
        raise CodexProtocolError("A seleção de skills desta mensagem é inválida.", kind="not_sent")
    confirmed = [entry for entry in snapshot if "id" in entry]
    pending = [entry["name"] for entry in snapshot if "id" not in entry]
    try:
        workspace = Path((turn_context or {}).get("web_project", {}).get("workspace") or gateway.settings.project).resolve()
        catalogue = _catalogue(client, workspace)
    except (OSError, RuntimeError, ValueError) as error:
        if not confirmed:
            return text, []
        raise CodexProtocolError("Não foi possível revalidar as skills desta mensagem.", kind="not_sent") from error
    by_id = {skill.id: skill for skill in catalogue}
    selected = []
    for entry in confirmed:
        skill = by_id.get(entry["id"])
        if skill is None or skill.name != entry["name"] or str(skill.path) != entry["path"] or _digest(skill.path) != entry["digest"]:
            raise CodexProtocolError("Uma skill desta mensagem mudou. Selecione-a novamente.", kind="not_sent")
        selected.append(skill)
    selected = list(dict.fromkeys([*selected, *_matching_skills(catalogue, pending)]))
    mentions = set(_mentioned_names(text))
    prefix = " ".join(f"${name}" for name in dict.fromkeys(skill.name for skill in selected) if name not in mentions)
    if prefix:
        text = f"{prefix} {text}" if text else prefix
    return text, [{"type": "skill", "name": skill.name, "path": str(skill.path)} for skill in selected]
