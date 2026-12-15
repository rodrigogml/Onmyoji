"""Navegação e leitura pontual de um KDBX autorizado, sem alterar o arquivo."""
from __future__ import annotations

from base64 import b32decode, b32encode, b64decode
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hmac import digest
from pathlib import Path
import re
import time
from typing import Iterator
from unicodedata import combining, normalize
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from pykeepass import PyKeePass
from pykeepass.entry import Entry
from pykeepass.group import Group

from .keepass import CredentialError, KeePassCredentialResolver, _is_allowed_entry
from .profile_lock import vault_catalog_revision, vault_profile_lock


_PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,1024}\Z")
_REVISION = re.compile(r"[0-9a-f]{64}\Z")
_BASE32 = re.compile(r"[A-Z2-7]+={0,6}\Z", re.ASCII | re.IGNORECASE)
_ALGORITHMS = {"SHA1": "sha1", "SHA256": "sha256", "SHA512": "sha512"}
_STEAM_ALPHABET = "23456789BCDFGHJKMNPQRTVWXY"
_ACCESS_TIMEOUT = 2
_MAX_PAGE_SIZE = 100
_MAX_QUERY_BYTES = 1024
_MAX_CUSTOM_NAME_BYTES = 1024
_STANDARD_FIELDS = {"title", "username", "password", "url", "tags", "iconid", "times", "history", "notes", "otp"}
_OTP_PREFIXES = ("timeotp", "hmacotp", "totp", "hotp", "otpseed", "otpsecret", "otpauth", "keetraytotp", "keeotp")


def _read_id(value: str) -> UUID:
    if not isinstance(value, str) or len(value) != 36:
        raise CredentialError("invalid_id", "Identificador KeePass inválido.")
    try:
        result = UUID(value)
    except ValueError:
        raise CredentialError("invalid_id", "Identificador KeePass inválido.") from None
    if str(result) != value or result.int == 0:
        raise CredentialError("invalid_id", "Identificador KeePass inválido.")
    return result


def _canonical_segment(name: str) -> bool:
    return bool(name and name == name.strip() and name not in {".", ".."}
                and "/" not in name and "\\" not in name and all(ord(char) >= 32 and ord(char) != 127 for char in name))


def _search_text(value: str) -> str:
    return "".join(char for char in normalize("NFKD", value).casefold() if not combining(char))


def _validate_page(offset: int, limit: int) -> None:
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= _MAX_PAGE_SIZE:
        raise CredentialError("invalid_page", "Paginação KeePass inválida.")


@dataclass(repr=False)
class _EntryNode:
    entry: Entry
    name: str
    parts: tuple[str, ...]
    canonical: bool

    @property
    def display_path(self) -> str:
        return "/".join((*[part or "Grupo sem nome" for part in self.parts[:-1]], self.name or "Entrada sem título"))


@dataclass(repr=False)
class _GroupNode:
    group: Group
    name: str
    parts: tuple[str, ...]
    parent: _GroupNode | None
    canonical: bool
    visible: bool = False
    groups: list[_GroupNode] = field(default_factory=list)
    entries: list[_EntryNode] = field(default_factory=list)

    def visible_groups(self) -> list[_GroupNode]:
        return sorted((child for child in self.groups if child.visible), key=lambda child: (child.name.casefold(), child.group.uuid))

    def sorted_entries(self) -> list[_EntryNode]:
        return sorted(self.entries, key=lambda entry: (entry.name.casefold(), entry.entry.uuid))


