"""Mantém exclusões de estado no Git sem substituir regras da instância."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from .codex_storage import NATIVE_PATHS
from .config_publication import publish_file
from .state_layout import APPS_DIRECTORY, LISTENER_TLS_SERVICES, MINIAPPS_STATE, MINIAPPS_TMP, OPERATIONAL_DIRECTORY_MOVES, OPERATIONAL_FILE_MOVES


BEGIN = b"# BEGIN ONMYOJI MANAGED GITIGNORE"
END = b"# END ONMYOJI MANAGED GITIGNORE"
TEMPLATE_PATH = "shikigami-template/.gitignore"
_GIT_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_UTF8_BOM = b"\xef\xbb\xbf"
_NATIVE_DIRECTORIES = (
    "sessions", "archived_sessions", "agents", "cache", "generated_images", "log",
    "memories", "packages", "plugins", "rules", "skills", "thread-writer-locks",
    ".sandbox", ".sandbox-bin", ".sandbox-secrets",
)
_OPERATIONAL_DIRECTORIES = (
    *_NATIVE_DIRECTORIES, "state", "tmp", "venv", "configs/codex-cli",
    "configs/daemon/services/gateway/tls", "configs/mcp/secrets", "configs/mcp/email/signatures",
    *(f"configs/daemon/services/{service}/tls" for service in LISTENER_TLS_SERVICES),
    MINIAPPS_STATE.as_posix(), MINIAPPS_TMP.as_posix(), "configs/daemon/services/mini-apps/file-reviews",
    "configs/web-ui/tls",
    *OPERATIONAL_DIRECTORY_MOVES,
)
_OPERATIONAL_FILES = (
    *(path for path in NATIVE_PATHS if path not in _NATIVE_DIRECTORIES),
    "configs/web-ui/admin-auth.json", "configs/shikigami/linux-execution.json",
    "configs/daemon/services/mini-apps/backend-images.toml",
    *OPERATIONAL_FILE_MOVES,
)
OPERATIONAL_PATHS = (*_OPERATIONAL_DIRECTORIES, *_OPERATIONAL_FILES)
DATABASE_PATTERNS = ("*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*")
DATABASE_SUFFIXES = tuple(
    f".{extension}{companion}" for extension in ("sqlite", "sqlite3")
    for companion in ("", "-shm", "-wal", "-journal")
)
_MINI_APP_STATE = tuple(f"{APPS_DIRECTORY.as_posix()}/*/{name}" for name in ("data", "tmp", "state"))
_LEGACY_EMAIL_DISPATCHES = "configs/daemon/services/task-scheduler/schedules/onmyoji-email-*.toml"
_GIT_LOCATION_VARIABLES = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX",
    "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_LITERAL_PATHSPECS", "GIT_ICASE_PATHSPECS",
}


class GitignorePolicyError(RuntimeError):
    """Indica uma política ambígua ou uma falha segura de leitura, escrita ou validação."""


def _read_regular(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise GitignorePolicyError("O .gitignore e seu template devem ser arquivos regulares.")
    return path.read_bytes()


def _managed_block(data: bytes) -> tuple[bytes, bytes, bytes] | None:
    """Retorna prefixo, bloco e sufixo sem interpretar os bytes das regras locais."""
    start = end = None
    offset = len(_UTF8_BOM) if data.startswith(_UTF8_BOM) else 0
    for line in data[offset:].splitlines(keepends=True):
        marker = line.strip(b" \t\r\n")
        if marker in (BEGIN, END):
            if line.rstrip(b"\r\n") != marker:
                raise GitignorePolicyError("O .gitignore contém um delimitador gerenciado não canônico.")
            if marker == BEGIN and start is None and end is None:
                start = offset
            elif marker == END and start is not None and end is None:
                end = offset + len(line)
            else:
                raise GitignorePolicyError("O .gitignore contém delimitadores gerenciados ambíguos.")
        offset += len(line)
    if start is None:
        return None
    if end is None:
        raise GitignorePolicyError("O .gitignore contém um bloco gerenciado incompleto.")
    return data[:start], data[start:end], data[end:]


def _replace_gitignore(root: Path, expected: bytes | None, content: bytes | None) -> bool:
    from .setup_initial import InitialSetupError, initial_installation_lock

    target = root / ".gitignore"
    try:
        staging = root / "tmp"
        if staging.is_symlink() or staging.resolve() != staging:
            raise GitignorePolicyError("O diretório tmp/ do .gitignore deve ficar dentro da instância.")
        lock_path = staging / "gitignore-policy.lock"
        if lock_path.is_symlink() or lock_path.resolve() != lock_path:
            raise GitignorePolicyError("O lock da política de exclusões deve ser um arquivo local em tmp/.")
        with initial_installation_lock(root, filename=lock_path.name):
            if _read_regular(target) != expected:
                return False
            if content is None:
                target.unlink()
                return True
            mode = stat.S_IMODE(target.stat().st_mode) if expected is not None else 0o644
            descriptor, name = tempfile.mkstemp(prefix="gitignore-", dir=staging)
            temporary = Path(name)
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
                if _read_regular(target) != expected:
                    return False
                publish_file(temporary, target, mode=mode)
                return True
            finally:
                temporary.unlink(missing_ok=True)
    except (OSError, InitialSetupError) as error:
        raise GitignorePolicyError("Não foi possível atualizar o .gitignore da instância.") from error


@dataclass(frozen=True)
class GitignoreUpdate:
    """Troca reversível que confere o conteúdo atual antes de publicar ou cancelar."""

    root: Path
    original: bytes | None
    updated: bytes

    def apply(self) -> None:
        if not _replace_gitignore(self.root, self.original, self.updated):
            raise GitignorePolicyError("O .gitignore mudou durante a sincronização. Revise as alterações e tente novamente.")

    def revert(self) -> bool:
        """Preserva mudanças feitas por outro processo depois da sincronização."""
        return _replace_gitignore(self.root, self.updated, self.original)


def prepare_gitignore_update(root: Path, *, template: bytes | None = None) -> GitignoreUpdate | None:
    """Prepara somente a alteração do bloco gerenciado, sem escrever no Git ou no disco."""
    root = root.resolve()
    try:
        source = _read_regular(root / TEMPLATE_PATH) if template is None else template
        managed = _managed_block(source) if source is not None else None
        if managed is None:
            return None
        original = _read_regular(root / ".gitignore")
    except OSError as error:
        raise GitignorePolicyError("Não foi possível ler o .gitignore ou seu template.") from error
    current = original or b""
    previous = _managed_block(current)
    local = previous[0] + previous[2] if previous is not None else current
    end_of_line = b"\r\n" if b"\r\n" in (current or managed[1]) else b"\n"
    if local and local != _UTF8_BOM and not local.endswith((b"\n", b"\r")):
        local += end_of_line
    updated = local + end_of_line.join(managed[1].splitlines()) + end_of_line
    return GitignoreUpdate(root, original, updated) if updated != original else None


def synchronize_gitignore(root: Path, *, template: bytes | None = None) -> bool:
    """Sincroniza a política oficial e retorna se houve mudança no arquivo local."""
    update = prepare_gitignore_update(root, template=template)
    if update is None:
        return False
    update.apply()
    return True


def _read_git(root: Path, arguments: list[str], *, stdin: bytes | None = None, allowed: tuple[int, ...] = (0,)) -> bytes:
    environment = {key: value for key, value in os.environ.items() if key.upper() not in _GIT_LOCATION_VARIABLES}
    environment.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"})
    root = root.resolve()
    filename = "git.exe" if os.name == "nt" else "git"
    try:
        candidates = ((Path(directory) / filename).resolve() for directory in os.get_exec_path(environment)
                      if Path(directory).is_absolute())
        executable = next((path for path in candidates
                           if not path.is_relative_to(root) and path.is_file() and os.access(path, os.X_OK)), None)
        if executable is None:
            raise GitignorePolicyError("Não foi possível localizar o executável Git fora da instância.")
        completed = subprocess.run([str(executable), "--no-pager", "--no-replace-objects",
                                    "-c", "core.fsmonitor=false", *arguments],
                                   cwd=root, env=environment, input=stdin if stdin is not None else b"",
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitignorePolicyError("Não foi possível consultar a política de exclusões pelo Git.") from error
    if completed.returncode not in allowed:
        raise GitignorePolicyError("Não foi possível consultar a política de exclusões pelo Git.")
    return completed.stdout


def read_gitignore_template(root: Path, revision: str) -> bytes | None:
    """Lê o blob regular do template em um commit Git identificado por hash completo."""
    if not _GIT_OID.fullmatch(revision):
        raise GitignorePolicyError("A revisão do template do .gitignore é inválida.")
    entry = _read_git(root, ["ls-tree", "-z", revision, "--", TEMPLATE_PATH])
    if not entry:
        return None
    header, _, path = entry.partition(b"\t")
    parts = header.split()
    if (path != TEMPLATE_PATH.encode("ascii") + b"\0" or len(parts) != 3
            or parts[0] not in (b"100644", b"100755") or parts[1] != b"blob"):
        raise GitignorePolicyError("O template do .gitignore na revisão Git não é um arquivo regular.")
    return _read_git(root, ["cat-file", "blob", parts[2].decode("ascii")])


def validate_gitignore(root: Path) -> tuple[str, ...]:
    """Diagnostica exclusões efetivas e presença de estado no índice, sem abrir artefatos."""
    if not (root / ".git").exists():
        return ()
    try:
        source = _read_regular(root / TEMPLATE_PATH) or b""
    except OSError as error:
        raise GitignorePolicyError("Não foi possível ler o template do .gitignore.") from error
    warnings = []
    if prepare_gitignore_update(root, template=source) is not None:
        warnings.append("O bloco gerenciado do .gitignore local está desatualizado. Sincronize a política da instância.")
    directories, files = set(_OPERATIONAL_DIRECTORIES), set(_OPERATIONAL_FILES)
    managed = _managed_block(source)
    for line in managed[1].splitlines() if managed is not None else ():
        literal = re.fullmatch(rb"/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)(/?)", line)
        if literal is not None:
            path = literal[1].decode("ascii")
            if not {".", ".."}.intersection(path.split("/")):
                (directories if literal[2] else files).add(path)
    probes = {
        **{f"{path}/.onmyoji-ignore-check": f"{path}/" for path in sorted(directories)},
        **{path: path for path in sorted(files)},
        **{f"onmyoji-ignore-check{suffix}": f"*{suffix}" for suffix in DATABASE_SUFFIXES},
        **{f"{path.replace('*', 'onmyoji-ignore-check')}/.onmyoji-ignore-check": f"{path}/"
           for path in _MINI_APP_STATE},
        _LEGACY_EMAIL_DISPATCHES.replace("*", "onmyoji-ignore-check"): _LEGACY_EMAIL_DISPATCHES,
    }
    stdin = b"\0".join(path.encode("ascii") for path in probes) + b"\0"
    ignored = set(_read_git(root, ["check-ignore", "--no-index", "-z", "--stdin"], stdin=stdin, allowed=(0, 1)).split(b"\0"))
    missing = [name for path, name in probes.items() if path.encode("ascii") not in ignored]
    case = ",icase" if os.name == "nt" else ""
    paths = [f":(top,literal{case}){path}" for path in sorted(directories | files)]
    paths.extend(f":(top,glob{case}){pattern}" for pattern in DATABASE_PATTERNS)
    paths.extend(f":(top,glob{case}){pattern}/**" for pattern in _MINI_APP_STATE)
    paths.append(f":(top,glob{case}){_LEGACY_EMAIL_DISPATCHES}")
    tracked = _read_git(root, ["ls-files", "--cached", "-z", "--", *paths]).split(b"\0")
    count = len({path for path in tracked if path and path.rsplit(b"/", 1)[-1] != b".gitkeep"})
    if missing:
        warnings.append(f"O Git permite caminhos operacionais sem exclusão efetiva: {', '.join(missing)}.")
    if count:
        warnings.append(f"O índice do Git contém {count} arquivo(s) de execução protegidos. Revise o índice antes de publicar.")
    return tuple(warnings)
