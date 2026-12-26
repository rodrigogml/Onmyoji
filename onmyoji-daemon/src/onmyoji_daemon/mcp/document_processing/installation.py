"""Preparo assíncrono do Python compartilhado pelas telas de manutenção e documentos."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from ... import python_components, runtime
from ...config_publication import write_instance_text
from ...state_layout import state_path
from ..configuration import profile_catalog_revision
from ..excel.component.process import FileLease
from ..excel.config import setup as excel
from ..excel.exception import ExcelExceptions
from ..ocr import runtime as ocr
from .contracts import DocumentError, require
from .paths import reject_links


COMPONENTS = {
    **{("python", key): label for key, label in python_components.OPERATIONS.items()},
    ("pdf", "base"): "PDF e OCR básico",
    ("ocr", "base"): "PDF e OCR básico",
    ("ocr", "cpu"): "PaddleOCR para CPU",
    ("ocr", "gpu"): "PaddleOCR para GPU",
    ("excel", "base"): "Excel",
}
MESSAGES = {
    "queued": "Aguardando o início da preparação.",
    "running": "Preparação em andamento. Você pode sair da tela e voltar mais tarde.",
    "success": "Preparação concluída. Execute o diagnóstico para conferir o ambiente.",
    "error": "Preparação interrompida. Confira o diagnóstico em Python e bibliotecas antes de repetir.",
}
STAGES = {**python_components.OPERATIONS, "models": "Download e validação dos modelos"}
ERRORS = {
    "changed": "O ambiente mudou. Atualize o diagnóstico antes de repetir a operação.",
    "permission": "A conta da instância não pode alterar esse Python. Confira as permissões ou escolha o ambiente isolado.",
    "busy": "Outra manutenção do sistema está em andamento. Aguarde a conclusão.",
    "failed": "A etapa falhou. Verifique o diagnóstico, o acesso à rede e as permissões antes de tentar novamente.",
}
START_TIMEOUT = 60


def available(namespace: str) -> bool:
    return namespace in {"pdf", "ocr", "python"} or (namespace == "excel" and os.name == "nt")


def _path(root: Path) -> Path:
    path = state_path(root, "mcp", "document-installation.json")
    reject_links(path)
    return path


def _lease(root: Path) -> FileLease:
    return FileLease(state_path(root, "mcp", "document-installation.lock"))


def _read(root: Path) -> dict | None:
    try:
        job = json.loads(_path(root).read_text(encoding="utf-8"))
        if (isinstance(job, dict) and all(isinstance(job.get(key), str) for key in
                ("id", "namespace", "tier", "status", "runtime"))
                and (job["namespace"], job["tier"]) in COMPONENTS and job["status"] in MESSAGES
                and isinstance(job.get("created"), (float, int))):
            return job
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return None


def _write(root: Path, job: dict, phase: str) -> None:
    job["status"] = phase
    write_instance_text(root, _path(root), json.dumps(job))


def _pending(job: dict) -> bool:
    return job["status"] == "queued" and 0 <= time.time() - job["created"] < START_TIMEOUT


def _public(job: dict, phase: str) -> dict:
    component = COMPONENTS[job["namespace"], job["tier"]]
    stage = STAGES.get(str(job.get("step")))
    message = MESSAGES[phase]
    if phase == "error":
        message = ERRORS.get(str(job.get("error")), message)
    if stage and stage != component and phase in {"running", "error"}:
        component += " · " + stage
    return {"id": job["id"], "namespace": job["namespace"], "status": phase,
            "message": f"{component} · {message}"}


def status(root: Path, *, current_runtime: str | None = None) -> dict | None:
    """Detecta partidas expiradas e processos interrompidos sem repetir uma instalação."""
    job = _read(root)
    if not job:
        return None
    if current_runtime is not None and job["runtime"] != current_runtime and job["status"] in {"success", "error"}:
        return None
    if job["status"] == "queued" and not _pending(job):
        return _public(job, "error")
    if job["status"] == "running":
        try:
            with _lease(root):
                # O processo pode ter acabado entre a primeira leitura e a reserva.
                job = _read(root) or job
                if job["status"] == "running":
                    return _public(job, "error")
        except ExcelExceptions:
            pass
    return _public(job, job["status"])


@contextmanager
def exclusive(root: Path):
    """Uma seleção de interpretador não pode atravessar uma preparação reservada ou ativa."""
    busy = "Outra preparação está em andamento. Acompanhe o resultado na aba Diagnóstico."
    try:
        with _lease(root):
            current = _read(root)
            require(not current or not _pending(current), "installation_busy", busy)
            yield
    except ExcelExceptions as error:
        raise DocumentError("installation_busy", busy) from error


def start(root: Path, namespace: str, tier: str, runtime_mode: str, *, expected_runtime: str | None = None) -> dict:
    """Reserva uma única preparação pela WebUI antes de liberar a requisição HTTP."""
    require(available(namespace) and (namespace, tier) in COMPONENTS,
            "unsupported_installation", "Preparação indisponível neste ambiente.")
    with exclusive(root):
        python = runtime.configuration(root)
        revision = profile_catalog_revision(python)
        require(python["mode"] == runtime_mode and (expected_runtime is None or expected_runtime == revision),
                "runtime_changed", ERRORS["changed"])
        job = {"id": uuid4().hex, "namespace": namespace, "tier": tier,
               "created": time.time(), "runtime": revision}
        _write(root, job, "queued")

    loader = ("import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
              "runpy.run_module('onmyoji_daemon.mcp.document_processing.installation', run_name='__main__')")
    try:
        subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", loader,
             str(Path(__file__).resolve().parents[3]), str(root.resolve()), job["id"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=root, start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        with _lease(root):
            if (_read(root) or {}).get("id") == job["id"]:
                _write(root, job, "error")
        raise DocumentError("installation_failed", "Não foi possível iniciar a preparação.") from error
    return _public(job, "queued")


def _prepare(root: Path, job: dict) -> None:
    def report(step):
        if step in STAGES and step != job.get("step"):
            job["step"] = step
            _write(root, job, "running")

    # A requisição que reservou o trabalho libera a trava do painel ao retornar.
    operation = FileLease(root / "tmp/web-ui/update/operation.lock")
    until = time.monotonic() + 10
    while True:
        try:
            operation.acquire()
            break
        except ExcelExceptions:
            if time.monotonic() >= until:
                raise
            time.sleep(0.1)
    try:
        namespace, tier = job["namespace"], job["tier"]
        if not available(namespace) or job["runtime"] != profile_catalog_revision(runtime.configuration(root)):
            raise DocumentError("runtime_changed", ERRORS["changed"])
        if namespace == "python":
            from ...python_environment import operation_allowed
            if not operation_allowed(root):
                raise PermissionError
            python_components.prepare(root, tier, report)
        elif namespace == "excel":
            excel.prepare_components(root)
        else:
            ocr.install_runtime(root, "base" if tier == "base" else "advanced", gpu=tier == "gpu")
    finally:
        operation.close()


def _run(root: Path, identifier: str) -> int:
    """Mantém a reserva até o fim e publica somente mensagens fixas, sem a saída do pip."""
    lease = _lease(root)
    # Um segundo envio pode estar lendo a reserva recém-criada quando o filho inicia.
    while True:
        try:
            lease.acquire()
            break
        except ExcelExceptions:
            current = _read(root)
            if not current or current["id"] != identifier or not _pending(current):
                return 1
            time.sleep(0.1)
    try:
        job = _read(root)
        if not job or job["id"] != identifier or not _pending(job):
            return 1
        _write(root, job, "running")
        try:
            _prepare(root, job)
        except Exception as error:
            if isinstance(error, DocumentError) and error.code == "runtime_changed":
                job["error"] = "changed"
            elif isinstance(error, PermissionError):
                job["error"] = "permission"
            elif isinstance(error, ExcelExceptions):
                job["error"] = "busy"
            else:
                job["error"] = "failed"
            _write(root, job, "error")
            return 1
        _write(root, job, "success")
        return 0
    finally:
        lease.close()


if __name__ == "__main__":
    raise SystemExit(_run(Path(sys.argv[1]), sys.argv[2]))
