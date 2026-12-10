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
from pathlib import Path

from .codex_storage import move_codex_storage


LAYOUT_VERSION = 8
SETUP_VERSION = "2026.12.09.13"
APPS_DIRECTORY = Path("shikigami-miniapps")
MINIAPPS_STATE = APPS_DIRECTORY / ".state"
MINIAPPS_TMP = APPS_DIRECTORY / ".tmp"
LISTENER_TLS_SERVICES = ("mini-apps", "callbacks")


class StateLayoutError(RuntimeError):
    """Indica que não foi possível preservar o estado durante a migração."""


def version_path(root: Path) -> Path:
    return root.resolve() / "state" / "onmyoji-state.json"


def state_path(root: Path, *parts: str) -> Path:
    return root.resolve() / "state" / Path(*parts)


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
    if version == LAYOUT_VERSION:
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
    marker = {"layout_version": LAYOUT_VERSION, "setup_version": SETUP_VERSION}
    path = version_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(marker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)
    return moved
