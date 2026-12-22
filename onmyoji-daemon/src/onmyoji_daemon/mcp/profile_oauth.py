"""Consentimento remoto com PKCE para os perfis Google e Spotify do MCP."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
import time
from urllib import parse, request

from ..public_hosts.origin import https_origin
from ..state_layout import state_path
from .configuration import McpConfiguration
from .credentials import CredentialError, KeePassCredentialResolver
from .credentials.keepass import KEEPASS_FIELDS
from .google.configuration import validate_configuration as validate_google
from .oauth_broker import GOOGLE_CALLBACK_PATH, SPOTIFY_CALLBACK_PATH, OAuthError
from .spotify.configuration import validate_configuration as validate_spotify


ENDPOINTS = {
    "google": (GOOGLE_CALLBACK_PATH, "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"),
    "spotify": (SPOTIFY_CALLBACK_PATH, "https://accounts.spotify.com/authorize", "https://accounts.spotify.com/api/token"),
}
FIELDS = {
    "describe": {"redirectUri"},
    "start": {"state", "sessionId", "redirectUri"},
    "complete": {"code", "state", "sessionId", "redirectUri"},
    "cancel": {"sessionId"},
}
LIFETIME = 600


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _check(condition: object, code: str = "oauth_session_invalid") -> None:
    if not condition:
        raise OAuthError("Confira o perfil, as credenciais e a autorização OAuth.", code)


def _object(value: str) -> dict:
    try:
        result = json.loads(value or "{}")
    except ValueError:
        raise OAuthError("Estado OAuth inválido no cofre.", "invalid_vault_notes") from None
    _check(isinstance(result, dict), "invalid_vault_notes")
    return result


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise OAuthError("O provedor redirecionou a troca OAuth.", "oauth_redirect")


def _exchange(endpoint: str, fields: dict, timeout: int) -> str:
    """Faz uma única troca no provedor e descarta a resposta após extrair o refresh token."""
    req = request.Request(endpoint, data=parse.urlencode(fields).encode(), method="POST",
                          headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with request.build_opener(_NoRedirect).open(req, timeout=timeout) as response:
            tokens = json.loads(response.read(1048577))
    except (OSError, ValueError):
        raise OAuthError("Não foi possível concluir a autorização.", "oauth_exchange_failed") from None
    _check(isinstance(tokens, dict) and not tokens.get("error") and isinstance(tokens.get("access_token"), str)
           and tokens["access_token"].strip(), "oauth_exchange_failed")
    refresh = tokens.get("refresh_token")
    _check(isinstance(refresh, str) and refresh.strip(), "oauth_refresh_missing")
    return refresh


class ProfileOAuth:
    """Vincula a autorização ao perfil, aplicativo, destino KeePass e URI escolhida pelo broker.

    O campo protegido de pendências acompanha a mesma entrada das credenciais. Cada
    identificador Google ou campo de token Spotify tem sua própria sessão, inclusive
    quando vários perfis usam o mesmo cliente.
    """

    def __init__(self, provider: str, root: Path, name: str, redirect: str):
        self.provider, self.root, self.name, self.redirect = provider, root, name, redirect
        self.profile, self.defaults = self._configuration()
        self.credentials = KeePassCredentialResolver(root)
        profile = self.profile
        self.destination = profile["credential_profile"], profile["credential_entry_path"]
        self.pending_field = f"Onmyoji.{provider}.OAuth.Pending"
        self.token_field = "Notes" if provider == "google" else KEEPASS_FIELDS[profile["refresh_token_field"]]
        self.slot = profile["oauth_profile"] if provider == "google" else self.token_field
        client = KEEPASS_FIELDS[profile["client_id_field"]]
        secret = KEEPASS_FIELDS[profile["client_secret_field"]] if provider == "google" else None
        _check(client != secret and self.token_field not in (client, secret), "invalid_vault_credentials")
        fields = (client, self.token_field, self.pending_field) + ((secret,) if secret else ())
        exists, values, self.revision = self.credentials.inspect_managed_fields(*self.destination, fields)
        _check(exists and values[client].strip() and (not secret or values[secret].strip()), "invalid_vault_credentials")
        self.client_id = values[client]
        self.client_secret = values[secret] if secret else None
        self.pending = _object(values[self.pending_field])
        previous = values[self.token_field]
        if provider == "google":
            self.notes = _object(previous) if previous else {"version": 1, "profiles": {}}
            _check(self.notes.get("version") == 1 and isinstance(self.notes.get("profiles"), dict), "invalid_vault_notes")
            self.account = self.notes["profiles"].setdefault(self.slot, {})
            _check(isinstance(self.account, dict), "invalid_vault_notes")
            previous = self.account.get("refresh_token")
        self.binding = _digest([provider, name, profile, self.defaults["scopes"], redirect, self.client_id])
        # Este vínculo inclui segredos e permanece somente no KDBX criptografado.
        self.vault_binding = _digest([self.binding, self.client_secret, previous])

    def _configuration(self) -> tuple[dict, dict]:
        config = McpConfiguration(self.root)
        if self.provider == "google":
            document = config.google()
            validate_google(document)
        else:
            document = config.spotify()
            validate_spotify(document)
        _check(self.name in document["profiles"], "profile_not_found")
        return document["profiles"][self.name], document["defaults"]

    def describe(self) -> dict:
        authorize = ENDPOINTS[self.provider][1]
        return {"issuer": "https://" + parse.urlsplit(authorize).netloc, "authorizationEndpoint": authorize,
                "redirectUri": self.redirect, "storage_root": str(state_path(self.root, "mcp", self.provider)),
                "binding": self.binding}

    def _save(self, field: str, value: str) -> None:
        """Uma revisão divergente do cofre ou do perfil cancela a gravação."""
        with self.credentials.managed_fields_update(*self.destination, {field: value},
                                                    expected_revision=self.revision, replace=True):
            _check(self._configuration() == (self.profile, self.defaults))

    def start(self, state: str, session: str) -> dict:
        now = time.time()
        _check(all(isinstance(item, dict) and type(item.get("expires")) in (int, float)
                   for item in self.pending.values()), "invalid_vault_notes")
        self.pending = {key: value for key, value in self.pending.items() if value["expires"] > now}
        _check(self.slot not in self.pending, "oauth_active")
        verifier = secrets.token_urlsafe(64)
        self.pending[self.slot] = {"session": session, "profile": self.name, "binding": self.vault_binding,
                                   "verifier": verifier, "state": _digest(state), "expires": now + LIFETIME}
        self._save(self.pending_field, json.dumps(self.pending))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        fields = {"client_id": self.client_id, "response_type": "code", "redirect_uri": self.redirect,
                  "scope": " ".join(self.defaults["scopes"]), "state": state,
                  "code_challenge_method": "S256", "code_challenge": challenge}
        if self.provider == "google":
            fields.update(access_type="offline", prompt="consent")
        return {"authorizationUrl": ENDPOINTS[self.provider][1] + "?" + parse.urlencode(fields), "expiresIn": LIFETIME}

    def cancel(self, session: str) -> dict:
        pending = self.pending.get(self.slot)
        if isinstance(pending, dict) and pending.get("session") == session and pending.get("profile") == self.name:
            del self.pending[self.slot]
            self._save(self.pending_field, json.dumps(self.pending))
        return {"cancelled": True}

    def complete(self, code: str, state: str, session: str) -> dict:
        pending = self.pending.get(self.slot)
        _check(isinstance(pending, dict) and pending.get("expires", 0) > time.time()
               and pending.get("session") == session and pending.get("profile") == self.name
               and pending.get("binding") == self.vault_binding and secrets.compare_digest(pending["state"], _digest(state)))
        # A sessão fica consumida mesmo se o provedor falhar ou o processo for interrompido.
        self.cancel(session)
        fields = {"client_id": self.client_id, "grant_type": "authorization_code", "code": code,
                  "redirect_uri": self.redirect, "code_verifier": pending["verifier"]}
        if self.client_secret:
            fields["client_secret"] = self.client_secret
        token = _exchange(ENDPOINTS[self.provider][2], fields, self.defaults["timeout_seconds"])
        current = ProfileOAuth(self.provider, self.root, self.name, self.redirect)
        _check(current.vault_binding == self.vault_binding and self.slot not in current.pending)
        if self.provider == "google":
            current.account["refresh_token"] = token
            token = json.dumps(current.notes, ensure_ascii=False)
        current._save(current.token_field, token)
        return {"authenticated": True}


def dispatch(provider: str, root: Path, data: dict) -> dict:
    """Aceita apenas as quatro operações privadas do broker e a rota exata do provedor."""
    _check(provider in ENDPOINTS and isinstance(data, dict) and type(data.get("version")) is int
           and data["version"] == 1 and isinstance(data.get("action"), str), "invalid_request")
    action = data["action"]
    _check(action in FIELDS and set(data) == {"version", "action", "profile"} | FIELDS[action]
           and all(isinstance(data[key], str) and data[key] for key in {"profile"} | FIELDS[action]), "invalid_request")
    redirect = data.get("redirectUri", "")
    if redirect:
        path = ENDPOINTS[provider][0]
        _check(redirect.endswith(path) and https_origin(redirect.removesuffix(path)) + path == redirect, "redirect_mismatch")
    oauth = ProfileOAuth(provider, root, data["profile"], redirect)
    if action == "describe":
        return oauth.describe()
    if action == "start":
        return oauth.start(data["state"], data["sessionId"])
    if action == "complete":
        return oauth.complete(data["code"], data["state"], data["sessionId"])
    return oauth.cancel(data["sessionId"])


def main_for(provider: str, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--onmyoji-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read(16385)
        _check(len(raw) <= 16384, "invalid_request")
        output = dispatch(provider, args.onmyoji_root, json.loads(raw))
    except Exception as error:
        code = error.code if isinstance(error, (CredentialError, OAuthError)) else None
        if not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]+", code):
            code = "oauth_adapter_failed"
        print(json.dumps({"ok": False, "error": {"code": code}}))
        return 2
    print(json.dumps({"ok": True, "data": output}))
    return 0
