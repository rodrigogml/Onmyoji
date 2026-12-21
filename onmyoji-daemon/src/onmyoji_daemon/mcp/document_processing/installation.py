"""Preparo assíncrono de componentes documentais no Python compartilhado da instância."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from ... import runtime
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
    "error": "Preparação interrompida. Confira o Python, as permissões e a rede pelo setup local antes de repetir.",
}
START_TIMEOUT = 60


def available(namespace: str) -> bool:
    return namespace in {"pdf", "ocr"} or (namespace == "excel" and os.name == "nt")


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
    return {"id": job["id"], "namespace": job["namespace"], "status": phase,
            "message": f"{component} · {MESSAGES[phase]}"}


def status(root: Path) -> dict | None:
    """Detecta partidas expiradas e processos interrompidos sem repetir uma instalação."""
    job = _read(root)
    if not job:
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


def start(root: Path, namespace: str, tier: str, runtime_mode: str) -> dict:
    """Reserva uma única preparação pela WebUI antes de liberar a requisição HTTP."""
    require(available(namespace) and (namespace, tier) in COMPONENTS,
            "unsupported_installation", "Preparação indisponível neste ambiente.")
    python = runtime.configuration(root)
    require(python["mode"] == runtime_mode, "runtime_changed",
            "O modo do Python mudou. Reabra o diagnóstico e confirme novamente.")
    job = {"id": uuid4().hex, "namespace": namespace, "tier": tier,
           "created": time.time(), "runtime": profile_catalog_revision(python)}
    busy = "Outra preparação está em andamento. Acompanhe o resultado na aba Diagnóstico."
    try:
        with _lease(root):
            current = _read(root)
            require(not current or not _pending(current), "installation_busy", busy)
            _write(root, job, "queued")
    except ExcelExceptions as error:
        raise DocumentError("installation_busy", busy) from error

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
        _write(root, job, "error")
        raise DocumentError("installation_failed", "Não foi possível iniciar a preparação.") from error
    return _public(job, "queued")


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
            namespace, tier = job["namespace"], job["tier"]
            if not available(namespace) or job["runtime"] != profile_catalog_revision(runtime.configuration(root)):
                _write(root, job, "error")
                return 1
            if namespace == "excel":
                excel.prepare_components(root)
            else:
                ocr.install_runtime(root, "base" if tier == "base" else "advanced", gpu=tier == "gpu")
        except Exception:
            _write(root, job, "error")
            return 1
        _write(root, job, "success")
        return 0
    finally:
        lease.close()


if __name__ == "__main__":
    raise SystemExit(_run(Path(sys.argv[1]), sys.argv[2]))
