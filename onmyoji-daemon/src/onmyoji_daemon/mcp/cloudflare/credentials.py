"""Publicação da credencial Cloudflare junto ao perfil DNS local."""
from contextlib import contextmanager
from pathlib import Path

from ...instance import identity
from ..artifacts import reject_links
from ..credentials import CredentialError, KeePassCredentialResolver
from ..credentials.encrypted import protected_field_update
from ..credentials.profile_lock import vault_profile_lock


def entry_prefix(root: Path) -> str:
    return f"{identity(root)}/MCP/Cloudflare:"


def validate_token(token: str) -> None:
    if not token or len(token) > 2048 or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise CredentialError("invalid_token", "Informe um API Token Cloudflare sem espaços ou quebras de linha.")


@contextmanager
def token_update(resolver: KeePassCredentialResolver, vault: str, entry: str, token: str, *, replace: bool):
    """Grava o API Token em Senha e restaura o cofre se o perfil falhar."""
    validate_token(token)
    root = resolver.root
    with vault_profile_lock(root):
        database, master, path, field = resolver._managed_field(vault, entry, "password")
        database = database.resolve()
        staging = root / "tmp"
        reject_links(staging)
        staging.mkdir(exist_ok=True)
        if staging.stat().st_dev != database.stat().st_dev:
            if database.is_relative_to(root):
                raise CredentialError("vault_volume_mismatch", "O cofre local deve ficar no volume de tmp/ para gravação atômica.")
            staging = database.parent
        with protected_field_update(database, master, path, field, token, create_entry=True,
                                    replace=replace, staging=staging):
            yield
