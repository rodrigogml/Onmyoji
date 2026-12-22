"""Leitura e publicação das opções do Gateway pelo canal administrativo local."""
from __future__ import annotations

import hashlib
import json

from ..execution_gateway.execution_policy import read_policy, save_policy, validate_policy
from ..execution_gateway.runtime_limits import apply_policy
from .repository import WebConversationError


def revision(values: dict) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def execution_settings(gateway, fields: dict | None = None) -> dict:
    """Recusa edição obsoleta antes da gravação e só aplica opções validadas e publicadas."""
    with gateway.execution_settings_lock:
        root = gateway.settings.root
        try:
            values = read_policy(root)
            if fields is not None:
                if not isinstance(fields, dict) or fields.keys() != {"revision", "settings"}:
                    raise ValueError
                if fields["revision"] != revision(values):
                    raise WebConversationError("revision_conflict", "Recarregue os limites antes de salvar.")
                if not isinstance(fields["settings"], dict):
                    raise ValueError
                values = validate_policy(fields["settings"])
                save_policy(root, values)
                apply_policy(gateway, values)
        except OSError as error:
            raise WebConversationError("service_unavailable", "Não foi possível acessar as configurações.") from error
        return {"settings": values, "revision": revision(values),
                "post_turn_available": gateway.capabilities.supports("post_turn")}
