"""Migra o estado operacional privado para as áreas gerenciadas da instância.

A configuração declarativa continua em ``configs``. Esta migração é deliberadamente
conservadora: um destino existente nunca é sobrescrito e uma instância com o
supervisor ativo não é alterada por baixo do processo residente.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import tomllib
from pathlib import Path

from .codex_storage import move_codex_storage
from .config_publication import operational_file_mode, publish_file


LAYOUT_VERSION = 9
SETUP_VERSION = "2026.12.25.2"
APPS_DIRECTORY = Path("shikigami-miniapps")
MINIAPPS_STATE = APPS_DIRECTORY / ".state"
MINIAPPS_TMP = APPS_DIRECTORY / ".tmp"
LISTENER_TLS_SERVICES = ("mini-apps", "callbacks")
SQLITE_COMPANIONS = ("", "-wal", "-shm", "-journal")
OPERATIONAL_DIRECTORY_MOVES = {
    "configs/mcp/browser-runtime": "state/mcp/browser-runtime",
    "configs/web-runtime": "state/web-runtime",
    "configs/mcp/memory": "state/mcp/memory",
    "configs/mcp/data-tables": "state/mcp/data-tables",
    "configs/mcp/btg-empresas": "state/mcp/btg-empresas",
    "configs/mcp/mercado-locks": "state/mcp/mercado-locks",
    "configs/daemon/services/cloudflare-tunnel/publication-recovery": "state/daemon/services/cloudflare-tunnel/legacy-publication-recovery",
    "configs/daemon/venv": "state/python/legacy/daemon",
    "configs/mcp/venv": "state/python/legacy/mcp",
}
OPERATIONAL_FILE_MOVES = {
    "configs/mcp/btg-config.lock": "state/mcp/btg-config.lock",
    "configs/mcp/codex-registration.json": "state/mcp/codex-registration.json",
    "configs/mcp/codex-registration.lock": "state/mcp/legacy/codex-registration.lock",
    "configs/daemon/services/telegram/contacts.json": "state/daemon/services/telegram/contacts.json",
}


class StateLayoutError(RuntimeError):
    """Indica que não foi possível preservar o estado durante a migração."""


class MemoryMigrationBlocked(StateLayoutError):
    """O setup detectou uma base legada válida que exige parada do daemon."""


def version_path(root: Path) -> Path:
    return root.resolve() / "state" / "onmyoji-state.json"


def state_path(root: Path, *parts: str) -> Path:
    return root.resolve() / "state" / Path(*parts)


def web_push_key_path(root: Path) -> Path:
    """Chave VAPID gerada pela instância e compartilhada entre as inscrições Web."""
    return state_path(root, "daemon", "services", "gateway", "web-push-vapid.pem")


def execution_policy_path(root: Path) -> Path:
    """Localiza a política do executor, independente da porta do Gateway HTTP."""
    return root.resolve() / "configs" / "daemon" / "services" / "gateway" / "execution.toml"


def specialists_path(root: Path) -> Path:
    """Localiza as preferências e raízes confiáveis do catálogo de especialistas."""
    return root.resolve() / "configs" / "daemon" / "services" / "gateway" / "specialists.toml"


def skill_editor_reviews_path(root: Path) -> Path:
    """Localiza os índices de revisão mantidos pelo editor de Skills."""
    return state_path(root, "shikigami", "skill-editor-reviews")


def codex_home(root: Path) -> Path:
    return state_path(root, "sessions", "codex")


def codex_bin_path(root: Path) -> Path:
    """Retorna a pasta de versões gerenciadas do pacote nativo do Codex CLI."""
    return state_path(root, "codex-cli", "bin", "versions")


def legacy_codex_bin_path(root: Path) -> Path:
    """Identifica a pasta usada pelo assistente antes do layout de estado v5."""
    return root.resolve() / "configs" / "codex-cli"


def service_tls_path(root: Path, service: str) -> Path:
    """Localiza o material TLS privado de um serviço identificado pelo daemon."""
    if service == "mini-apps":
        return root.resolve() / MINIAPPS_STATE / "tls"
    return state_path(root, "daemon", "services", service, "tls")


def gateway_tls_path(root: Path) -> Path:
    return service_tls_path(root, "gateway")


def _legacy_service_tls_path(root: Path, service: str) -> Path:
    return root.resolve() / "configs" / "daemon" / "services" / service / "tls"


def listener_tls_path(root: Path, service: str) -> Path:
    """Exige a migração do material legado antes que o listener possa emitir uma CA."""
    if os.path.lexists(_legacy_service_tls_path(root, service)):
        raise StateLayoutError(f"Conclua a migração do estado antes de iniciar {service}. O material TLS legado foi preservado.")
    if service == "mini-apps" and os.path.lexists(state_path(root, "daemon", "services", "mini-apps", "tls")):
        raise StateLayoutError("Conclua a migração do estado de MiniApps. O material TLS legado foi preservado.")
    return service_tls_path(root, service)


def daemon_runtime_path(root: Path) -> Path:
    return state_path(root, "daemon", "runtime")


def telegram_state_path(root: Path) -> Path:
    return state_path(root, "daemon", "services", "telegram")


def managed_state_path(root: Path, *parts: str, legacy: tuple[str, ...] = ()) -> Path:
    """Evita criar estado vazio em paralelo a um recurso legado que ainda precisa ser migrado."""
    root = root.resolve()
    for relative in legacy:
        if os.path.lexists(root / relative):
            raise StateLayoutError(f"Conclua a migração do layout de estado. Origem legada preservada: {relative}.")
    target = state_path(root, *parts)
    if target.resolve() != target:
        raise StateLayoutError("O caminho do estado operacional deve ser local e não pode usar redirecionamento.")
    return target


def cloudflare_tunnel_state_path(root: Path) -> Path:
    return state_path(root, "daemon", "services", "cloudflare-tunnel")


def cloudflared_bin_path(root: Path) -> Path:
    return cloudflare_tunnel_state_path(root) / "bin"


def legacy_cloudflared_bin_path(root: Path) -> Path:
    return root.resolve() / "configs" / "daemon" / "services" / "cloudflare-tunnel" / "bin"


def _read_version(root: Path) -> dict:
    path = version_path(root)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"layout_version": 0}
    except (OSError, ValueError) as error:
        raise StateLayoutError("O registro de versão do estado está ilegível; ele não foi substituído.") from error
    if not isinstance(value, dict) or not isinstance(value.get("layout_version"), int):
        raise StateLayoutError("O registro de versão do estado é inválido; ele não foi substituído.")
    return value


def _active(root: Path) -> bool:
    for path in (root / "configs" / "daemon" / "runtime" / "supervisor.lock", daemon_runtime_path(root) / "supervisor.lock"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            pid = int(value.get("pid", 0))
        except (OSError, ValueError, TypeError):
            continue
        if pid <= 0 or str(value.get("root")) != str(root):
            continue
        if os.name == "nt":
            probe = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], text=True, capture_output=True, check=False)
            if probe.returncode or str(pid) not in probe.stdout or "No tasks" in probe.stdout:
                continue
        else:
            try:
                os.kill(pid, 0)
            except PermissionError:
                return True
            except OSError:
                continue
        return True
    return False


def _move(source: Path, destination: Path, *, atomic: bool = False) -> bool:
    if not source.exists():
        return False
    if destination.exists():
        raise StateLayoutError(f"A migração preservou os dois caminhos e não pode escolher qual estado manter: {source} e {destination}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, destination)
    except OSError as error:
        if atomic:
            raise StateLayoutError(f"Não foi possível mover {source} em uma única operação.") from error
        try:
            shutil.move(str(source), str(destination))
        except OSError as error:
            raise StateLayoutError(f"Não foi possível mover o estado privado {source}.") from error
    return True


def _check_private_directories(paths: tuple[Path, ...], resource: str) -> None:
    for path in paths:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise StateLayoutError(f"A migração de {resource} exige um diretório regular: {path}.")


def _move_private_directory(source: Path, destination: Path, resource: str, *, atomic: bool = False) -> bool:
    try:
        if not os.path.lexists(source):
            return False
        _check_private_directories((source, destination, *source.parents, *destination.parents), resource)
        for path in source.rglob("*"):
            info = path.lstat()
            if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise StateLayoutError(f"O diretório legado de {resource} contém um caminho que não pode ser migrado: {path}.")
        return _move(source, destination, atomic=atomic)
    except OSError as error:
        raise StateLayoutError(f"Não foi possível verificar os diretórios legados de {resource}.") from error


def _move_miniapps_state(root: Path) -> list[str]:
    state = root / MINIAPPS_STATE
    temporary = root / MINIAPPS_TMP
    legacy_tls = _legacy_service_tls_path(root, "mini-apps")
    legacy_configs = legacy_tls.parent
    legacy_state = state_path(root, "daemon", "services", "mini-apps")
    legacy_tmp = root / "tmp/daemon/mini-apps"
    legacy_backups = legacy_state / "data-backups"
    directories = [
        (legacy_tls, state / "tls"), (legacy_state / "tls", state / "tls"),
        (legacy_configs / "file-reviews", state / "file-reviews"),
        (legacy_state / "legacy-data", state / "legacy-data"),
        (legacy_tmp / "publish", temporary / "publish"),
        (legacy_tmp / "legacy-data", temporary / "legacy-data"),
        (legacy_tmp / "data-restores", temporary / "data-restores"),
        (legacy_tmp / "docker-client", temporary / "docker-client"),
        (root / "tmp/mini-apps/uploads", temporary / "uploads"),
    ]
    if os.path.lexists(legacy_backups):
        _check_private_directories((legacy_backups, *legacy_backups.parents), "backups de MiniApps")
        for old in sorted(legacy_backups.iterdir()):
            if len(old.name) > 63 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", old.name):
                raise StateLayoutError(f"Pasta de backup de MiniApp inválida: {old}.")
            directories.append((old, root / APPS_DIRECTORY / old.name / "state" / "backups"))

    if os.path.lexists(legacy_tls) and os.path.lexists(legacy_state / "tls"):
        raise StateLayoutError("Há dois diretórios TLS legados para MiniApps. Confira qual conjunto está ativo.")
    moved = [str(source.relative_to(root)) for source, destination in directories
             if _move_private_directory(source, destination, "MiniApps", atomic=True)]

    files = [(legacy_configs / "backend-images.toml", state / "backend-images.toml")]
    # O catálogo de configs pode ser a cópia anterior ao catálogo ativo em state/.
    for source, destination, name in ((legacy_state, state, "catalog.sqlite3"),
                                      (legacy_configs, state, "registry.sqlite3"),
                                      (legacy_configs, state / "legacy-catalog", "catalog.sqlite3")):
        for suffix in ("", "-wal", "-shm", "-journal"):
            files.append((source / (name + suffix), destination / (name + suffix)))
    for source, destination in files:
        if not os.path.lexists(source):
            continue
        _check_private_directories((*source.parents, *destination.parents), "MiniApps")
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or os.path.lexists(destination)):
            raise StateLayoutError(f"Preserve o arquivo de MiniApps e confira os caminhos: {source} e {destination}.")
        if _move(source, destination, atomic=True):
            moved.append(str(source.relative_to(root)))
    return moved


def _legacy_skill_editor_reviews_path(root: Path) -> Path:
    return root / "configs" / "shikigami" / "skill-editor-reviews"


def migrate_skill_editor_reviews(root: Path) -> bool:
    """Move os índices juntos, sob a trava de Skills mantida pelo chamador.

    O workspace continua armazenando a revisão. Uma colisão ou um caminho
    irregular gera ``StateLayoutError`` e preserva o diretório de origem.
    """
    root = root.resolve()
    return _move_private_directory(
        _legacy_skill_editor_reviews_path(root), skill_editor_reviews_path(root), "índice de revisões de Skills", atomic=True,
    )


def _operational_moves(root: Path) -> list[tuple[Path, Path, bool]]:
    directories = {(root / source, root / destination): True for source, destination in OPERATIONAL_DIRECTORY_MOVES.items()}
    files = {(root / source, root / destination): False for source, destination in OPERATIONAL_FILE_MOVES.items()}
    services = root / "configs/daemon/services"
    broker = services / "callbacks/oauth/sessions.sqlite3"
    old_broker = services / "mini-apps/oauth/sessions.sqlite3"
    canonical_broker = state_path(root, "daemon", "services", "callbacks", "oauth", "sessions.sqlite3")
    current_broker = broker.exists() or (canonical_broker.exists() and old_broker.exists())
    for source, destination in (
        (services / "gateway/listeners.sqlite3", state_path(root, "daemon", "services", "gateway", "listeners.sqlite3")),
        (broker, canonical_broker),
        (old_broker, canonical_broker.with_name("mini-apps-legacy.sqlite3") if current_broker else canonical_broker),
    ):
        for suffix in SQLITE_COMPANIONS:
            files[(source.with_name(source.name + suffix), destination.with_name(destination.name + suffix))] = False

    email = root / "configs/mcp/email"
    if email.is_dir():
        _check_private_directories((email, *email.parents), "estado de e-mail")
        for path in email.iterdir():
            if re.fullmatch(r"[a-f0-9]{64}\.lock", path.name):
                files[(path, state_path(root, "mcp", "email", path.name))] = False

    schedules = services / "task-scheduler/schedules"
    if schedules.is_dir():
        _check_private_directories((schedules, *schedules.parents), "agendamentos de e-mail")
        for path in schedules.glob("onmyoji-email-*.toml"):
            _check_operational_move(path, root / "state", False)
            try:
                document = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise StateLayoutError(f"Confira o agendamento reservado antes de migrar: {path}.") from error
            action = document.get("action")
            if (document.get("managed_by") == "onmyoji.email-monitor" and isinstance(action, dict)
                    and action.get("type") == "email_check" and path.stem == "onmyoji-email-" + str(action.get("account", ""))):
                files[(path, state_path(root, "daemon", "services", "tasks", "schedules", path.name))] = False

    return [(source, destination, directory) for (source, destination), directory in (directories | files).items()
            if os.path.lexists(source)]


def _check_operational_move(source: Path, destination: Path, directory: bool) -> None:
    _check_private_directories((*source.parents, *destination.parents), "estado operacional")
    if directory:
        _check_private_directories((source,), "estado operacional")
    candidates = (source, *source.rglob("*")) if directory else (source,)
    for path in candidates:
        info = path.lstat()
        valid = stat.S_ISREG(info.st_mode) or (directory and stat.S_ISDIR(info.st_mode))
        if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise StateLayoutError(f"A migração exige caminhos locais regulares: {path}.")


def _move_operational_state(root: Path, migrations: list[tuple[Path, Path, bool]]) -> list[str]:
    for source, destination, directory in migrations:
        _check_operational_move(source, destination, directory)
        if os.path.lexists(destination):
            raise StateLayoutError(f"A migração preservou os dois caminhos e não pode escolher qual estado manter: {source} e {destination}.")
    moved = []
    try:
        for source, destination, _directory in migrations:
            if _move(source, destination, atomic=True):
                moved.append((source, destination))
    except (OSError, StateLayoutError) as error:
        try:
            for source, destination in reversed(moved):
                _move(destination, source, atomic=True)
        except (OSError, StateLayoutError) as recovery:
            raise StateLayoutError(f"A migração parou e requer recuperação dos caminhos preservados: {recovery}") from error
        raise
    return [str(source.relative_to(root)) for source, _destination in moved]


def memory_layout(root: Path, *, move: bool = False) -> Path:
    """Localiza a memória para o assistente Web sem migrar outros serviços."""
    root = root.resolve()
    if _read_version(root)["layout_version"] > LAYOUT_VERSION:
        raise StateLayoutError("Este layout exige uma versão mais nova do Onmyōji.")
    legacy = "configs/mcp/memory"
    source = root / legacy
    target = managed_state_path(root, "mcp", "memory")
    if not os.path.lexists(source):
        return target
    if os.path.lexists(target):
        raise StateLayoutError("Há duas pastas de memória. As duas foram preservadas.")
    _check_operational_move(source, target, True)
    if not move:
        return source
    if _active(root):
        raise MemoryMigrationBlocked("Pare o daemon antes de mover a memória.")
    _move_operational_state(root, [(source, target, True)])
    return target


def migrate_installation(root: Path) -> list[str]:
    """Confere os bancos e a política de execução mesmo no layout atual."""
    from .execution_gateway.execution_policy import migrate_policy
    from .mcp.memory.schema import migrate_memory

    root = root.resolve()
    moved = migrate(root)
    if state_path(root, "mcp", "memory", "instructions.sqlite3").exists():
        migrate_memory(root, active=_active(root))
    try:
        migrate_policy(root)
    except (OSError, ValueError) as error:
        raise StateLayoutError("Não foi possível publicar a configuração de execução do Gateway.") from error
    return moved


def migrate(root: Path) -> list[str]:
    """Aplica a versão atual do layout sem descartar estado legado.

    O retorno lista os caminhos de origem movidos. Chamadas posteriores são
    idempotentes depois que o marcador de versão é gravado.
    """
    root = root.resolve()
    saved = _read_version(root)
    version = saved["layout_version"]
    if version > LAYOUT_VERSION:
        raise StateLayoutError("O estado pertence a uma versão mais nova do Onmyōji; não é seguro continuar.")
    operational = _operational_moves(root)
    if version == LAYOUT_VERSION and not operational:
        return []
    if _active(root):
        raise StateLayoutError("Pare o daemon antes de migrar o estado; nenhum arquivo foi movido.")
    legacy_moves = (
        (root / "configs" / "daemon" / "runtime", daemon_runtime_path(root)),
        (root / "configs" / "daemon" / "services" / "telegram" / "state", telegram_state_path(root)),
        (root / "configs" / "daemon" / "services" / "task-scheduler" / "state", state_path(root, "daemon", "services", "task-scheduler")),
        (root / "configs" / "shikigami" / "skills-runtime.json", state_path(root, "shikigami", "skills-runtime.json")),
        (root / "configs" / "shikigami" / "agents-runtime.json", state_path(root, "shikigami", "agents-runtime.json")),
        (root / "configs" / "shikigami" / "agents-runtime.backup.json", state_path(root, "shikigami", "agents-runtime.backup.json")),
        (root / "configs" / "mcp" / "state" / "email-monitor.sqlite3", state_path(root, "mcp", "email-monitor.sqlite3")),
        (root / "configs" / "mcp" / "state" / "email-monitor.sqlite3-wal", state_path(root, "mcp", "email-monitor.sqlite3-wal")),
        (root / "configs" / "mcp" / "state" / "email-monitor.sqlite3-shm", state_path(root, "mcp", "email-monitor.sqlite3-shm")),
        (root / "configs" / "mcp" / "email" / "submissions.sqlite3", state_path(root, "mcp", "email", "submissions.sqlite3")),
        (root / "configs" / "mcp" / "email" / "submissions.sqlite3-wal", state_path(root, "mcp", "email", "submissions.sqlite3-wal")),
        (root / "configs" / "mcp" / "email" / "submissions.sqlite3-shm", state_path(root, "mcp", "email", "submissions.sqlite3-shm")),
    )
    tunnel_operations_move = (
        (root / "configs" / "daemon" / "services" / "cloudflare-tunnel" / "operations.json",
         cloudflare_tunnel_state_path(root) / "operations.json"),
    )
    moves = (legacy_moves if version < 1 else ()) + (tunnel_operations_move if version < 2 else ())
    moved = [str(source.relative_to(root)) for source, destination in moves if _move(source, destination)]
    legacy_cloudflared = legacy_cloudflared_bin_path(root)
    if _move_private_directory(legacy_cloudflared, cloudflared_bin_path(root), "cloudflared"):
        moved.append(str(legacy_cloudflared.relative_to(root)))
    if version < 4:
        legacy_tls = _legacy_service_tls_path(root, "gateway")
        try:
            if _move_private_directory(legacy_tls, gateway_tls_path(root), "material TLS do Gateway"):
                moved.append(str(legacy_tls.relative_to(root)))
            moved.extend(move_codex_storage(root, codex_home(root)))
        except (OSError, ValueError) as error:
            raise StateLayoutError(str(error)) from error
    if version < 5 and any(os.path.lexists(directory) for directory in (legacy_codex_bin_path(root), codex_bin_path(root))):
        from .setup_codex_install import migrate_managed_codex_packages

        moved.extend(migrate_managed_codex_packages(root))
    legacy_reviews = _legacy_skill_editor_reviews_path(root)
    if version < 6 and os.path.lexists(legacy_reviews):
        from .skill_editor import SkillEditorError, skill_editor_lock

        try:
            with skill_editor_lock(root):
                if migrate_skill_editor_reviews(root):
                    moved.append(str(legacy_reviews.relative_to(root)))
        except SkillEditorError as error:
            raise StateLayoutError(str(error)) from error
    if version < 7:
        legacy_tls = _legacy_service_tls_path(root, "callbacks")
        if _move_private_directory(legacy_tls, service_tls_path(root, "callbacks"), "material TLS de Callbacks", atomic=True):
            moved.append(str(legacy_tls.relative_to(root)))
    if version < 8:
        moved.extend(_move_miniapps_state(root))
    moved.extend(_move_operational_state(root, operational))
    marker = {"layout_version": LAYOUT_VERSION, "setup_version": SETUP_VERSION}
    path = version_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = root / "tmp"
    _check_private_directories((staging, path.parent), "marcador do layout")
    staging.mkdir(exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix="state-layout-", dir=staging)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(marker, ensure_ascii=False, indent=2) + "\n")
        publish_file(temporary, path, mode=operational_file_mode(root))
    finally:
        temporary.unlink(missing_ok=True)
    return moved
