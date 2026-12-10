"""Consulta e grava o token Vintém com confirmação do destino KeePass."""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from ..configuration import McpConfiguration
from ..credentials import CredentialError, KeePassCredentialResolver
from ..reconciliation import McpReconciliation
from .client import VintemClient
from .configuration import TOKEN_PATTERN, revision
from .errors import VintemError


def _reference(profile: dict) -> tuple[str, str, str]:
    return (profile["credential_profile"], profile["credential_entry_path"], profile["credential_field"])


def _ticket(name: str, reference: tuple[str, str, str], profile_revision: str, vault_revision: str) -> str:
    content = json.dumps([name, reference, profile_revision, vault_revision], ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def token_editor(resolver: KeePassCredentialResolver, name: str, profile: dict, profile_revision: str) -> dict:
    """Expõe o estado do campo e uma confirmação de revisão, sem devolver o token."""
    reference = _reference(profile)
    editor = {"name": name, "profile_revision": profile_revision, "credential_profile": reference[0],
              "entry_path": reference[1], "field": reference[2]}
    try:
        exists, value, vault_revision = resolver.inspect_managed_field(*reference)
    except CredentialError as error:
        return {**editor, "state": "unavailable", "message": str(error)}
    if not exists:
        state = "missing_entry"
    elif not value:
        state = "empty_field"
    else:
        state = "saved_token" if TOKEN_PATTERN.fullmatch(value) else "saved_value"
    return {**editor, "state": state, "ticket": _ticket(name, reference, profile_revision, vault_revision)}


def save_token(config: McpConfiguration, resolver: KeePassCredentialResolver, name: str, profile: dict,
               profile_revision: str, form: dict, *, client: VintemClient | None = None) -> None:
    """Valida a confirmação e revalida destino e revisão antes de tocar o cofre."""
    token = form.get("token", "").strip()
    ticket = form.get("token_ticket", "")
    if not TOKEN_PATTERN.fullmatch(token):
        raise VintemError("invalid_token_format", "Cole o token completo emitido no Vintém.")
    if not re.fullmatch(r"[a-f0-9]{64}", ticket):
        raise VintemError("credential_changed", "Confira a entrada no KeePass antes de salvar o token.")
    reference = _reference(profile)
    try:
        _, current, vault_revision = resolver.inspect_managed_field(*reference)
        if not hmac.compare_digest(ticket, _ticket(name, reference, profile_revision, vault_revision)):
            raise VintemError("credential_changed", "O cofre mudou após a consulta. Abra Gerenciar token novamente.")
        if current and form.get("replace_token") != "1":
            raise VintemError("confirmation_required", "Confirme a substituição do valor atual no KeePass.")
        if current != token and profile["enabled"]:
            (client or VintemClient(config.root)).test_connection(profile, candidate_token=token)
        with McpReconciliation(config.root).configuration_update():
            if revision(config.vintem()) != profile_revision:
                raise VintemError("stale_revision", "Os perfis Vintém mudaram. Reabra a página e revise a configuração.")
            resolver.save_managed_field(*reference, token, expected_revision=vault_revision)
    except CredentialError as error:
        code = "credential_changed" if error.code == "vault_changed" else "credential_unavailable"
        raise VintemError(code, str(error)) from None
