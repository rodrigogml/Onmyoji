"""Autoriza sessões, operações do navegador e acesso interno ao KeePass."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import os
import json
from pathlib import Path
import re
import secrets
import threading
import time

from ..codex import DEFAULT_TOOLS_APPROVAL_MODE
from ..credentials.keepass import CredentialError
from ..credentials.profile_lock import vault_catalog_revision
from ..runtime import mcp_runtime_python
from .configuration import BrowserConfiguration, BrowserError, normalize, origin, portal_definition
from .dependencies import BrowserDependencies
from .runtime import BrowserRuntime
from .tools import validate_call


TOOL_PATH = "/_onmyoji/browser-tool"
SETTINGS_PATH = "/api/browser/settings"
CONVERSATION_PATH = re.compile(r"/api/conversations/([A-Za-z0-9_-]{16,64})/browser")
_CAPABILITY = re.compile(r"[A-Za-z0-9_-]{43}")
_VIEWER = re.compile(r"[A-Za-z0-9_-]{16,64}")


def diagnostics(root: Path) -> dict:
    return BrowserDependencies(root).inspect()


@dataclass(frozen=True)
class BrowserContext:
    owner: str | None
    project: str | None
    conversation: str
    generation: int
    revision: int

    @property
    def lane(self) -> str:
        return f"{self.conversation}:{self.generation}:{self.revision}"


@dataclass
class LoginRequest:
    identifier: str
    grant: BrowserContext
    execution: str
    portal: str
    label: str
    expires: float
    response: bool | None = None


class BrowserService:
    """Vincula a credencial de transporte MCP à autorização efetiva do Gateway."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.root = gateway.settings.root.resolve()
        self.configuration = BrowserConfiguration(self.root)
        self.runtime = BrowserRuntime(self.root, gateway.settings.project)
        self.changed = threading.Condition()
        self.tokens: dict[str, BrowserContext] = {}
        self.channels: dict[str, str] = {}
        self.pending: dict[str, LoginRequest] = {}
        self.logins: set[str] = set()
        self.drafts: dict[tuple[str, str], dict] = {}
        self.jobs: dict[str, dict] = {}
        self.preparation: dict | None = None
        self.port = None

    def close(self):
        with self.changed:
            self.port = None
            self.tokens.clear()
            self.channels.clear()
            self.changed.notify_all()
        self.runtime.close()

    def revoke(self, *, project: str | None = None, conversation: str | None = None):
        with self.changed:
            for token, grant in tuple(self.tokens.items()):
                if (project is not None and grant.project == project) or grant.conversation == conversation:
                    self.tokens.pop(token)
                    self.channels.pop(grant.conversation, None)
            self.changed.notify_all()
        self.runtime.retire(self.runtime.revoke, project, conversation)

    def _conversation(self, conversation: str):
        gateway = self.gateway
        with gateway.database_lock:
            return gateway.database.execute(
                """SELECT w.owner,w.project_id,w.archived,p.archived,c.generation,c.codex_thread_id
                   FROM conversations c LEFT JOIN web_conversations w ON c.chat_id=w.gateway_id
                   LEFT JOIN web_projects p ON p.id=w.project_id AND p.owner=w.owner
                   WHERE c.chat_id=?""", (conversation,),
            ).fetchone()

    def _effective(self, conversation: str, owner: str | None = None) -> tuple[BrowserContext, dict]:
        row = self._conversation(conversation)
        if (row is None or (owner is not None and owner != row[0])
                or (conversation.startswith("web:") and row[0] is None)):
            raise BrowserError("not_found", 404)
        configured = self.configuration.load()
        if (not configured["enabled"] or row[2] or row[3] or self.port is None
                or self.gateway.stop_event.is_set()):
            raise BrowserError("browser_disabled", 404)
        return BrowserContext(row[0], row[1], conversation, row[4], configured["revision"]), configured["portals"]

    def thread_configuration(self, conversation: str, generation: int):
        try:
            grant, _ = self._effective(conversation)
        except BrowserError:
            return None, None
        if grant.generation != generation or not diagnostics(self.root)["ready"]:
            return None, None
        with self.changed:
            port = self.port
            if port is None:
                return None, None
            capability = self.channels.get(conversation)
            if capability is None or self.tokens.get(capability) != grant:
                if capability:
                    self.tokens.pop(capability, None)
                capability = secrets.token_urlsafe(32)
                self.channels[conversation] = capability
                self.tokens[capability] = grant
        source = Path(__file__).resolve().parents[3]
        packages = self.runtime.dependencies.python_path()
        python_path = os.pathsep.join(filter(None, (str(source), packages)))
        entry = {
            "command": str(mcp_runtime_python(self.root)),
            "args": ["-B", "-m", "onmyoji_daemon.mcp.browser.tools"],
            "env": {"PYTHONPATH": python_path, "ONMYOJI_BROWSER_CAPABILITY": capability,
                    "ONMYOJI_BROWSER_PORT": str(port)},
            "default_tools_approval_mode": DEFAULT_TOOLS_APPROVAL_MODE,
            "tool_timeout_sec": 220,
        }
        # Muda também após reiniciar o Gateway para substituir a conexão antiga.
        return entry, sha256(capability.encode("ascii")).hexdigest()

    def _active(self, capability: str):
        if not isinstance(capability, str) or not _CAPABILITY.fullmatch(capability):
            raise BrowserError("unauthorized", 401)
        with self.changed:
            grant = self.tokens.get(capability)
        if grant is None:
            raise BrowserError("unauthorized", 401)
        current, portals = self._effective(grant.conversation, grant.owner)
        if current != grant:
            raise BrowserError("browser_revoked", 403)
        row = self._conversation(grant.conversation)
        gateway = self.gateway
        with gateway.app_server_lock:
            if grant.owner is not None:
                active = gateway.app_turns.get(row[5]) if row else None
            else:
                turns = [turn for turn in gateway.app_turns.values() if turn.conversation_id == grant.conversation]
                active = turns[0] if len(turns) == 1 else None
            authorized = active is not None and (
                (active.origin == "web" and active.source_trust == "WEB_OPERATOR")
                or (active.origin == "telegram" and active.source_trust in {"OWNER", "AUTHORIZED_USER"})
                or (active.origin == "event" and active.browser_event_allowed)
            )
            if (not authorized or active.conversation_id != grant.conversation or active.generation != grant.generation
                    or active.cancel_requested or active.suppressed or active.completed.is_set()
                    or getattr(active, "web_planning", False) or not active.turn_id
                    or active.process_epoch != getattr(gateway.app_server, "process_epoch", "legacy")):
                raise BrowserError("browser_turn_inactive", 403)
        return grant, portals, active

    def call(self, capability: str, name: str, arguments: dict):
        validate_call(name, arguments)
        grant, portals, active = self._active(capability)

        def check():
            live, _, current = self._active(capability)
            if live != grant or current.execution_id != active.execution_id:
                raise BrowserError("browser_turn_inactive", 403)

        if name == "list_portals":
            return {"public": True, "portals": [
                {"id": key, "label": portal["label"]} for key, portal in portals.items()
            ]}
        if name == "open_url":
            url = arguments["url"]
            origin(url)
            return self.runtime.submit(self.runtime.navigate, grant.lane, ("public", grant.project, grant.lane), None, url, check)
        if name in ("open_portal", "login"):
            identifier = arguments["portal"]
            portal = portals.get(identifier)
            if portal is None:
                raise BrowserError("not_found", 404)
            binding = sha256(json.dumps([portal["origins"], portal["login"], portal["totp"]],
                                        sort_keys=True).encode("utf-8")).hexdigest()[:20]
            scope = grant.project or sha256(grant.conversation.encode("utf-8")).hexdigest()
            key = ("portal", scope, identifier, binding)
            if name == "open_portal":
                return self.runtime.submit(self.runtime.navigate, grant.lane, key, portal, portal["url"], check)
            return self._login(grant, active, identifier, portal, key, check)
        return self.runtime.submit(self.runtime.tool, grant.lane, name, arguments, check)

    def _login(self, grant, active, identifier, portal, key, check):
        with self.changed:
            if grant.lane in self.logins:
                raise BrowserError("login_pending", 409)
            self.logins.add(grant.lane)
        policy = portal["policy"]
        result = None
        try:
            if self.runtime.submit(self.runtime.prepare_login, grant.lane, key, portal, check, timeout=29):
                return {"status": "authenticated"}
            result = "cancelled"
            if policy == "approval":
                decision = (self._await_approval(grant, active.execution_id, identifier, portal, check)
                            if grant.owner is not None else self._telegram_approval(active, portal, check))
                if decision != "approved":
                    result = decision
                    return {"status": "intervention_required", "reason": decision}
            outcome = self.runtime.submit(self.runtime.login, grant.lane, key, portal, check, timeout=49)
            result = outcome.get("reason", outcome["status"])
            return outcome
        finally:
            with self.changed:
                self.logins.discard(grant.lane)
            if result is not None:
                self._audit(grant.owner or "", grant.project, identifier, policy, result)

    def _telegram_approval(self, active, portal, check) -> str:
        """Reutiliza a confirmação vinculada ao turno de uma conversa privada."""
        check()
        if (active.origin != "telegram" or active.source_trust != "OWNER"
                or self.gateway._conversation_kind(active.conversation_id) != "private"):
            return "approval_unavailable"
        try:
            result = self.gateway._app_server_request("item/tool/call", {
                "namespace": "telegram_gateway", "tool": "ask_menu",
                "threadId": active.thread_id, "turnId": active.turn_id,
                "arguments": {
                    "question": f"Autorizar a autenticação em {portal['label']}?",
                    "options": [{"id": "allow", "label": "Autorizar login"}, {"id": "deny", "label": "Recusar"}],
                    "timeout_seconds": 120,
                },
            })
        except RuntimeError:
            return "approval_unavailable"
        check()
        selection = json.loads(result["contentItems"][0]["text"]).get("selected")
        if selection is None:
            return "approval_unavailable"
        return "approved" if selection.get("id") == "allow" else "approval_denied"

    def _await_approval(self, grant, execution, identifier, portal, check) -> str:
        request = LoginRequest(secrets.token_urlsafe(18), grant, execution, identifier, portal["label"],
                               time.monotonic() + 120)
        with self.changed:
            if grant.lane in self.pending:
                raise BrowserError("login_pending", 409)
            self.pending[grant.lane] = request
        try:
            while True:
                check()
                with self.changed:
                    remaining = request.expires - time.monotonic()
                    if remaining <= 0:
                        return "approval_expired"
                    if request.response is not None:
                        return "approved" if request.response else "approval_denied"
                    self.changed.wait(min(0.4, remaining))
        finally:
            with self.changed:
                self.pending.pop(grant.lane, None)

    def _audit(self, owner=None, project=None, portal=None, decision=None, result=None):
        gateway = self.gateway
        with gateway.database_lock, gateway.database:
            gateway.database.execute("""CREATE TABLE IF NOT EXISTS browser_login_audit(
                owner TEXT NOT NULL, project TEXT, portal TEXT NOT NULL, created REAL NOT NULL,
                decision TEXT NOT NULL, result TEXT NOT NULL)""")
            if portal is None:
                return [dict(zip(("project_name", "portal", "created", "decision", "result"), row)) for row in
                        gateway.database.execute("""SELECT p.name,a.portal,a.created,a.decision,a.result FROM browser_login_audit a
                            LEFT JOIN web_projects p ON p.id=a.project AND p.owner=a.owner
                            WHERE a.owner IN (?, '') ORDER BY a.rowid DESC LIMIT 100""", (owner,))]
            gateway.database.execute("INSERT INTO browser_login_audit VALUES(?,?,?,?,?,?)",
                                     (owner, project, portal, time.time(), decision, result))

    def user_state(self, owner: str, conversation: str) -> dict:
        try:
            grant, _ = self._effective(conversation, owner)
        except BrowserError as error:
            if error.code == "browser_disabled":
                return {"enabled": False}
            raise
        enabled = diagnostics(self.root)["ready"]
        with self.changed:
            state = {"enabled": enabled, "approval": self._pending(grant)}
        if enabled and self.runtime.started():
            try:
                state["activity"] = self.runtime.submit(self.runtime.user_activity, grant.lane, timeout=0.5)
            except BrowserError:
                pass
        return state

    def _pending(self, grant: BrowserContext):
        pending = self.pending.get(grant.lane)
        if pending and pending.response is None and pending.expires > time.monotonic():
            return {"id": pending.identifier, "portal": pending.label,
                    "expires_in": round(pending.expires - time.monotonic())}
        return None

    def user_action(self, owner: str, conversation: str, fields: dict):
        grant, _ = self._effective(conversation, owner)
        action = fields.get("action")
        if action == "approve":
            if fields.keys() != {"action", "id", "allow"} or type(fields["allow"]) is not bool:
                raise BrowserError("invalid_request")
            with self.changed:
                pending = self.pending.get(grant.lane)
                if (pending is None or pending.identifier != fields["id"] or pending.response is not None
                        or pending.expires <= time.monotonic()):
                    raise BrowserError("approval_expired", 409)
                pending.response = fields["allow"]
                self.changed.notify_all()
            return {"status": "approved" if fields["allow"] else "approval_denied"}

        def check():
            if self._effective(conversation, owner)[0] != grant:
                raise BrowserError("browser_revoked", 403)

        validate_view(fields)
        if not self.runtime.started():
            return {"status": "browser_not_open"}
        return self.runtime.submit(self.runtime.viewer, grant.lane, action, fields, check, timeout=6)

    def settings(self, owner: str) -> dict:
        from ..configuration import McpConfiguration

        configured = self.configuration.load()
        try:
            keepass = bool(McpConfiguration(self.root).credentials()["profiles"])
        except (OSError, RuntimeError, ValueError):
            keepass = False
        with self.changed:
            preparation = dict(self.preparation) if self.preparation else None
        return {
            "configuration": configured,
            "diagnostics": diagnostics(self.root) | {"keepass": keepass, "app_server": self.port is not None},
            "preparation": preparation, "audit": self._audit(owner),
        }

    def save(self, configuration: dict, allow_vault: bool):
        with self.changed:
            current = self.configuration.load()
            checked = normalize(configuration)
            if checked["revision"] != current["revision"]:
                raise BrowserError("revision_conflict", 409)
            if checked["enabled"] and not current["enabled"]:
                if self.port is None:
                    raise BrowserError("browser_app_server_required", 409)
                if not diagnostics(self.root)["ready"]:
                    raise BrowserError("browser_preparation_required", 409)
                if self.preparation and self.preparation["status"] == "running":
                    raise BrowserError("browser_preparation_running", 409)
            previous = current["portals"]
            changed = [portal for key, portal in checked["portals"].items() if portal != previous.get(key)]
            if changed and not allow_vault:
                raise BrowserError("vault_unlock_required", 403)
            for portal in changed:
                self._validate_vault(portal)
            saved = self.configuration.save(checked, current)
            self.tokens.clear()
            self.channels.clear()
            self.drafts.clear()
            self.changed.notify_all()
            self.runtime.retire(self.runtime.invalidate)
        return {"revision": saved["revision"]}

    def _validate_vault(self, portal):
        from ..credentials.vault_browser import VaultBrowser

        vault = VaultBrowser(self.root)
        revision = vault_catalog_revision(self.root)
        login = portal["login"]
        try:
            fields = vault.credential_fields(login["profile"], revision=revision, entry_id=login["entry"])
            if not {"username", "password"} <= fields:
                raise BrowserError("invalid_credential")
            if any("totp" in step["fields"] for step in portal["steps"]):
                otp = portal["totp"] or login
                if otp != login:
                    fields = vault.credential_fields(otp["profile"], revision=revision, entry_id=otp["entry"])
                if "totp" not in fields:
                    raise BrowserError("invalid_credential")
        except CredentialError:
            raise BrowserError("credential_unavailable", 409) from None

    def admin(self, owner: str, fields: dict, *, vault_access: bool):
        action = fields.get("action")
        if action in ("prepare", "check_browser") and fields.keys() == {"action"}:
            return self._prepare(action)
        if action == "save" and fields.keys() == {"action", "configuration"} and isinstance(fields["configuration"], dict):
            return self.save(fields["configuration"], vault_access)
        if action == "vault_catalog" and fields.keys() <= {"action", "profile"}:
            if not vault_access:
                raise BrowserError("vault_unlock_required", 403)
            return self._vault_catalog(fields.get("profile"))
        if action == "test" and fields.keys() == {"action", "portal"}:
            return self._test(owner, fields["portal"])
        if action == "test_status" and fields.keys() == {"action", "id"}:
            with self.changed:
                job = self.jobs.get(owner)
                if job is None or job["id"] != fields["id"]:
                    raise BrowserError("not_found", 404)
                return dict(job)
        if action in ("preview", "preview_view"):
            return self._preview(owner, fields)
        raise BrowserError("invalid_request")

    def _prepare(self, action: str):
        available = diagnostics(self.root)
        if not available["windows"]:
            raise BrowserError("browser_requires_windows", 409)
        with self.changed:
            if self.preparation and self.preparation["status"] == "running":
                return dict(self.preparation)
            if action == "check_browser" and not available["ready"]:
                raise BrowserError("browser_preparation_required", 409)
            job = {"action": action, "status": "running", "phase": "starting"}
            self.preparation = job

        def announce(phase):
            with self.changed:
                job["phase"] = phase

        def prepare():
            error = None
            try:
                if action == "prepare":
                    self.runtime.dependencies.install(announce)
                announce("rendering")
                self.runtime.submit(self.runtime.check_rendering, timeout=35)
            except BrowserError as failure:
                error = failure.code
            except Exception:
                error = "browser_launch_failed"
            with self.changed:
                job.update(status="failed" if error else "done", error=error)

        threading.Thread(target=prepare, name="browser-preparation", daemon=True).start()
        return dict(job)

    def _vault_catalog(self, profile):
        from ..credentials.vault_browser import VaultBrowser
        from ..credentials.web import KeePassWebProfiles

        if profile is None:
            return KeePassWebProfiles(self.root).run("access_profiles", {})
        from .configuration import PROFILE
        if not isinstance(profile, str) or not PROFILE.fullmatch(profile):
            raise BrowserError("invalid_credential")
        try:
            result = VaultBrowser(self.root).catalog(profile, revision=vault_catalog_revision(self.root))
        except CredentialError:
            raise BrowserError("credential_unavailable", 409) from None
        return {"entries": result["entries"]}

    def _preview(self, owner: str, fields: dict):
        if not diagnostics(self.root)["ready"]:
            raise BrowserError("browser_unavailable", 503)
        revision = self.configuration.load()["revision"]
        identifier = fields.get("viewer")
        if not isinstance(identifier, str) or not _VIEWER.fullmatch(identifier):
            raise BrowserError("invalid_request")
        key = (owner, identifier)
        lane = f"setup:{owner}:{identifier}"

        def check():
            with self.changed:
                if key not in self.drafts or self.drafts[key]["revision"] != revision:
                    raise BrowserError("browser_revoked", 403)

        if fields["action"] == "preview" and fields.keys() == {"action", "viewer", "portal"}:
            portal = portal_definition(fields["portal"], draft=True)
            with self.changed:
                now = time.monotonic()
                self.drafts = {key: entry for key, entry in self.drafts.items() if entry["expires"] > now}
                if len(self.drafts) >= 24 and key not in self.drafts:
                    raise BrowserError("browser_capacity", 503)
                previous = self.drafts.get(key)
                if previous and previous["portal"] != portal:
                    raise BrowserError("preview_changed", 409)
                self.drafts[key] = {"expires": now + 300, "revision": revision, "portal": portal}
            if previous and self.runtime.started():
                result = self.runtime.submit(self.runtime.viewer, lane, "take", {"viewer": identifier}, check, timeout=6)
                if result["status"] != "browser_not_open":
                    return result
            self.runtime.submit(self.runtime.navigate, lane, ("preview", lane), portal, portal["url"], check, timeout=29)
            return self.runtime.submit(self.runtime.viewer, lane, "take", {"viewer": identifier}, check, timeout=6)
        if fields["action"] != "preview_view" or not isinstance(fields.get("operation"), dict):
            raise BrowserError("invalid_request")
        operation = fields["operation"] | {"viewer": identifier}
        validate_view(operation, preview=True)
        check()
        with self.changed:
            if key in self.drafts:
                self.drafts[key]["expires"] = time.monotonic() + 300
        result = self.runtime.submit(self.runtime.viewer, lane, operation["action"], operation, check, timeout=6)
        return result

    def _test(self, owner: str, identifier: str):
        if not diagnostics(self.root)["ready"]:
            raise BrowserError("browser_unavailable", 503)
        configured = self.configuration.load()
        portal = configured["portals"].get(identifier) if isinstance(identifier, str) else None
        if not portal:
            raise BrowserError("not_found", 404)
        with self.changed:
            if self.jobs.get(owner, {}).get("status") == "running":
                raise BrowserError("browser_busy", 409)
            job = {"id": secrets.token_urlsafe(18), "status": "running"}
            self.jobs[owner] = job

        def check():
            if self.configuration.load()["revision"] != configured["revision"] or self.gateway.stop_event.is_set():
                raise BrowserError("browser_revoked", 403)

        def run():
            lane = f"test:{owner}:{job['id']}"
            result = {"status": "intervention_required", "reason": "browser_unavailable"}
            try:
                result = self.runtime.submit(self.runtime.login, lane, ("test", lane), portal, check, timeout=58)
            except Exception:
                pass
            finally:
                if self.runtime.started():
                    try:
                        self.runtime.submit(self.runtime.release_lane, lane, timeout=8)
                    except Exception:
                        pass
                with self.changed:
                    job.update(result)
                self._audit(owner, None, identifier, "test", result.get("reason", result["status"]))

        threading.Thread(target=run, name="browser-login-test", daemon=True).start()
        return dict(job)


