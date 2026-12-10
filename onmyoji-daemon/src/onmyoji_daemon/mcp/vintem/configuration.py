"""Valida perfis Vintém e suas referências locais ao KeePass."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from ..artifacts import ArtifactPathError, reject_links, workspace
from .errors import VintemError


DEFAULT_ORIGIN = "https://vintem.rodrigogml.eng.br"
DEFAULT_ENTRY_PREFIX = "APIs/Vintém/"
PROFILE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
TOKEN_PATTERN = re.compile(r"vintem_[a-f0-9]{32}_[a-f0-9]{64}")
PROFILE_FIELDS = {
    "description": 240,
    "origin": 300,
    "mode": 20,
    "credential_profile": 128,
    "credential_entry_path": 512,
    "credential_field": 128,
}


def empty_configuration() -> dict:
    return {"schema_version": 1, "profiles": {}}


def revision(document: dict) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def credential_entry_path(name: str, form: dict) -> str:
    """Usa o caminho do perfil, salvo quando o operador escolhe uma entrada própria."""
    custom = form.get("customize_credential_entry_path", "")
    if custom == "":
        return DEFAULT_ENTRY_PREFIX + name
    if custom != "1":
        raise VintemError("invalid_entry", "Selecione se deseja personalizar a entrada do KeePass.")
    entry = form.get("credential_entry_path", "").strip().replace("\\", "/").strip("/")
    if any(not part.strip() or part in {".", ".."} for part in entry.split("/")):
        raise VintemError("invalid_entry", "Informe o caminho completo da entrada do KeePass.")
    return entry


def https_origin(value: str) -> str:
    """Aceita uma origem HTTPS administrada pelo operador, com porta opcional."""
    try:
        origin = urlsplit(value)
        if (origin.scheme == "https" and origin.hostname and origin.path in {"", "/"}
                and not origin.query and not origin.fragment and origin.username is None
                and re.fullmatch(r"[a-zA-Z0-9.\-:\[\]]+", origin.netloc)
                and not origin.netloc.endswith(":") and (origin.port is None or origin.port > 0)
                and not any(char.isspace() or ord(char) < 32 for char in value) and not set(value) & {"?", "#"}):
            return f"https://{origin.netloc.lower()}"
    except ValueError:
        pass
    raise VintemError("invalid_origin", "Informe a origem HTTPS do Vintém, sem caminho, credenciais ou parâmetros.")


def upload_roots(root: Path, values: list[str]) -> list[str]:
    """Restringe as raízes de importação ao Work externo da instância."""
    if not values:
        return []
    try:
        work = workspace(root)
        if work.is_relative_to(root.resolve()):
            raise ArtifactPathError("Configure um Work externo à raiz da instância.")
        roots = []
        for value in values:
            path = Path(value).expanduser()
            reject_links(path)
            if not path.is_absolute() or not path.is_dir() or not path.resolve().is_relative_to(work):
                raise ArtifactPathError("Informe diretórios existentes dentro do Work para importar CSV.")
            roots.append(str(path.resolve()))
    except (OSError, ValueError) as error:
        message = str(error) if isinstance(error, ArtifactPathError) else "Não foi possível validar os diretórios de importação."
        raise VintemError("invalid_upload_roots", message) from None
    return list(dict.fromkeys(roots))


def validate_configuration(document: dict) -> None:
    """Valida os dados publicados e recusa campos fora do contrato de perfil."""
    if (set(document) != {"schema_version", "profiles"} or type(document["schema_version"]) is not int
            or document["schema_version"] != 1 or not isinstance(document["profiles"], dict)):
        raise VintemError("invalid_config", "A configuração do MCP Vintém é inválida.")
    if len({name.casefold() for name in document["profiles"]}) != len(document["profiles"]):
        raise VintemError("profile_exists", "Use nomes internos distintos para os perfis Vintém.")
    for name, profile in document["profiles"].items():
        if (not PROFILE_NAME.fullmatch(name) or not isinstance(profile, dict)
                or set(profile) != {*PROFILE_FIELDS, "enabled", "readable_roots"} or type(profile["enabled"]) is not bool):
            raise VintemError("invalid_profile", "O perfil Vintém é inválido.")
        for key, maximum in PROFILE_FIELDS.items():
            value = profile[key]
            if not isinstance(value, str) or not 1 <= len(value) <= maximum or not value.strip() or re.search(r"[\x00-\x1f\x7f]", value):
                raise VintemError("invalid_profile", "Preencha a descrição, a origem e a referência completa do KeePass.")
            if TOKEN_PATTERN.search(value):
                raise VintemError("credential_in_form", "Guarde o token no KeePass e informe somente sua referência no perfil.")
        https_origin(profile["origin"])
        if profile["mode"] not in {"read", "write"}:
            raise VintemError("invalid_mode", "Selecione Consulta ou Consulta e operação.")
        roots = profile["readable_roots"]
        if (not isinstance(roots, list) or len(roots) > 20
                or any(not isinstance(path, str) or not 1 <= len(path) <= 2048 or re.search(r"[\x00-\x1f\x7f]", path)
                       or TOKEN_PATTERN.search(path) for path in roots)):
            raise VintemError("invalid_upload_roots", "Informe até 20 diretórios autorizados para importar CSV.")


def render_configuration(document: dict) -> str:
    lines = ["schema_version = 1"]
    for name, profile in sorted(document["profiles"].items()):
        lines.extend(("", f"[profiles.{name}]"))
        lines.extend(f"{key} = {json.dumps(profile[key], ensure_ascii=False)}" for key in (*PROFILE_FIELDS, "enabled", "readable_roots"))
    return "\n".join(lines) + "\n"