class _VaultIndex:
    """Indexa UUIDs únicos e calcula a visibilidade por ancestralidade."""

    def __init__(self, database: PyKeePass, roots: list[str]):
        all_objects = [*database.groups, *database.entries]
        counts = Counter(item.uuid for item in all_objects)
        trash = database.recyclebin_group if database.tree.find("./Meta/RecycleBinUUID") is not None else None
        trash_id = trash.uuid if trash is not None else None
        root = database.root_group
        if root is None or root.uuid.int == 0 or counts[root.uuid] != 1 or root.uuid == trash_id:
            raise CredentialError("invalid_vault", "O cofre KeePass não tem um grupo raiz válido.")

        self.root = _GroupNode(root, root.name or "Cofre", (), None, True, visible=True)
        self.groups: dict[UUID, _GroupNode] = {root.uuid: self.root}
        self.entries: dict[UUID, _EntryNode] = {}
        self.group_paths: Counter[str] = Counter()
        self.entry_paths: Counter[str] = Counter()
        pending = [self.root]
        while pending:
            current = pending.pop()
            for child in current.group.subgroups:
                name = child.name or ""
                parts = (*current.parts, name)
                canonical = current.canonical and _canonical_segment(name)
                self.group_paths["/".join(parts)] += 1
                if child.uuid == trash_id or child.uuid.int == 0 or counts[child.uuid] != 1:
                    continue
                visible = self._allowed(parts, canonical, roots)
                node = _GroupNode(child, name, parts, current, canonical, visible=visible)
                current.groups.append(node)
                self.groups[child.uuid] = node
                pending.append(node)

            for entry in current.group.entries:
                name = entry.title or ""
                parts = (*current.parts, name)
                canonical = current.canonical and _canonical_segment(name)
                self.entry_paths["/".join(parts)] += 1
                if entry.uuid.int == 0 or counts[entry.uuid] != 1 or not self._allowed(parts, canonical, roots):
                    continue
                node = _EntryNode(entry, name, parts, canonical)
                current.entries.append(node)
                self.entries[entry.uuid] = node
                current.visible = True

        for node in reversed(self.groups.values()):
            if node.visible and node.parent is not None:
                node.parent.visible = True

    @staticmethod
    def _allowed(parts: tuple[str, ...], canonical: bool, roots: list[str]) -> bool:
        return not roots or (canonical and _is_allowed_entry("/".join(parts), roots, literal=True))

    def _path(self, parts: tuple[str, ...], *, canonical: bool, is_entry: bool) -> str | None:
        ancestor_count = len(parts) if is_entry else len(parts) + 1
        if not canonical or any(self.group_paths["/".join(parts[:count])] != 1 for count in range(1, ancestor_count)):
            return None
        path = "/".join(parts)
        if is_entry and self.entry_paths[path] != 1:
            return None
        # No KeePassXC, uma referência de entrada sem barras busca o título em todo o cofre.
        return "/" + path if is_entry and len(parts) == 1 else path

    def group_view(self, node: _GroupNode) -> dict:
        return {
            "id": str(node.group.uuid), "name": node.name or "Grupo sem nome",
            "path": self._path(node.parts, canonical=node.canonical, is_entry=False),
            "displayPath": "/".join(part or "Grupo sem nome" for part in node.parts),
        }

    def entry_view(self, node: _EntryNode) -> dict:
        _, totp = _entry_totp(node.entry)
        return {
            "id": str(node.entry.uuid), "name": node.name or "Entrada sem título",
            "path": self._path(node.parts, canonical=node.canonical, is_entry=True),
            "displayPath": node.display_path,
            "hasUsername": bool(node.entry.username), "hasPassword": bool(node.entry.password),
            "hasTotp": totp is not None,
        }


@dataclass(frozen=True, repr=False)
class _CustomField:
    name: str
    protected: bool
    value: str

    def description(self) -> dict:
        result = {"name": self.name, "protected": self.protected}
        if not self.protected:
            result["value"] = self.value
        return result


def _valid_custom_name(name: object) -> bool:
    if not isinstance(name, str) or not name.strip():
        return False
    try:
        size = len(name.encode("utf-8"))
    except UnicodeError:
        return False
    if size > _MAX_CUSTOM_NAME_BYTES or any(ord(char) < 32 or ord(char) == 127 for char in name):
        return False
    identifier = "".join(char for char in normalize("NFKC", name).casefold() if char.isalnum())
    return identifier not in _STANDARD_FIELDS and not identifier.startswith(_OTP_PREFIXES)


def _custom_fields(entry: Entry) -> list[_CustomField]:
    """Lê os atributos por nome literal, sem interpolá-los em expressões XPath."""
    fields = []
    seen = Counter()
    for item in entry._element.findall("String"):
        names = item.findall("Key")
        if len(names) != 1:
            continue
        name = names[0].text
        if not _valid_custom_name(name):
            continue
        seen[name] += 1
        values = item.findall("Value")
        if len(values) != 1:
            continue
        value = values[0]
        text = value.text or ""
        if "otpauth://" in text.casefold():
            continue
        protected = any(value.get(flag, "").casefold() not in {"", "false", "0"} for flag in ("Protected", "ProtectInMemory"))
        fields.append(_CustomField(name, protected, text))
    return [item for item in fields if seen[item.name] == 1]


