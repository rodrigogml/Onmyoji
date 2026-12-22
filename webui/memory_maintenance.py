"""Prévia e execução isolada das operações de memória confirmadas no painel."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path[:0] = [str(ROOT / "onmyoji-daemon" / "src"), str(ROOT)]

from onmyoji_daemon import management, state_layout
from onmyoji_daemon.config_publication import write_instance_text
from onmyoji_daemon.mcp.artifacts import reject_links
from onmyoji_daemon.mcp.configuration import McpConfiguration, MemoryConfigurationConflict, memory_configuration_revision
from onmyoji_daemon.mcp.memory import schema, vector_runtime, vectors
from onmyoji_daemon.mcp.memory.store import MemoryStore
from onmyoji_daemon.setup_initial import InitialSetupError, initial_installation_lock


class MaintenanceError(RuntimeError):
    """Somente mensagens públicas. O painel nunca encaminha saídas de subprocessos."""


STALE = "O estado mudou desde a prévia. Confira os dados e confirme novamente."
SERVICE = "Confira o estado, o vínculo e as permissões do daemon em Serviços → Daemon antes de continuar."
STAGES = {
    "stop": "Parando o daemon e aguardando a saída do processo…",
    "move": "Transferindo a pasta antiga para o armazenamento da instância…",
    "backup": "Conferindo a integridade e criando uma cópia do banco original…",
    "convert": "Importando as instruções e reconstruindo a busca por palavras-chave…",
    "verify": "Validando conteúdo, histórico, contagens e índice de pesquisa…",
    "start": "Migração validada. Retomando o daemon e conferindo a nova execução…",
    "packages": "Preparando as dependências locais da busca vetorial…",
    "model": "Baixando e verificando o modelo multilíngue…",
    "probe": "Testando a geração e a consulta de vetores…",
    "index": "Indexando as instruções ativas neste computador…",
    "activate": "Conferindo a configuração e ativando a busca híbrida…",
}


@dataclass(frozen=True)
class Daemon:
    status: str
    service: bool = False
    identity: str = ""
    registration: str = ""


def inspect_daemon(root: Path) -> Daemon:
    try:
        if os.name == "nt":
            from onmyoji_daemon import windows_update_service as windows

            identity = management._confirmed_daemon(root)
            if identity and not os.path.lexists(management.service_path(root)):
                if windows._has_conflicting_daemon(root, int(identity["pid"])) or not management.is_installed(root):
                    raise MaintenanceError(SERVICE)
                status, service = "running", False
            else:
                status = windows.inspect_service(root)
                service = status != "absent"
                if status == "running" and windows.check_service_control(root) != "running":
                    raise MaintenanceError(SERVICE)
                if not service and management.is_installed(root):
                    status = "stopped"
        else:
            from webui.linux_update import LinuxLifecycle

            state = LinuxLifecycle(root, management).inspect()
            status, service = state.status, state.unit is not None
            identity = management._confirmed_daemon(root)
        if (status == "running") != bool(identity) or (not identity and state_layout._active(root)):
            raise MaintenanceError(SERVICE)
        marker = [identity["pid"], identity["instance"], identity.get("started_at")] if identity else []
        registration = hashlib.sha256(management.service_path(root).read_bytes()).hexdigest() if service else ""
        return Daemon(status, service, json.dumps(marker), registration)
    except Exception as error:
        raise MaintenanceError(SERVICE) from error


def control(root: Path, daemon: Daemon, action: str) -> None:
    if os.name == "nt":
        if daemon.service:
            from onmyoji_daemon.windows_update_service import control_service

            control_service(root, action)
        else:
            ok, _ = management.daemon_action(root, action)
            if not ok:
                raise MaintenanceError(SERVICE)
    else:
        from webui.linux_update import LinuxLifecycle

        LinuxLifecycle(root, management).control(action)


def preview(root: Path) -> tuple[dict, schema.MemorySnapshot, Daemon | None]:
    root = root.resolve()
    try:
        snapshot = schema.inspect_memory(root)
    except (OSError, sqlite3.Error, ValueError, state_layout.StateLayoutError) as error:
        if (os.path.lexists(root / "configs/mcp/memory")
                and os.path.lexists(state_layout.state_path(root, "mcp", "memory"))):
            raise MaintenanceError("Há duas pastas de memória. Confira a origem e o destino antes de migrar. "
                                   "Ambas foram preservadas.") from error
        raise MaintenanceError("Não foi possível validar o formato ou o acesso ao banco de memória. "
                               "Confira a versão da instalação e a integridade dos arquivos.") from error
    daemon = inspect_daemon(root) if snapshot.pending else None
    data = {"schema": snapshot.kind, "relocate": snapshot.relocate, "total": snapshot.total,
            "pending": snapshot.pending, "daemon": daemon.status if daemon else None}
    values = [state_layout.SETUP_VERSION, snapshot.digest, daemon.identity if daemon else "",
              daemon.registration if daemon else ""]
    if not snapshot.pending:
        config = McpConfiguration(root)
        document = config.memory()
        config.validate_memory(document)
        data["config_revision"] = memory_configuration_revision(document)
        data["hybrid"] = document.get("hybrid", False)
        bundle = vector_runtime.installed(root)
        values.append(bundle.name if bundle else "")
        data.update(vectors.status(MemoryStore(root, project=None)) if snapshot.kind == "current"
                    else {"installed": bool(bundle), "active": 0, "indexed": 0})
    data["revision"] = hashlib.sha256(json.dumps([data, values], sort_keys=True).encode()).hexdigest()
    return data, snapshot, daemon


def migrate(root: Path, snapshot: schema.MemorySnapshot, daemon: Daemon, progress) -> str:
    running = daemon.status == "running"
    if running:
        progress("stop")
        try:
            if inspect_daemon(root) != daemon:
                raise MaintenanceError(STALE)
            control(root, daemon, "stop")
        except Exception as error:
            raise MaintenanceError("Parada não confirmada. O banco foi preservado. " + SERVICE) from error
    try:
        stopped = inspect_daemon(root)
        if ((running and stopped.status != "stopped") or (not running and stopped != daemon)
                or stopped.service != daemon.service or stopped.registration != daemon.registration
                or state_layout._active(root)):
            raise MaintenanceError(SERVICE)
        if schema.inspect_memory(root) != snapshot:
            raise MaintenanceError(STALE)
        if snapshot.relocate:
            progress("move")
            state_layout.memory_layout(root, move=True)
        if snapshot.kind == "legacy":
            backup = schema.migrate_memory(root, active=state_layout._active(root),
                                           expected_digest=snapshot.digest, progress=progress)
            if backup is None or not backup.is_file():
                raise MaintenanceError(STALE)
        final = schema.inspect_memory(root)
        if final.pending or final.total != snapshot.total:
            raise MaintenanceError(STALE)
    except Exception as error:
        message = ("Não foi possível validar a migração. Confira os dados e a cópia de segurança, se criada. "
                   "Atualize a prévia antes de tentar novamente.")
        if running:
            message += " Após a parada, o painel não solicitou outra partida. Verifique Serviços → Daemon."
        raise MaintenanceError(message) from error
    count = "1 instrução" if final.total == 1 else f"{final.total} instruções"
    message = f"Migração validada com {count}."
    if snapshot.kind == "legacy":
        message += " Cópia do banco original preservada."
    if running:
        try:
            progress("start")
            if inspect_daemon(root) != stopped:
                raise MaintenanceError(STALE)
            control(root, daemon, "start")
            current = inspect_daemon(root)
            if (current.status != "running" or current.identity == daemon.identity
                    or current.service != daemon.service or current.registration != daemon.registration):
                raise MaintenanceError(SERVICE)
        except Exception as error:
            raise MaintenanceError(message + " Retomada não confirmada. Confira ou inicie em Serviços → Daemon.") from error
        message += " Daemon retomado e verificado."
    return message


def execute(root: Path, action: str, revision: str, progress) -> str:
    with initial_installation_lock(root):
        data, snapshot, daemon = preview(root)
        if revision != data["revision"]:
            raise MaintenanceError(STALE)
        if action == "memory_migrate" and daemon is not None:
            return migrate(root, snapshot, daemon, progress)
        if (snapshot.pending or action not in {"memory_prepare", "memory_rebuild"}
                or (action == "memory_rebuild" and not data["installed"])):
            raise MaintenanceError(STALE)
        config = McpConfiguration(root)
        document = config.memory()
        if memory_configuration_revision(document) != data["config_revision"]:
            raise MaintenanceError(STALE)
        if action == "memory_prepare":
            stages = iter(("packages", "model", "probe"))
            vector_runtime.install(root, lambda _message: progress(next(stages, "probe")))
        progress("index")
        store = MemoryStore(root, project=None)
        vectors.rebuild(store, vector_runtime.encoder(root))
        status = vectors.status(store)
        if status["indexed"] != status["active"]:
            raise MaintenanceError("As instruções mudaram durante a indexação. Reconstrua o índice novamente.")
        count = "1 instrução ativa" if status["indexed"] == 1 else f"{status['indexed']} instruções ativas"
        message = f"Índice verificado com {count}."
        if action == "memory_prepare":
            progress("activate")
            config.save_memory({**document, "hybrid": True}, expected_revision=data["config_revision"])
            message += " Busca híbrida ativada. O estado do MCP foi mantido."
        return message


def run_job(root: Path, identifier: str) -> str:
    """O worker PHP mantém a trava de atualização. Só ele cria e finaliza a tarefa."""
    path = root / "tmp/web-ui/update/daemon-job.json"
    reject_links(path)
    if path.stat().st_size > 4096:
        raise MaintenanceError(STALE)
    job = json.loads(path.read_text(encoding="utf-8"))
    if (job.get("id") != identifier or job.get("status") != "running"
            or not re.fullmatch("[0-9a-f]{64}", job.get("revision", ""))):
        raise MaintenanceError(STALE)

    def progress(stage: str) -> None:
        job["message"] = STAGES[stage]
        write_instance_text(root, path, json.dumps(job, ensure_ascii=False))

    return execute(root, job["action"], job["revision"], progress)


def main(args: list[str]) -> int:
    try:
        if args == ["preview"]:
            result = {"ok": True, "data": preview(ROOT)[0]}
        elif len(args) == 2 and args[0] == "run" and re.fullmatch("[0-9a-f]{32}", args[1]):
            result = {"ok": True, "message": run_job(ROOT, args[1])}
        else:
            return 2
    except MaintenanceError as error:
        result = {"ok": False, "message": str(error)}
    except InitialSetupError:
        result = {"ok": False, "message": "Outra instalação está em andamento. Aguarde a conclusão."}
    except MemoryConfigurationConflict:
        result = {"ok": False, "message": "A configuração mudou. Verifique os valores salvos antes de ativar a busca híbrida."}
    except Exception:
        result = {"ok": False, "message": "Não foi possível concluir a operação. Confira o armazenamento, "
                  "o runtime da instância e a conexão para baixar o modelo, se solicitada."}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
