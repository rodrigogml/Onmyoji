"""Coordenação das edições de perfis entre o painel e o setup de terminal."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from typing import Iterator

from ...config_publication import operational_file_mode
from ...setup_initial import InitialSetupError, initial_installation_lock
from .keepass import CredentialError, mcp_credentials_path

_LOCK_NAME = "keepass-profiles.lock"


@contextmanager
def vault_profile_lock(root: Path) -> Iterator[None]:
    """Serializa gravações no catálogo e libera a trava mesmo se o processo terminar."""
    path = root / "tmp" / _LOCK_NAME
    if path.parent.is_symlink() or path.is_symlink():
        raise CredentialError("invalid_lock", "A trava do catálogo KeePass deve ficar na pasta temporária da instância.")
    if (mode := operational_file_mode(root)) is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                os.fchmod(stream.fileno(), mode)
        except FileExistsError:
            pass
    try:
        with initial_installation_lock(root, filename=_LOCK_NAME):
            yield
    except InitialSetupError as error:
        raise CredentialError("vault_busy", "Outra configuração KeePass está em andamento. Tente novamente.") from error


def vault_catalog_revision(root: Path) -> str:
    """Identifica o estado local sem incluir o conteúdo do catálogo na resposta."""
    try:
        content = b"\1" + mcp_credentials_path(root).read_bytes()
    except FileNotFoundError:
        content = b"\0"
    return sha256(content).hexdigest()