def _entry_timestamp(entry: Entry, field_name: str) -> str | None:
    try:
        instant = getattr(entry, field_name)
    except (AttributeError, ValueError, OverflowError):
        return None
    if not isinstance(instant, datetime):
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True, repr=False)
class _TotpParameters:
    secret: bytes
    algorithm: str
    digits: int
    period: int
    steam: bool = False

    def current(self) -> dict:
        counter = int(time.time()) // self.period
        mac = digest(self.secret, counter.to_bytes(8, "big"), self.algorithm)
        offset = mac[-1] & 15
        number = int.from_bytes(mac[offset:offset + 4], "big") & 0x7FFFFFFF
        if self.steam:
            symbols = []
            for _ in range(self.digits):
                number, index = divmod(number, len(_STEAM_ALPHABET))
                symbols.append(_STEAM_ALPHABET[index])
            value = "".join(symbols)
        else:
            value = f"{number % 10 ** self.digits:0{self.digits}d}"
        return {"value": value, "expiresAt": (counter + 1) * self.period}


def _decode_base32(encoded: str) -> bytes:
    if not _BASE32.fullmatch(encoded):
        return b""
    unpadded = encoded.upper().rstrip("=")
    padded = unpadded + "=" * (-len(unpadded) % 8)
    if "=" in encoded and encoded.upper() != padded:
        return b""
    secret = b32decode(padded)
    return secret if b32encode(secret).decode("ascii") == padded else b""


def _make_totp(secret: bytes, algorithm: str, digits: str, period: str, *, steam: bool = False) -> _TotpParameters | None:
    digest_name = _ALGORITHMS.get(algorithm.upper().removeprefix("HMAC-").replace("SHA-", "SHA"))
    if not secret or not digest_name or not re.fullmatch(r"(?:[1-9]|10)", digits):
        return None
    if not re.fullmatch(r"[0-9]{1,5}", period) or not 0 < int(period) <= 86400:
        return None
    if steam and digits != "5":
        return None
    return _TotpParameters(secret, digest_name, int(digits), int(period), steam)


def _totp_parameters(raw: str | None) -> _TotpParameters | None:
    """Lê o atributo otp em formato URI ou KeeOtp, sem devolver a semente."""
    if not raw or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return None
    try:
        parsed = urlsplit(raw)
        if parsed.fragment:
            return None
        if (parsed.scheme, parsed.netloc) == ("otpauth", "totp"):
            keys = ("secret", "algorithm", "digits", "period")
            query = parsed.query
        elif not parsed.scheme and not parsed.netloc and not parsed.query:
            keys = ("key", "otpHashMode", "size", "step")
            query = raw
        else:
            return None
        parameters = parse_qs(query, keep_blank_values=True, max_num_fields=32)
        if any(len(values) != 1 for values in parameters.values()):
            return None
        encoder = parameters.get("encoder", [""])[0]
        if encoder not in {"", "steam"}:
            return None
        defaults = ("", "SHA1", "5" if encoder == "steam" else "6", "30")
        encoded, algorithm, digits, period = (parameters.get(key, [default])[0] for key, default in zip(keys, defaults))
        return _make_totp(_decode_base32(encoded), algorithm, digits, period, steam=encoder == "steam")
    except ValueError:
        return None


def _entry_totp(entry: Entry) -> tuple[bool, _TotpParameters | None]:
    """Distingue TOTP ausente de configuração inválida nos formatos do KeePass."""
    legacy = entry.get_custom_property("TOTP Settings")
    if legacy is not None:
        step, separator, digits = legacy.partition(";")
        if not separator:
            return True, None
        try:
            seed = _decode_base32(entry.get_custom_property("TOTP Seed") or "")
            if digits == "S":
                return True, _make_totp(seed, "SHA1", "5", "30", steam=True)
            return True, _make_totp(seed, "SHA1", digits, step)
        except ValueError:
            return True, None
    otp = entry.otp
    if otp is not None:
        return bool(otp), _totp_parameters(otp)
    decoders = {
        "TimeOtp-Secret-Base32": _decode_base32,
        "TimeOtp-Secret-Base64": lambda text: b64decode(text, validate=True),
        "TimeOtp-Secret-Hex": bytes.fromhex,
        "TimeOtp-Secret": str.encode,
    }
    configured = [(decode, value) for name, decode in decoders.items() if (value := entry.get_custom_property(name)) is not None]
    if len(configured) != 1:
        return bool(configured), None
    (decode, value), = configured
    try:
        return True, _make_totp(
            decode(value), entry.get_custom_property("TimeOtp-Algorithm") or "SHA1",
            entry.get_custom_property("TimeOtp-Length") or "6", entry.get_custom_property("TimeOtp-Period") or "30",
        )
    except ValueError:
        return True, None


