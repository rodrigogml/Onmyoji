"""Acompanha as operações do Codex durante uma sessão do instalador web."""
from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .setup_initial import InitialSetupError, initial_installation_lock


ACTIVE = {"running", "awaiting_authorization"}
CANCEL_MESSAGE = "Cancelando a operação…"
MAX_JOB_SECONDS = 900
CANCEL_GRACE_SECONDS = 12


def session_directory(root: Path) -> Path:
    """Usa a sessão criada pelo lançador, fora do diretório público do PHP."""
    stop = Path(os.environ.get("ONMYOJI_SETUP_STOP_FILE") or ".")
    base = root / "tmp" / "web-ui"
    directory = stop.parent
    if (stop.name != "stop" or not stop.is_absolute() or directory.parent != base
        or directory.resolve() != directory or not directory.name.startswith("setup-")
        or not directory.is_dir()):
        raise InitialSetupError("setup_unavailable", "Reabra a sessão do assistente web.")
    return directory


def read_record(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write_record(path: Path, data: dict[str, str]) -> None:
    """Publica um registro completo mesmo durante a leitura em outro processo."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        json.dump(data, file, ensure_ascii=False)
    staging = Path(file.name)
    try:
        for attempt in range(5):
            try:
                staging.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    finally:
        staging.unlink(missing_ok=True)


def current_job(directory: Path) -> dict[str, str]:
    return read_record(directory / "codex-job.json")


def cancelled(directory: Path, job: dict[str, str]) -> bool:
    return read_record(directory / "codex-cancel.json").get("id") == job["id"]


def public_job(directory: Path) -> dict[str, str] | None:
    job = current_job(directory)
    if not job:
        return None
    status = read_record(directory / "codex-status.json")
    if status.get("id") != job["id"]:
        status = {"status": "running", "message": "Preparando a operação do Codex…"}
    result = {"kind": job["kind"], "status": status["status"], "message": status["message"]}
    if result["status"] in ACTIVE and cancelled(directory, job):
        return {**result, "status": "running", "message": CANCEL_MESSAGE}
    if result["status"] == "awaiting_authorization":
        result.update(url=status["url"], code=status["code"])
    return result


def publish(directory: Path, job: dict[str, str], status: str, message: str, **challenge: str) -> None:
    record = {"id": job["id"], "status": status, "message": message}
    if status == "awaiting_authorization":
        record.update(url=challenge["url"], code=challenge["code"])
    write_record(directory / "codex-status.json", record)


def enqueue(root: Path, directory: Path, kind: str, revision: str, codex_id: str = "") -> dict[str, str]:
    with initial_installation_lock(root, filename="setup-codex-queue.lock"):
        previous = public_job(directory)
        if previous and previous["status"] in ACTIVE:
            raise InitialSetupError("codex_job_busy", "Aguarde ou cancele a operação do Codex que está em andamento.")
        write_record(directory / "codex-job.json", {
            "id": secrets.token_hex(16), "kind": kind, "revision": revision, "codex_id": codex_id,
        })
    return {"kind": kind, "status": "running", "message": "Preparando a operação do Codex…"}


def request_cancel(directory: Path) -> dict[str, str] | None:
    job = current_job(directory)
    status = public_job(directory)
    if status and status["status"] in ACTIVE:
        cancel_job(directory, job)
    return public_job(directory)


def cancel_job(directory: Path, job: dict[str, str]) -> None:
    write_record(directory / "codex-cancel.json", {"id": job["id"]})


def kill_worker(process: subprocess.Popen) -> None:
    """Encerra o worker e seus subprocessos após o prazo de cancelamento."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                           timeout=3, check=False, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class CodexJobSupervisor:
    """Mantém o trabalho do Codex atrelado à vida do servidor local."""

    def __init__(self, root: Path, directory: Path, environment: dict[str, str]) -> None:
        self.root = root
        self.directory = directory
        self.environment = {
            key: value for key, value in environment.items()
            if key not in {"ONMYOJI_SETUP_PASSWORD", "ONMYOJI_SETUP_HEALTH_TOKEN"}
        }
        self.process: subprocess.Popen | None = None
        self.active: dict[str, str] = {}
        self.deadline = 0.0
        self.cancel_deadline: float | None = None

    def tick(self) -> None:
        job = current_job(self.directory)
        process = self.process
        if process is not None:
            if process.poll() is None:
                self.check_deadline()
                return
            self.process = None
            if job.get("id") == self.active["id"]:
                status = public_job(self.directory)
                if status and status["status"] in ACTIVE:
                    self.finish_interrupted()
                return

        status = public_job(self.directory)
        if not status or status["status"] not in ACTIVE:
            return
        if cancelled(self.directory, job):
            publish(self.directory, job, "cancelled", "Operação cancelada.")
            return
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-B", str(self.root / "setupInitial.py"), "_job_worker", job["id"]],
                cwd=self.root, env=self.environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}),
            )
        except OSError:
            publish(self.directory, job, "failed", "Não foi possível iniciar a operação. Tente novamente.")
            return
        self.active = job
        self.deadline = time.monotonic() + MAX_JOB_SECONDS
        self.cancel_deadline = None

    def check_deadline(self) -> None:
        now = time.monotonic()
        if self.cancel_deadline is None:
            if now < self.deadline and not cancelled(self.directory, self.active):
                return
            if now >= self.deadline:
                cancel_job(self.directory, self.active)
            self.cancel_deadline = now + CANCEL_GRACE_SECONDS
        if now >= self.cancel_deadline and self.process is not None:
            kill_worker(self.process)

    def finish_interrupted(self) -> None:
        was_cancelled = cancelled(self.directory, self.active)
        publish(
            self.directory, self.active, "cancelled" if was_cancelled else "failed",
            "Operação cancelada." if was_cancelled else "A operação foi interrompida. Tente novamente.",
        )

    def close(self) -> None:
        """Pede cancelamento ao encerrar a sessão e limita a espera pelo processo."""
        if self.process is None or self.process.poll() is not None:
            return
        try:
            cancel_job(self.directory, self.active)
            self.process.wait(timeout=CANCEL_GRACE_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            kill_worker(self.process)
            self.process.wait(timeout=5)
