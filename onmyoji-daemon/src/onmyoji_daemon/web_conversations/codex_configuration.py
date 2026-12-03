"""Administração autenticada do executável e dos padrões do Codex pelo painel."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import re
import secrets
import threading
import time
import tomllib

from ..codex_cli_configuration import (
    CodexCliConfigurationError,
    cli_model_catalog,
    compatible_defaults,
    discover_executables,
    probe_executable,
)
from ..setup_initial import config_path, load_system, save_system, system_path
from ..telegram_process import ProcessRecoveryError, authorize_executable_switch
from .codex_updates import WebCodexUpdates


_DISCOVERY_TTL = 600
_ACTIONS = {
    "discover": frozenset(),
    "validate": frozenset({"path"}),
    "save_executable": frozenset({"path", "version"}),
    "save_defaults": frozenset({"model", "reasoning_effort"}),
    "update_plan": frozenset(),
    "update_start": frozenset({"plan"}),
    "update_status": frozenset({"job"}),
}


class WebCodexConfiguration:
    """Publica opções do CLI e serializa mudanças da configuração da instância.

    Apenas caminhos encontrados pelo inventário local podem ser selecionados.
    A pesquisa roda fora da requisição para liberar o servidor PHP no Windows.
    """

    def __init__(self, gateway, invalidate=lambda: None):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.discovery_lock = threading.Lock()
        self.discovery_job = ""
        self.discovery_running = False
        self.discovery_expires = 0.0
        self.candidates = {}
        self.discovery_error = None
        self.discovery_stop = threading.Event()
        self.discovery_done = threading.Event()
        self.discovery_done.set()
        self.updates = WebCodexUpdates(self, invalidate)

    @property
    def root(self):
        return self.gateway.settings.root.resolve()

    def _configuration(self):
        system = system_path(self.root)
        codex = config_path(self.root)
        try:
            if system.resolve() != system or codex.resolve() != codex:
                raise ValueError
            raw = system.read_bytes() if system.exists() else b""
            document = tomllib.loads(raw.decode("utf-8"))
            schema = document.get("schema_version", 1)
            if type(schema) is not int or schema not in (1, 2):
                raise ValueError
            if not isinstance(document.get("codex", {}), dict):
                raise ValueError
            data = load_system(self.root)
            if (system.read_bytes() if system.exists() else b"") != raw:
                raise CodexCliConfigurationError("revision_conflict", "A configuração mudou. Atualize o painel e tente novamente.")
        except (OSError, ValueError) as error:
            raise CodexCliConfigurationError("configuration_unavailable", "Não foi possível ler a configuração local do Codex.") from error
        return data, hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _check_revision(actual, submitted):
        if actual != submitted:
            raise CodexCliConfigurationError("revision_conflict", "A configuração mudou. Atualize o painel e tente novamente.")

    @staticmethod
    def _settings(data, revision, version, models, **errors):
        default_model, _ = compatible_defaults(models, "", "") if models else ("", "")
        return {"ok": True, "settings": {
            "revision": revision, "executable": data["executable"], "version": version,
            "model": data["model"], "reasoning_effort": data["model_reasoning_effort"],
            "models": models, "default_model": default_model, **errors,
        }}

    def public(self):
        """Expõe a instalação ativa mesmo se a consulta aos modelos falhar."""
        with self.lock:
            return self._public()

    def _public(self):
        data, revision = self._configuration()
        job, version, path = self.updates.active()
        if job is not None:
            return self._settings(data, revision, version, [], update_job=job, resolved_executable=path)
        executable = str(data["executable"])
        if not executable:
            return self._settings(data, revision, "", [])
        try:
            candidate = probe_executable(self.root, executable, active=executable)
        except CodexCliConfigurationError as error:
            return self._settings(data, revision, "", [], executable_error=str(error))
        try:
            models = cli_model_catalog(self.root, candidate)
        except CodexCliConfigurationError as error:
            return self._settings(data, revision, candidate["version"], [], catalog_error=str(error),
                                  resolved_executable=candidate["path"])
        return self._settings(data, revision, candidate["version"], models, resolved_executable=candidate["path"])

    def _discover(self, active):
        def found(candidate):
            with self.discovery_lock:
                self.candidates[candidate["path"]] = candidate["version"]

        error = None
        try:
            discover_executables(
                self.root, active,
                cancelled=lambda: self.discovery_stop.is_set() or self.gateway.stop_event.is_set(),
                on_found=found,
            )
        except (CodexCliConfigurationError, OSError, RuntimeError, ValueError):
            error = "Não foi possível procurar executáveis do Codex neste computador."
        finally:
            with self.discovery_lock:
                if self.discovery_stop.is_set():
                    self.discovery_job = ""
                    self.candidates.clear()
                self.discovery_error = error
                self.discovery_expires = time.monotonic() + _DISCOVERY_TTL
                self.discovery_running = False
                self.discovery_done.set()

    def _discovery(self, active, job):
        with self.discovery_lock:
            if job is not None:
                expired = not self.discovery_running and time.monotonic() >= self.discovery_expires
                if job != self.discovery_job or expired:
                    raise CodexCliConfigurationError("discovery_required", "Procure os executáveis novamente.")
                if self.discovery_error:
                    raise CodexCliConfigurationError("discovery_unavailable", self.discovery_error)
            elif not self.discovery_running:
                self.discovery_job = secrets.token_urlsafe(16)
                self.discovery_running = True
                self.candidates.clear()
                self.discovery_error = None
                self.discovery_stop.clear()
                self.discovery_done.clear()
                threading.Thread(target=self._discover, args=(active,), daemon=True, name="web-codex-discovery").start()
            candidates = [{"path": path, "version": version} for path, version in self.candidates.items()]
            result = {"ok": True, "candidates": candidates}
            if self.discovery_running:
                return 202, {**result, "job": self.discovery_job}
            return 200, result

    def stop_discovery(self, cancelled):
        """Libera arquivos sondados e descarta o inventário anterior à atualização."""
        with self.discovery_lock:
            self.discovery_stop.set()
            self.discovery_job = ""
            self.candidates.clear()
        deadline = time.monotonic() + 30
        while not self.discovery_done.wait(timeout=0.25):
            if cancelled() or time.monotonic() >= deadline:
                raise CodexCliConfigurationError("configuration_busy", "A pesquisa de executáveis ainda está encerrando.")

    def _candidate(self, active, path):
        with self.discovery_lock:
            expired = not self.discovery_running and time.monotonic() >= self.discovery_expires
            if path not in self.candidates or expired:
                raise CodexCliConfigurationError("discovery_required", "Procure e selecione um executável da lista.")
            version = self.candidates[path]
        candidate = probe_executable(self.root, path, active=active)
        if candidate["path"] != path or candidate["version"] != version:
            raise CodexCliConfigurationError("discovery_required", "O executável mudou. Procure os executáveis novamente.")
        return candidate

    @contextmanager
    def _prepare_switch(self, previous, executable):
        if previous == executable:
            yield
            return
        if getattr(self.gateway, "_login_session", None) is not None:
            raise CodexCliConfigurationError("configuration_busy", "Aguarde a autorização do Codex terminar.")
        client_lock = self.gateway._client_start_lock
        if not client_lock.acquire(blocking=False):
            raise CodexCliConfigurationError("configuration_busy", "Aguarde a operação atual do Codex terminar.")
        try:
            with authorize_executable_switch(self.gateway.store, self.root, previous, executable):
                yield
        except ProcessRecoveryError as error:
            raise CodexCliConfigurationError("configuration_unavailable", "Não foi possível preparar a troca do executável do Codex.") from error
        finally:
            client_lock.release()

    def _save(self, previous, data, revision):
        with self.gateway.store.lock:
            _, actual = self._configuration()
            self._check_revision(actual, revision)
            if data == previous:
                return actual
            with self._prepare_switch(str(previous["executable"]), str(data["executable"])):
                if any(data[key] != previous[key] for key in ("model", "model_reasoning_effort")):
                    settings = self.gateway.settings
                    self.gateway.store.capture_conversation_defaults(settings.model, settings.effort)
                saved, _ = save_system(self.root, data)
                if not saved:
                    raise CodexCliConfigurationError("configuration_unavailable", "Não foi possível salvar a configuração do Codex.")
            self.gateway.apply_codex_defaults(str(data["model"]), str(data["model_reasoning_effort"]))
            return self._configuration()[1]

    def execute(self, fields):
        """Valida o pedido e grava somente pares compatíveis com o CLI escolhido."""
        action, revision = fields.get("action"), fields.get("revision")
        if not isinstance(action, str) or action not in _ACTIONS:
            raise ValueError
        required = _ACTIONS[action] | {"action", "revision"}
        optional = {"job"} if action == "discover" else set()
        if not required <= fields.keys() or fields.keys() - required - optional:
            raise ValueError
        if any(not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value)
               for value in fields.values()) or re.fullmatch(r"[a-f0-9]{64}", revision) is None:
            raise ValueError
        if action == "update_status":
            return self.updates.status(fields["job"])

        if not self.lock.acquire(blocking=False):
            raise CodexCliConfigurationError("configuration_busy", "Aguarde a operação atual terminar.")
        try:
            if self.updates.active()[0] is not None:
                raise CodexCliConfigurationError("configuration_busy", "Aguarde a atualização do Codex terminar.")
            current, actual = self._configuration()
            self._check_revision(actual, revision)
            active = str(current["executable"])
            if action == "discover":
                return self._discovery(active, fields.get("job"))
            if action == "update_plan":
                return 200, {"ok": True, "plan": self.updates.prepare(current, revision)}
            if action == "update_start":
                return 202, self.updates.start(current, revision, fields["plan"])
            if action == "validate":
                return 200, {"ok": True, "candidate": self._candidate(active, fields["path"])}
            if action == "save_executable":
                candidate = self._candidate(active, fields["path"])
                if fields["version"] != candidate["version"]:
                    raise CodexCliConfigurationError("discovery_required", "A versão do executável mudou. Valide a seleção novamente.")
                models = cli_model_catalog(self.root, candidate)
                model, effort = compatible_defaults(models, str(current["model"]), str(current["model_reasoning_effort"]))
            else:
                candidate = probe_executable(self.root, active, active=active)
                models = cli_model_catalog(self.root, candidate)
                selected = fields["model"] or compatible_defaults(models, "", "")[0]
                model, effort = compatible_defaults(models, selected, fields["reasoning_effort"])
                if fields["model"] not in ("", model) or fields["reasoning_effort"] not in ("", effort):
                    raise CodexCliConfigurationError("invalid_execution_preferences", "Selecione um modelo e um esforço oferecidos pelo Codex.")
            data = {**current, "model": model, "model_reasoning_effort": effort}
            if action == "save_executable":
                data["executable"] = candidate["path"]
            revision = self._save(current, data, revision)
            return 200, self._settings(data, revision, candidate["version"], models, resolved_executable=candidate["path"])
        finally:
            self.lock.release()
