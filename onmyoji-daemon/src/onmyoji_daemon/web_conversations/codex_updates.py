"""Planeja e acompanha a atualização autenticada do Codex configurado."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
import secrets
import threading
import time

from .. import codex_external_package as external_packages
from ..codex_capabilities import executable_digest
from ..codex_cli_configuration import (
    CodexCliConfigurationError, CodexExecutable, cli_model_catalog, compatible_defaults, compatible_service_tier, probe_executable,
)
from ..codex_execution import CodexMaintenanceError
from ..codex_external_update import ExternalCodexUpdater, external_codex_updater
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
    binary: CodexExecutable | None
    digest: str
    release: CodexRelease
    updater: ExternalCodexUpdater | None
    package: external_packages.ExternalCodexPackage | None
    managed_install: bool = False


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
        self.original_path = ""

    def _cancelled(self):
        return self.stop.is_set() or self.configuration.gateway.stop_event.is_set()

    def active(self):
        """Retorna a operação em andamento e o executável considerado no plano."""
        with self.lock:
            if self.job.get("state") == "running":
                return dict(self.job), self.original_version, self.original_path
            return None, "", ""

    def status(self, job):
        with self.lock:
            if self.job.get("job") != job:
                raise CodexCliConfigurationError("update_job_missing", "A atualização informada não está disponível. Consulte a versão configurada.")
            status = 202 if self.job["state"] == "running" else 200
            return status, dict(self.job)

    def prepare(self, data, revision, *, managed_install=False):
        self.plan = None
        root = self.configuration.root
        active = str(data["executable"])
        try:
            binary = probe_executable(root, active, active=active)
        except CodexCliConfigurationError:
            if not managed_install:
                raise
            binary = None
        path = Path(binary["path"]) if binary else None
        managed = path in managed_codex_executables(root)
        updater = package = None
        result = {"current_path": active, "current_version": binary["version"] if binary else "",
                  "can_update": False}
        if not managed and not managed_install:
            updater = external_codex_updater(active, path, "latest")
            if updater is None:
                package = external_packages.external_codex_package(path, binary["version"])
                if package is None:
                    return {**result, "message": "A instalação configurada não oferece um método de atualização pelo painel. "
                                                "Use o instalador original para atualizá-la."}
        try:
            release = (external_packages.latest_external_codex_release(package, self._cancelled) if package is not None
                       else latest_codex_release(self._cancelled))
        except CodexInstallError as error:
            raise CodexCliConfigurationError(error.code, str(error)) from error
        if updater is not None:
            updater = external_codex_updater(active, path, release.version)
            if updater is None:
                raise CodexCliConfigurationError("update_plan_expired", "A instalação do Codex mudou. Consulte a atualização novamente.")
        target = str(managed_codex_release_executable(root, release)) if managed or managed_install else active
        if updater is not None:
            target = updater.executable
        result.update(target_version=release.version, target_path=target)
        if not managed_install and _version_order(release.version) <= _version_order(binary["version"]):
            return {**result, "message": "A instalação já está na versão estável disponível ou em uma versão mais recente."}
        digest = executable_digest(binary["path"]) if binary else ""
        if binary and not digest:
            raise CodexCliConfigurationError("invalid_executable", "Não foi possível identificar o executável antes da atualização.")
        plan = _Plan(secrets.token_urlsafe(24), time.monotonic() + _PLAN_TTL, revision, binary, digest, release, updater, package, managed_install)
        self.plan = plan
        return {**result, "id": plan.id, "can_update": True, "managed_install": managed_install,
                "message": "A cópia gerenciada será instalada e selecionada para esta instância. A instalação externa será preservada." if managed_install else ""}

    def start(self, data, revision, identifier):
        plan = self.plan
        if plan is None or plan.id != identifier or plan.revision != revision or time.monotonic() >= plan.expires:
            raise CodexCliConfigurationError("update_plan_expired", "Consulte a atualização novamente antes de confirmar.")
        self.plan = None
        with self.lock:
            self.job = {"ok": True, "job": secrets.token_urlsafe(24), "state": "running",
                        "message": "Preparando a atualização do Codex CLI…"}
            self.original_version = plan.binary["version"] if plan.binary else ""
            self.original_path = plan.binary["path"] if plan.binary else ""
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
        if plan.binary is None:
            return
        active = str(data["executable"])
        binary = probe_executable(configuration.root, active, active=active)
        if binary != plan.binary or executable_digest(binary["path"]) != plan.digest:
            raise CodexCliConfigurationError("update_plan_expired", "O executável em uso mudou. Consulte a atualização novamente.")
        if plan.updater is not None and external_codex_updater(active, Path(binary["path"]), plan.release.version) != plan.updater:
            raise CodexCliConfigurationError("update_plan_expired", "O instalador do Codex mudou. Consulte a atualização novamente.")
        if plan.package is not None and external_packages.external_codex_package(Path(binary["path"]), binary["version"]) != plan.package:
            raise CodexCliConfigurationError("update_plan_expired", "O pacote em uso mudou. Consulte a atualização novamente.")

    def _activate(self, data, plan, target):
        configuration = self.configuration
        candidate = probe_executable(configuration.root, target, active=target)
        if not plan.managed_install and _version_order(candidate["version"]) <= _version_order(plan.binary["version"]):
            raise CodexCliConfigurationError("update_not_applied", f"O executável configurado não avançou de versão. Versão identificada: {candidate['version']}.")
        if candidate["version"] != plan.release.version:
            raise CodexCliConfigurationError("invalid_executable", "O executável instalado diverge da versão confirmada.")
        self._report("Validando o catálogo e a configuração do Codex CLI…")
        catalog_error = ""
        try:
            models = cli_model_catalog(configuration.root, candidate)
        except CodexCliConfigurationError as error:
            if not plan.managed_install:
                raise
            models, catalog_error = [], str(error)
        if self._cancelled():
            raise CodexCliConfigurationError("update_interrupted", "A atualização do Codex CLI foi interrompida.")
        model, effort = (compatible_defaults(models, str(data["model"]), str(data["model_reasoning_effort"]))
                         if models else (str(data["model"]), str(data["model_reasoning_effort"])))
        speed = compatible_service_tier(models, model, str(data.get("service_tier", ""))) if models else str(data.get("service_tier", ""))
        updated = {**data, "executable": target, "model": model, "model_reasoning_effort": effort, "service_tier": speed}
        revision = configuration._save(data, updated, plan.revision)
        return configuration._settings(updated, revision, candidate["version"], models,
                                       resolved_executable=candidate["path"], catalog_error=catalog_error)["settings"]

    def _update(self, data, plan):
        configuration = self.configuration
        configuration.stop_discovery(self._cancelled)
        self._confirm_source(data, plan)
        target = str(data["executable"])
        staging = nullcontext()
        if plan.package is not None:
            staging = external_packages.prepare_external_codex_package(
                configuration.root, plan.package, plan.release,
                lambda status: self._report(status["message"]), self._cancelled,
            )
        elif plan.updater is not None:
            target = plan.updater.executable
        else:
            target = str(install_codex(configuration.root, lambda status: self._report(status["message"]),
                                       self._cancelled, release=plan.release))

        with staging as prepared:
            self._report("Aguardando o Codex concluir as operações em andamento…")
            with configuration.gateway.codex_binary_maintenance(self._cancelled, timeout=_DRAIN_TIMEOUT):
                self._confirm_source(data, plan)
                if prepared is not None:
                    self._report("Publicando a versão no local da instalação…")
                    with prepared.replace():
                        return self._activate(data, plan, target)
                if plan.updater is not None:
                    self._report("Executando a atualização da instalação externa…")
                    plan.updater.run(configuration.root, self._cancelled)
                return self._activate(data, plan, target)

    def _run(self, data, plan):
        state, message, details = "failed", "Não foi possível concluir a atualização do Codex CLI.", {}
        try:
            settings = self._update(data, plan)
            state, message = "succeeded", f"Codex CLI {'instalado' if plan.managed_install else 'atualizado'} para {settings['version']}."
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