class VaultBrowser:
    """Abre o KDBX por operação e retorna a projeção autorizada pelo perfil.

    Chamadores devem autenticar o operador antes de chamar esta classe. Os
    valores selecionados são devolvidos em memória e a classe não retém o cofre.
    """

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.resolver = KeePassCredentialResolver(self.root)

    @contextmanager
    def _index(self, profile_name: str, revision: str) -> Iterator[tuple[_VaultIndex, dict]]:
        if not isinstance(profile_name, str) or not _PROFILE_NAME.fullmatch(profile_name):
            raise CredentialError("invalid_profile", "Perfil KeePass inválido.")
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
            raise CredentialError("stale_revision", "Atualize a seleção do perfil KeePass.")
        with vault_profile_lock(self.root):
            if vault_catalog_revision(self.root) != revision:
                raise CredentialError("stale_revision", "Os perfis KeePass mudaram. Atualize a seleção do perfil.")
            defaults, profile, vault = self.resolver._settings(profile_name)
            roots = profile.get("allowed_entry_roots", [])
            if not isinstance(roots, list) or not all(isinstance(item, str) and item.strip() for item in roots):
                raise CredentialError("invalid_config", "Raízes permitidas do perfil são inválidas.")
            _, configured_path, _ = self.resolver._command_settings(vault, defaults)
            password = self.resolver._master_password(profile, timeout_seconds=_ACCESS_TIMEOUT)
            try:
                database = PyKeePass(self.root / Path(configured_path), password=password)
                index = _VaultIndex(database, roots)
            except CredentialError:
                raise
            except Exception:
                raise CredentialError("vault_unavailable", "Não foi possível abrir o cofre KeePass.") from None
            finally:
                del password
            yield index, profile

    def catalog(self, profile_name: str, *, revision: str) -> dict:
        """Projeta a árvore autorizada em uma única abertura do KDBX.

        A raiz precede os filhos. Grupos irmãos e entradas de cada grupo seguem
        a ordem da navegação. Os metadados incluem vínculos por UUID e permitem
        navegar sem manter o KDBX aberto.
        """
        with self._index(profile_name, revision) as (index, _):
            groups = []
            entries = []
            pending = [index.root]
            while pending:
                group = pending.pop()
                group_id = str(group.group.uuid)
                parent_id = str(group.parent.group.uuid) if group.parent is not None else None
                groups.append(index.group_view(group) | {"parentId": parent_id})
                entries.extend(index.entry_view(entry) | {"groupId": group_id} for entry in group.sorted_entries())
                pending.extend(reversed(group.visible_groups()))
            return {"rootId": str(index.root.group.uuid), "groups": groups, "entries": entries}

    def list_group(self, profile_name: str, *, revision: str, group_id: str | None = None,
                   offset: int = 0, limit: int = _MAX_PAGE_SIZE) -> dict:
        """Lista os filhos visíveis e os ancestrais do grupo escolhido.

        Grupos precedem entradas na paginação. Valores de credenciais e a
        semente TOTP ficam fora dos metadados. Um UUID inacessível é tratado
        como ausente, com código ``group_not_found``.
        """
        _validate_page(offset, limit)
        selected = _read_id(group_id) if group_id is not None else None
        with self._index(profile_name, revision) as (index, _):
            group = index.root if selected is None else index.groups.get(selected)
            if group is None or not group.visible:
                raise CredentialError("group_not_found", "Grupo KeePass indisponível neste perfil.")
            ancestors = []
            current = group.parent
            while current is not None:
                ancestors.append(index.group_view(current))
                current = current.parent
            groups = group.visible_groups()
            entries = group.sorted_entries()
            end = offset + limit
            entry_offset = max(0, offset - len(groups))
            entry_end = max(0, end - len(groups))
            return {
                "group": index.group_view(group), "breadcrumbs": list(reversed(ancestors)),
                "groups": [index.group_view(child) for child in groups[offset:end]],
                "entries": [index.entry_view(entry) for entry in entries[entry_offset:entry_end]],
                "nextOffset": end if end < len(groups) + len(entries) else None,
            }

    def search(self, profile_name: str, *, revision: str, query: str, offset: int = 0, limit: int = _MAX_PAGE_SIZE) -> dict:
        """Busca os termos no caminho das entradas autorizadas e retorna metadados."""
        _validate_page(offset, limit)
        if not isinstance(query, str) or len(query.encode("utf-8", errors="surrogatepass")) > _MAX_QUERY_BYTES:
            raise CredentialError("invalid_query", "Busca KeePass inválida.")
        terms = _search_text(query).split()
        if not terms:
            raise CredentialError("invalid_query", "Informe um termo de busca KeePass.")
        with self._index(profile_name, revision) as (index, _):
            matches = []
            for node in index.entries.values():
                path = _search_text(node.display_path)
                if all(term in path for term in terms):
                    matches.append((path, node.entry.uuid, node))
            matches.sort(key=lambda match: (match[0], match[1]))
            end = offset + limit
            return {"entries": [index.entry_view(node) for _, _, node in matches[offset:end]],
                    "nextOffset": end if end < len(matches) else None}

    def _require_entry(self, index: _VaultIndex, profile: dict, selected: UUID) -> _EntryNode:
        node = index.entries.get(selected)
        if node is None:
            raise CredentialError("entry_not_found", "Entrada KeePass indisponível neste perfil.")
        if node.canonical:
            self.resolver._require_allowed_entry(profile, "/".join(node.parts), literal=True)
        return node

    def details(self, profile_name: str, *, revision: str, entry_id: str) -> dict:
        """Descreve apenas a versão atual, sem senha, TOTP ou conteúdo de anexos."""
        selected = _read_id(entry_id)
        with self._index(profile_name, revision) as (index, profile):
            node = self._require_entry(index, profile, selected)
            entry = node.entry
            metadata = index.entry_view(node)
            expires = entry._element.findtext("Times/Expires", "").casefold() in {"true", "1"}
            auto_type_enabled = entry._element.findtext("AutoType/Enabled", "").casefold() in {"true", "1"}
            return {
                "name": metadata["name"], "path": metadata["path"], "displayPath": metadata["displayPath"],
                "uuid": metadata["id"], "username": entry.username or "", "url": entry.url or "", "notes": entry.notes or "",
                "tags": [tag for tag in entry.tags if tag], "hasPassword": metadata["hasPassword"], "hasTotp": metadata["hasTotp"],
                "createdAt": _entry_timestamp(entry, "ctime"), "modifiedAt": _entry_timestamp(entry, "mtime"),
                "accessedAt": _entry_timestamp(entry, "atime"),
                "expiresAt": _entry_timestamp(entry, "expiry_time") if expires else None,
                "customFields": [item.description() for item in _custom_fields(entry)],
                "attachments": [{"name": item.filename} for item in entry.attachments if item.filename],
                "autoType": {"enabled": auto_type_enabled, "sequence": entry.autotype_sequence or ""},
            }

    def credential_fields(self, profile_name: str, *, revision: str, entry_id: str) -> frozenset[str]:
        """Identifica os campos utilizáveis de uma entrada sem devolver valores."""
        selected = _read_id(entry_id)
        with self._index(profile_name, revision) as (index, profile):
            entry = self._require_entry(index, profile, selected).entry
            return frozenset(name for name, available in (
                ("username", bool(entry.username)), ("password", bool(entry.password)),
                ("totp", _entry_totp(entry)[1] is not None),
            ) if available)

    def reveal(self, profile_name: str, *, revision: str, entry_id: str, field: str, key: str | None = None) -> dict:
        """Lê apenas um campo ou o código TOTP vigente de um UUID permitido.

        Entradas ausentes ou inacessíveis lançam ``entry_not_found``. Campos
        vazios lançam ``secret_not_found`` e TOTP inválido, ``invalid_totp``.
        ``custom`` exige o nome exato de um atributo protegido elegível.
        """
        if not isinstance(field, str) or field not in {"username", "password", "totp", "custom"}:
            raise CredentialError("invalid_field", "Campo KeePass indisponível para leitura.")
        if (field == "custom" and not _valid_custom_name(key)) or (field != "custom" and key is not None):
            raise CredentialError("invalid_field", "Campo KeePass indisponível para leitura.")
        selected = _read_id(entry_id)
        with self._index(profile_name, revision) as (index, profile):
            node = self._require_entry(index, profile, selected)
            if field == "custom":
                value = next((item.value for item in _custom_fields(node.entry) if item.name == key and item.protected), "")
                if not value:
                    raise CredentialError("secret_not_found", "A entrada KeePass não contém o campo solicitado.")
                return {"value": value}
            if field == "totp":
                configured, parameters = _entry_totp(node.entry)
                if not configured:
                    raise CredentialError("secret_not_found", "A entrada KeePass não contém TOTP.")
                if parameters is None:
                    raise CredentialError("invalid_totp", "A entrada KeePass contém parâmetros TOTP inválidos ou incompatíveis.")
                return parameters.current()
            value = node.entry.username if field == "username" else node.entry.password
            if not value:
                raise CredentialError("secret_not_found", "A entrada KeePass não contém o campo solicitado.")
            return {"value": value}