def validate_view(value: dict, *, preview: bool = False):
    action = value.get("action")
    viewer = value.get("viewer")
    if not isinstance(viewer, str) or not _VIEWER.fullmatch(viewer):
        raise BrowserError("invalid_request")
    fields = value.keys() - {"action", "viewer"}
    if action in ("close", "take", "release") and not fields:
        return
    if action == "frame":
        extra = fields - {"after"}
        after = value.get("after", 0)
        if (not extra or not preview and extra == {"navigation"} and value["navigation"] is True) and type(after) is int and after >= 0:
            return
    if action == "navigate" and not preview:
        command = value.get("command")
        if command in ("back", "forward", "reload", "stop") and fields == {"command"}:
            return
        if command == "go" and fields == {"command", "url"}:
            origin(value["url"])
            return
        if command == "history" and fields == {"command", "entry"} and type(value["entry"]) is int and value["entry"] >= 0:
            return
    if action == "find" and not preview:
        if fields == {"command"} and value["command"] in ("next", "previous", "clear"):
            return
        if fields == {"query"} and isinstance(value["query"], str) and 0 < len(value["query"]) <= 256:
            return
    if action == "pick" and preview and fields == {"x", "y"}:
        if all(type(value[key]) in (int, float) and 0 <= value[key] <= 1 for key in ("x", "y")):
            return
    if action == "input":
        kind = value.get("kind")
        if kind == "click" and fields == {"kind", "x", "y"}:
            if all(type(value[key]) in (int, float) and 0 <= value[key] <= 1 for key in ("x", "y")):
                return
        if kind == "wheel" and fields in ({"kind", "dx", "dy"}, {"kind", "dx", "dy", "x", "y"}):
            if all(type(value[key]) is int and -1200 <= value[key] <= 1200 for key in ("dx", "dy")):
                if "x" not in fields or all(type(value[key]) in (int, float) and 0 <= value[key] <= 1 for key in ("x", "y")):
                    return
        if kind == "text" and fields == {"kind", "text"} and isinstance(value["text"], str) and len(value["text"]) <= 1000:
            return
        if kind == "key" and fields == {"kind", "key"} and isinstance(value["key"], str):
            if re.fullmatch(r"(?:[\x20-\x7e]|Enter|Tab|Shift\+Tab|Backspace|Delete|Escape|Arrow(?:Up|Down|Left|Right)|Home|End|PageUp|PageDown)", value["key"]):
                return
    raise BrowserError("invalid_request")
