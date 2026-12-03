"""Planeja e acompanha a atualização autenticada do Codex configurado."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import secrets
import threading
import time

from ..codex_capabilities import executable_digest
from ..codex_cli_configuration import (
    CodexCliConfigurationError, CodexExecutable, cli_model_catalog, compatible_defaults, probe_executable,
)
from ..codex_execution import CodexMaintenanceError
from ..codex_external_update import CONFIGURATION, ExternalCodexUpdater, external_codex_updater
from ..setup_codex_install import (
    CodexInstallError, CodexRelease, install_codex, latest_codex_release, managed_codex_executables,
    managed_codex_release_executable,
)


_PLAN_TTL = 300
_DRAIN_TIMEOUT = 900


def _version_order(version):
    core, separator, suffix = version.split("+", 1)[0].partition("-")
    prerelease = tuple((0, int(part)) if part.isdecimal() else (1, part) for part in suffix.split("."))
    return tuple(map(int, core.split("."))), not separator, prerelease


@dataclass(frozen=True)
class _Plan:
    id: str
    expires: float
    revision: str
    binary: CodexExecutable
    digest: str
    release: CodexRelease | None
    updater: ExternalCodexUpdater | None


class WebCodexUpdates:
    """Mantém uma operação por Gateway e associa a confirmação à instalação ativa."""

    def __init__(self, configuration, invalidate):
        self.configuration = configuration
        self.invalidate = invalidate
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.plan = None
        self.job = {}
        self.worker = None
        self.original_version = ""

    def _cancelled(self):
        return self.stop.is_set() or self.configuration.gateway.stop_event.is_set()

    def active(self):
        """Retorna a operação em andamento e a versão considerada no plano."""
        with self.lock:
            return (dict(self.job), self.original_version) if self.job.get("state") == "running" else (None, "")

    def status(self, job):
        with self.lock:
            if self.job.get("job") != job:
                raise CodexCliConfigurationError("update_job_missing", "A atualização informada não está disponível. Consulte a versão configurada.")
            status = 202 if self.job["state"] == "running" else 200
            return status, dict(self.job)

    def prepare(self, data, revision):
        self.plan = None
        root = self.configuration.root
        active = str(data["executable"])
        binary = probe_executable(root, active, active=active)
        path = Path(binary["path"])
        release = updater = None
        result = {"current_path": str(path), "current_version": binary["version"], "can_update": False}
        if path in managed_codex_executables(root):
            try:
                release = latest_codex_release(self._cancelled)
            except CodexInstallError as error:
                raise CodexCliConfigurationError(error.code, str(error)) from error
            result.update(target_version=release.version, target_path=str(managed_codex_release_executable(root, release)))
            if _version_order(release.version) <= _version_order(binary["version"]):
                return {**result, "message": "A instalação gerenciada já está atualizada."}
        else:
            updater = external_codex_updater(root, path)
            if updater is None:
                return {**result, "message": f"Autorize o atualizador desta instalação em {CONFIGURATION.as_posix()}."}
            result.update(target_path=updater.executable, message="O procedimento desta instalação determina a versão disponível.")
        digest = executable_digest(binary["path"])
        if not digest:
            raise CodexCliConfigurationError("invalid_executable", "Não foi possível identificar o executável antes da atualização.")
        plan = _Plan(secrets.token_urlsafe(24), time.monotonic() + _PLAN_TTL, revision, binary, digest, release, updater)
        self.plan = plan
        return {**result, "id": plan.id, "can_update": True}

    def start(self, data, revision, identifier):
        plan = self.plan
        if plan is None or plan.id != identifier or plan.revision != revision or time.monotonic() >= plan.expires:
            raise CodexCliConfigurationError("update_plan_expired", "Consulte a atualização novamente antes de confirmar.")
        self.plan = None
        with self.lock:
            self.job = {"ok": True, "job": secrets.token_urlsafe(24), "state": "running",
                        "message": "Preparando a atualização do Codex CLI…"}
            self.original_version = plan.binary["version"]
            self.worker = threading.Thread(target=self._run, args=(data, plan), daemon=True, name="web-codex-update")
            self.worker.start()
            return dict(self.job)

    def _report(self, message):
        with self.lock:
            self.job["message"] = message

    def _confirm_source(self, data, plan):
        if self._cancelled():
            raise CodexCliConfigurationError("update_interrupted", "A atualização do Codex CLI foi interrompida.")
        configuration = self.configuration
        _, revision = configuration._configuration()
        configuration._check_revision(revision, plan.revision)
        active = str(data["executable"])
        binary = probe_executable(configuration.root, active, active=active)
        if binary != plan.binary or executable_digest(binary["path"]) != plan.digest:
            raise CodexCliConfigurationError("update_plan_expired", "O executável em uso mudou. Consulte a atualização novamente.")
        if plan.updater is not None and external_codex_updater(configuration.root, Path(binary["path"])) != plan.updater:
            raise CodexCliConfigurationError("update_plan_expired", "O procedimento externo mudou. Consulte a atualização novamente.")

    def _activate(self, data, plan, target):
        configuration = self.configuration
        candidate = probe_executable(configuration.root, target, active=target)
        if _version_order(candidate["version"]) <= _version_order(plan.binary["version"]):
            raise CodexCliConfigurationError("update_not_applied", f"O executável configurado não avançou de versão. Versão identificada: {candidate['version']}.")
        if plan.release is not None and candidate["version"] != plan.release.version:
            raise CodexCliConfigurationError("invalid_executable", "O executável instalado diverge da versão confirmada.")
        self._report("Validando o catálogo e a configuração do Codex CLI…")
        models = cli_model_catalog(configuration.root, candidate)
        if self._cancelled():
            raise CodexCliConfigurationError("update_interrupted", "A atualização do Codex CLI foi interrompida.")
        model, effort = compatible_defaults(models, str(data["model"]), str(data["model_reasoning_effort"]))
        updated = {**data, "executable": target, "model": model, "model_reasoning_effort": effort}
        revision = configuration._save(data, updated, plan.revision)
        return configuration._settings(updated, revision, candidate["version"], models)["settings"]

    def _update(self, data, plan):
        configuration = self.configuration
        configuration.stop_discovery(self._cancelled)
        self._confirm_source(data, plan)
        if plan.release is not None:
            target = str(install_codex(configuration.root, lambda status: self._report(status["message"]),
                                       self._cancelled, release=plan.release))
        else:
            target = plan.updater.executable

        self._report("Aguardando o Codex concluir as operações em andamento…")
        with configuration.gateway.codex_binary_maintenance(self._cancelled, timeout=_DRAIN_TIMEOUT):
            self._confirm_source(data, plan)
            if plan.updater is not None:
                self._report("Executando a atualização da instalação externa…")
                plan.updater.run(configuration.root, self._cancelled)
            return self._activate(data, plan, target)

    def _run(self, data, plan):
        state, message, details = "failed", "Não foi possível concluir a atualização do Codex CLI.", {}
        try:
            settings = self._update(data, plan)
            state, message = "succeeded", f"Codex CLI atualizado para {settings['version']}."
            details = {"settings": settings}
        except (CodexCliConfigurationError, CodexInstallError, CodexMaintenanceError) as error:
            message = str(error)
        except Exception:
            configuration = self.configuration
            configuration.gateway._diagnostic("app_server.update_failed", reason="unexpected_error")
        finally:
            self.invalidate()
            with self.lock:
                self.job.update(state=state, message=message, **details)

    def close(self):
        self.stop.set()
        if self.worker is not None:
            self.worker.join(timeout=6)
