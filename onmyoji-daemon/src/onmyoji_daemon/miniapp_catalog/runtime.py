"""Executa backends HTTP de Mini Apps em contêineres locais sem rede externa."""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import tomllib

from ..state_layout import APPS_DIRECTORY, MINIAPPS_STATE, MINIAPPS_TMP
from .store import SLUG_PATTERN


MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_WIRE_BYTES = 4 * ((MAX_BODY_BYTES + 2) // 3) + 128 * 1024
PORT = 8080
UID = 65532
MEMORY_BYTES = 256 * 1024 * 1024
APP_LABEL = "org.onmyoji.miniapp.runtime"
SPEC_LABEL = "org.onmyoji.miniapp.spec"
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,63}")
RESOURCE_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")
DOCKER_ID = re.compile(r"[a-f0-9]{64}")
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
HEADER_VALUE = re.compile(r"[\t\x20-\x7e\x80-\xff]*")
TRANSPORT_HEADERS = {
    "connection", "content-length", "host", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade",
}
HARDENING = (
    "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges=true",
    "--cpus=1", "--memory=256m", "--memory-swap=256m", "--pids-limit=64",
    "--ipc=private", "--log-driver=none", "--pull=never",
)
INSPECT_CONTAINER = (
    '{"id":{{json .Id}},"name":{{json .Name}},"image":{{json .Image}},"labels":{{json .Config.Labels}},'
    '"user":{{json .Config.User}},"running":{{json .State.Running}},'
    '"host":{{json .HostConfig}},"mounts":{{json .Mounts}}}'
)
INSPECT_VOLUME = '{"driver":{{json .Driver}},"labels":{{json .Labels}},"options":{{json .Options}}}'
INSPECT_IMAGE = '{"id":{{json .Id}},"volumes":{{json .Config.Volumes}}}'
INIT_DATA = f"import os; os.chmod('/data', 0o700); os.chown('/data', {UID}, {UID})"
VOLUME_RECEIPT = ".onmyoji-legacy-volume-receipt"

# O contêiner de migração vê somente o volume legado em leitura e um staging descartável.
MIGRATE_DATA = """\
import os
from pathlib import Path
import shutil
import signal
import stat
import sys

signal.alarm(115)
uid, gid, windows = (int(value) for value in sys.argv[1:])

def finish(path, mode):
    if not windows:
        os.chmod(path, mode)
        os.chown(path, uid, gid)

def visit(source, destination):
    for entry in source.iterdir():
        info = entry.lstat()
        target = destination / entry.name
        if stat.S_ISDIR(info.st_mode):
            target.mkdir()
            visit(entry, target)
            finish(target, 0o700)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            handle = os.open(entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(handle, "rb") as old, target.open("xb") as new:
                shutil.copyfileobj(old, new, 1024 * 1024)
                new.flush()
                os.fsync(new.fileno())
            finish(target, 0o600 | (stat.S_IMODE(info.st_mode) & 0o100))
        else:
            raise ValueError("nonportable_data")

visit(Path("/legacy"), Path("/data"))
finish(Path("/data"), 0o700)
"""

BIND_PERMISSIONS = """\
import os
from pathlib import Path
import stat
import sys

uid, gid = (int(value) for value in sys.argv[1:])

def visit(directory):
    for entry in directory.iterdir():
        info = entry.lstat()
        if stat.S_ISDIR(info.st_mode):
            visit(entry)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            os.chown(entry, uid, gid, follow_symlinks=False)
    os.chown(directory, uid, gid, follow_symlinks=False)

visit(Path("/data"))
os.chown("/tmp", uid, gid, follow_symlinks=False)
"""

BIND_CHECK = 'import os; assert all(os.access(path, os.R_OK | os.W_OK | os.X_OK) for path in ("/data", "/tmp"))'

# Executado no contêiner, com o interpretador da imagem aprovada e os dados via stdin.
HTTP_BRIDGE = """\
import base64
import http.client
import json
import signal
import sys
import time

signal.alarm(12)
limit = 8 * 1024 * 1024
data = json.loads(sys.stdin.buffer.read(4 * ((limit + 2) // 3) + 128 * 1024 + 1))
body = base64.b64decode(data["body"], validate=True)
if len(body) > limit:
    raise ValueError("request_too_large")
connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=8)
try:
    for attempt in range(40):
        try:
            connection.connect()
            break
        except ConnectionRefusedError:
            if attempt == 39:
                raise
            time.sleep(0.1)
    connection.putrequest(data["method"], data["target"], skip_accept_encoding=True)
    for name, value in data["headers"]:
        connection.putheader(name, value)
    connection.putheader("Content-Length", str(len(body)))
    connection.endheaders(body)
    response = connection.getresponse()
    if not 200 <= response.status <= 599:
        raise ValueError("unsupported_response")
    payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("response_too_large")
    result = {
        "status": response.status,
        "headers": response.getheaders(),
        "body": base64.b64encode(payload).decode("ascii"),
    }
    output = json.dumps(result, separators=(",", ":")).encode("ascii")
    if len(output) > 4 * ((limit + 2) // 3) + 128 * 1024:
        raise ValueError("response_too_large")
    sys.stdout.buffer.write(output)
finally:
    connection.close()
"""


class BackendRuntimeError(ValueError):
    """Falha do runtime sem dados de requisição ou saída privada do contêiner."""


@dataclass(frozen=True)
class BackendResponse:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes


def validate_backend(image: str, command: Sequence[str]) -> None:
    """Exige um alias aprovado e argumentos limitados, sem interpretar shell.

    Lança BackendRuntimeError quando o alias ou os argumentos são inválidos.
    A aprovação do alias pela instância é verificada no runtime.
    """
    if not isinstance(image, str) or not ALIAS.fullmatch(image):
        raise BackendRuntimeError("Informe um alias de imagem de backend aprovado na instância.")
    if (
        not isinstance(command, (list, tuple)) or not 1 <= len(command) <= 32
        or any(not isinstance(arg, str) or len(arg) > 4096 or re.search(r"[\x00-\x1f\x7f]", arg) for arg in command)
        or not command[0].strip()
    ):
        raise BackendRuntimeError("Informe o executável e os argumentos do backend em uma lista válida.")


def _headers(values: Sequence[Sequence[str]] | Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    if isinstance(values, Mapping):
        values = tuple(values.items())
    if not isinstance(values, (list, tuple)) or len(values) > 128:
        raise BackendRuntimeError("Cabeçalhos do backend inválidos.")
    checked: list[tuple[str, str]] = []
    connection_headers: set[str] = set()
    length = 0
    for item in values:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise BackendRuntimeError("Cabeçalhos do backend inválidos.")
        name, value = item
        if not isinstance(name, str) or not isinstance(value, str) or not HEADER_NAME.fullmatch(name) or not HEADER_VALUE.fullmatch(value):
            raise BackendRuntimeError("Cabeçalhos do backend inválidos.")
        length += len(name) + len(value)
        if length > 32 * 1024:
            raise BackendRuntimeError("Cabeçalhos do backend excedem o limite.")
        if name.lower() == "connection":
            connection_headers.update(word.strip().lower() for word in value.split(","))
        checked.append((name, value))
    blocked = TRANSPORT_HEADERS | connection_headers
    return tuple((name, value) for name, value in checked if name.lower() not in blocked)


def _bind_source(value: str) -> str:
    # O Docker Desktop pode apresentar caminhos de unidades do Windows no formato Linux.
    for prefix in ("/run/desktop/mnt/host/", "/host_mnt/"):
        if value.startswith(prefix):
            value = value.removeprefix(prefix)
            value = value[0] + ":" + value[1:] if re.match(r"^[A-Za-z]/", value) else value
            break
    return os.path.normcase(value.replace("\\", "/")).replace("\\", "/").rstrip("/")


class BackendRuntime:
    """Gerencia o ciclo de vida de servidores Linux isolados por publicação.

    A imagem deve existir localmente com seu ID aprovado. Cada contêiner ativo
    recebe a versão do app em leitura e apenas os diretórios de dados do app.
    """

    def __init__(self, root: Path, data_dir: Path):
        self.root = root.resolve()
        self.data_dir = data_dir.resolve()
        if self.data_dir != self.root / MINIAPPS_STATE:
            raise BackendRuntimeError("A configuração do runtime deve ficar em shikigami-miniapps/.state/.")
        self.lock = threading.RLock()
        self.requests = threading.BoundedSemaphore(16)
        self.running: dict[tuple[str, str], str] = {}
        self.retired: set[tuple[str, str]] = set()
        self.frozen: set[str] = set()
        self.closed = False
        self._engine_confirmed = False
        self._rootless = False
        self._docker_executable: Path | None = None

    def _settings(self) -> dict:
        path = self.data_dir / "backend-images.toml"
        try:
            if path.resolve() != path or path.stat().st_size > 64 * 1024:
                raise ValueError
            return tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise BackendRuntimeError("Confira a configuração do runtime em backend-images.toml.") from None

    def _approved_images(self) -> dict[str, object]:
        images = self._settings().get("images")
        if not isinstance(images, dict):
            raise BackendRuntimeError("Configure as imagens aprovadas em backend-images.toml.")
        return images

    def authorize(self, image: str) -> str:
        """Retorna o ID imutável de um alias aprovado pelo operador da instância."""
        if not isinstance(image, str) or not ALIAS.fullmatch(image):
            raise BackendRuntimeError("Alias de imagem de backend inválido.")
        images = self._approved_images()
        if image not in images:
            raise BackendRuntimeError("A imagem de backend precisa de aprovação em backend-images.toml.") from None
        digest = images[image]
        if not isinstance(digest, str) or not IMAGE.fullmatch(digest):
            raise BackendRuntimeError("A imagem aprovada deve ser identificada pelo ID local sha256 completo.")
        return digest

    def publication_image(self, image: str) -> str:
        """Confere Docker e imagem local antes de ativar o código do backend."""
        digest = self.authorize(image)
        with self.lock:
            self._engine(refresh=True)
            self._installed(digest)
        return digest

    def check_backend(self, image: str | None = None) -> dict:
        """Lista aliases aprovados e verifica o Docker e a imagem pedida sem iniciar contêineres."""
        aliases = []
        docker_ready = False
        image_ready = None if image is None else False
        try:
            aliases = sorted(alias for alias, digest in self._approved_images().items()
                             if ALIAS.fullmatch(alias) and isinstance(digest, str) and IMAGE.fullmatch(digest))
            with self.lock:
                self._engine(refresh=True)
                docker_ready = True
                if image is not None:
                    self._installed(self.authorize(image))
                    image_ready = True
            message = "" if aliases else "Aprove uma imagem em backend-images.toml."
        except BackendRuntimeError as error:
            message = str(error)
        return {"approved_images": aliases, "docker_ready": docker_ready, "image_ready": image_ready, "message": message}

    def _resolve_docker(self) -> Path:
        configured = self._settings().get("docker_executable")
        if configured is not None:
            if not isinstance(configured, str) or not Path(configured).is_absolute():
                raise BackendRuntimeError("Informe o caminho absoluto do cliente Docker aprovado.")
            candidates = (Path(configured),)
        elif os.name == "nt":
            program_files = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files")
            candidates = (program_files / "Docker/Docker/resources/bin/docker.exe",)
        else:
            candidates = (Path("/usr/bin/docker"), Path("/usr/local/bin/docker"), Path("/bin/docker"))
        executable = next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)
        if executable is None:
            raise BackendRuntimeError("Instale o cliente Docker para atender Mini Apps com backend.")
        return executable

    def _process_command(self, args: tuple[str, ...]) -> list[str]:
        if self._docker_executable is None:
            self._docker_executable = self._resolve_docker()
        if os.name == "nt":
            endpoint = "npipe:////./pipe/docker_engine"
        else:
            rootless = Path(f"/run/user/{os.getuid()}/docker.sock")
            endpoint = "unix://" + (str(rootless) if rootless.is_socket() else "/var/run/docker.sock")
        config = self.root / MINIAPPS_TMP / "docker-client"
        return [str(self._docker_executable), "--config", str(config), "--host", endpoint, *args]

    def _docker(self, *args: str, payload: bytes | None = None, timeout: int = 15) -> tuple[int, bytes]:
        command = self._process_command(args)
        environment = {name: value for name, value in os.environ.items() if not name.startswith("DOCKER_")}
        limit = MAX_WIRE_BYTES if payload is not None else 128 * 1024
        output = bytearray()
        exceeded = threading.Event()
        try:
            with subprocess.Popen(
                command, stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            ) as process:
                def read_output():
                    try:
                        while chunk := process.stdout.read(64 * 1024):
                            output.extend(chunk)
                            if len(output) > limit:
                                exceeded.set()
                                process.kill()
                                return
                    except OSError:
                        pass

                def write_input():
                    try:
                        with process.stdin:
                            process.stdin.write(payload)
                    except OSError:
                        pass

                reader = threading.Thread(target=read_output, daemon=True)
                reader.start()
                writer = None
                if payload is not None:
                    writer = threading.Thread(target=write_input, daemon=True)
                    writer.start()
                try:
                    code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise BackendRuntimeError("O backend excedeu o tempo limite.") from None
                finally:
                    reader.join()
                    if writer is not None:
                        writer.join()
        except OSError:
            raise BackendRuntimeError("Não foi possível acessar o serviço Docker local.") from None
        if exceeded.is_set():
            raise BackendRuntimeError("A saída do backend excede o limite.")
        return code, bytes(output)

    def _names(self, app_id: str, release_id: str) -> tuple[str, str, str]:
        if not all(isinstance(value, str) and RESOURCE_ID.fullmatch(value) for value in (app_id, release_id)):
            raise BackendRuntimeError("Identificador de backend inválido.")
        workspace = os.path.normcase(str(self.root))
        owner = sha256(f"{workspace}\0{app_id}".encode("utf-8")).hexdigest()
        release = sha256(f"{owner}\0{release_id}".encode("utf-8")).hexdigest()
        return f"onmyoji-miniapp-{release[:40]}", f"onmyoji-miniapp-data-{owner[:40]}", release

    def _inspect(self, resource: str, name: str, template: str) -> dict | None:
        code, output = self._docker(resource, "inspect", "--format", template, name)
        if code:
            return None
        try:
            info = json.loads(output)
            if not isinstance(info, dict):
                raise ValueError
            return info
        except (UnicodeError, ValueError):
            raise BackendRuntimeError("O Docker retornou metadados inválidos.") from None

    def _engine(self, *, refresh: bool = False) -> None:
        if self._engine_confirmed and not refresh:
            return
        self._engine_confirmed = False
        code, output = self._docker(
            "info", "--format",
            "{{.OSType}} {{.MemoryLimit}} {{.SwapLimit}} {{.CPUCfsQuota}} {{.PidsLimit}} {{json .SecurityOptions}}",
        )
        fields = output.split(maxsplit=5)
        if code or len(fields) != 6 or fields[:5] != [b"linux", b"true", b"true", b"true", b"true"]:
            raise BackendRuntimeError("Use o Docker local no modo Linux com limites de CPU, memória e processos.")
        try:
            security = json.loads(fields[5]) or []
            self._rootless = any(option.split(",", 1)[0] == "name=rootless" for option in security)
        except (AttributeError, TypeError, ValueError):
            raise BackendRuntimeError("O Docker retornou opções de isolamento inválidas.") from None
        self._engine_confirmed = True

    def _bind_user(self) -> tuple[int, int]:
        if os.name == "nt":
            return UID, UID
        if self._rootless:
            # O UID zero do namespace rootless corresponde ao usuário não privilegiado do daemon.
            return 0, 0
        if os.geteuid() != 0:
            return os.geteuid(), os.getegid()
        return UID, UID

    def _image(self, image: str, expected_image: str | None) -> str:
        digest = self.authorize(image)
        if expected_image is not None and digest != expected_image:
            raise BackendRuntimeError("A aprovação da imagem mudou. Publique uma versão com a imagem aprovada atual.")
        return digest

    def _installed(self, digest: str) -> None:
        installed = self._inspect("image", digest, INSPECT_IMAGE)
        if installed is None or installed.get("id") != digest:
            raise BackendRuntimeError("A imagem aprovada não está disponível no Docker local.")
        if set(installed.get("volumes") or {}) - {"/app", "/data", "/tmp"}:
            raise BackendRuntimeError("A imagem aprovada declara volumes incompatíveis com o backend isolado.")

    @staticmethod
    def _owned_volume(name: str, info: dict) -> bool:
        return (
            info.get("driver") == "local" and not info.get("options")
            and (info.get("labels") or {}).get(APP_LABEL) == name.removeprefix("onmyoji-miniapp-data-")
        )

    def _prepare_volume(self, name: str, image: str) -> str:
        owner = name.removeprefix("onmyoji-miniapp-data-")
        info = self._inspect("volume", name, INSPECT_VOLUME)
        if info is None:
            code, _ = self._docker("volume", "create", "--driver=local", "--label", f"{APP_LABEL}={owner}", name)
            if code:
                raise BackendRuntimeError("Não foi possível criar o volume do backend.")
            info = self._inspect("volume", name, INSPECT_VOLUME)
        if info is None or not self._owned_volume(name, info):
            raise BackendRuntimeError("O volume do backend está ocupado por um recurso incompatível.")
        mount = f"type=volume,source={name},target=/data,volume-nocopy"
        code, _ = self._docker(
            "run", "--rm", *HARDENING, "--cap-add=CHOWN", "--cap-add=FOWNER",
            "--user=0:0", "--mount", mount, "--entrypoint", "python3",
            image, "-I", "-c", INIT_DATA,
        )
        if code:
            raise BackendRuntimeError("O runtime não conseguiu preparar os dados do backend.")
        return mount

    @staticmethod
    def _directory(path: Path, label: str) -> Path:
        try:
            if path.resolve(strict=True) == path and path.is_dir() and not any(char in str(path) for char in ',\r\n"'):
                return path
        except (OSError, RuntimeError):
            pass
        raise BackendRuntimeError(f"Diretório de {label} do backend inválido ou indisponível.")

    def _runtime_path(self, path: Path, name: str) -> Path:
        try:
            relative = path.relative_to(self.root / APPS_DIRECTORY)
            if len(relative.parts) == 2 and relative.name == name and SLUG_PATTERN.fullmatch(relative.parent.name):
                return self._directory(path, name)
        except ValueError:
            pass
        raise BackendRuntimeError(f"O diretório de {name} deve pertencer à Mini App na instância.")

    @staticmethod
    def _bind(path: Path, target: str, *, readonly: bool = False) -> str:
        return f"type=bind,source={path},target={target}" + (",readonly" if readonly else "")

    def _migration_dir(self, *, persistent: bool) -> Path:
        directory = (
            self.root / (MINIAPPS_STATE if persistent else MINIAPPS_TMP) / "legacy-data"
        )
        if directory.resolve() != directory:
            raise BackendRuntimeError("O diretório de migração de dados precisa ser local.")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return directory

    def _save_migration(self, marker: Path, stage: str | None, *, complete: bool) -> None:
        temp_dir = self._migration_dir(persistent=False)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=temp_dir, delete=False) as file:
            temp = Path(file.name)
            json.dump({"stage": stage, "complete": complete}, file)
            file.flush()
            os.fsync(file.fileno())
        try:
            temp.replace(marker)
        finally:
            temp.unlink(missing_ok=True)

    def _read_migration(self, marker: Path) -> dict | None:
        if marker.resolve() != marker:
            raise BackendRuntimeError("O registro de migração do backend precisa ser local.")
        try:
            with marker.open("rb") as file:
                state = json.loads(file.read(512))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise BackendRuntimeError("O registro de migração dos dados do backend é inválido.") from None
        if (
            not isinstance(state, dict) or set(state) != {"stage", "complete"} or type(state["complete"]) is not bool
            or (not state["complete"] or state["stage"] is not None) and (
                not isinstance(state["stage"], str) or not re.fullmatch(r"legacy-[a-z0-9_]{8}", state["stage"])
            )
        ):
            raise BackendRuntimeError("O registro de migração dos dados do backend é inválido.")
        return state

    @staticmethod
    def _matches_receipt(path: Path, stage: str | None) -> bool:
        return (
            stage is not None and path.is_file() and path.resolve() == path
            and path.stat().st_size == len(stage) and path.read_bytes() == stage.encode("ascii")
        )

    def _commit_migration(self, marker: Path, destination: Path, stage: Path) -> None:
        receipt = destination / VOLUME_RECEIPT
        if stage.exists():
            self._directory(stage, "staging")
            if any(destination.iterdir()):
                raise BackendRuntimeError("A área de dados do app já contém arquivos. Confira os dados legados.")
            destination.rmdir()
            try:
                stage.replace(destination)
            except OSError:
                destination.mkdir(mode=0o700, exist_ok=True)
                raise
        if not self._matches_receipt(receipt, stage.name):
            raise BackendRuntimeError("Não foi possível confirmar a cópia dos dados legados.")
        self._save_migration(marker, stage.name, complete=True)
        receipt.unlink()

    def _quiesce_volume(self, volume: str) -> None:
        code, output = self._docker(
            "container", "ls", "--no-trunc", "--filter", f"volume={volume}", "--format", "{{.ID}}",
        )
        if code:
            raise BackendRuntimeError("Não foi possível identificar servidores ativos nos dados do backend.")
        for line in output.splitlines():
            identifier = line.decode("ascii", errors="replace")
            info = self._inspect("container", identifier, INSPECT_CONTAINER) if DOCKER_ID.fullmatch(identifier) else None
            owner = (info.get("labels") or {}).get(APP_LABEL) if info else None
            if (
                info is None or info.get("id") != identifier or not isinstance(owner, str) or not DOCKER_ID.fullmatch(owner)
                or info.get("name") != f"/onmyoji-miniapp-{owner[:40]}"
                or info.get("user") != f"{UID}:{UID}" or (info.get("host") or {}).get("NetworkMode") != "none"
                or not any(mount.get("Type") == "volume" and mount.get("Name") == volume
                           and mount.get("Destination") == "/data" for mount in info.get("mounts") or [])
            ):
                raise BackendRuntimeError("Outro contêiner usa os dados legados. Pause-o antes de migrar.")
            self._remove_owned(info, owner, graceful=True)
            self.running = {key: value for key, value in self.running.items() if value != identifier}

    def _import_volume(self, volume: str, digest: str, data_path: Path, marker: Path) -> None:
        if any(data_path.iterdir()):
            raise BackendRuntimeError("A área de dados do app já contém arquivos. Confira os dados legados.")
        self._installed(digest)
        self._quiesce_volume(volume)
        hidden = self._migration_dir(persistent=False)
        stage = Path(tempfile.mkdtemp(prefix="legacy-", dir=hidden))
        journaled = False
        try:
            uid, gid = self._bind_user()
            code, _ = self._docker(
                "run", "--rm", *HARDENING, "--cap-add=DAC_OVERRIDE", "--cap-add=CHOWN", "--cap-add=FOWNER",
                "--user=0:0", "--mount", f"type=volume,source={volume},target=/legacy,readonly,volume-nocopy",
                "--mount", self._bind(stage, "/data"), "--entrypoint", "python3", digest,
                "-I", "-c", MIGRATE_DATA, str(uid), str(gid), str(int(os.name == "nt")), timeout=120,
            )
            if code:
                raise BackendRuntimeError("Não foi possível copiar os dados legados para a Mini App.")
            with (stage / VOLUME_RECEIPT).open("x", encoding="ascii") as receipt:
                receipt.write(stage.name)
                receipt.flush()
                os.fsync(receipt.fileno())
            self._save_migration(marker, stage.name, complete=False)
            journaled = True
            self._commit_migration(marker, data_path, stage)
        finally:
            if not journaled and stage.resolve() == stage and stage.is_dir():
                shutil.rmtree(stage, ignore_errors=True)

    def prepare_data(
        self, app_id: str, release_id: str, data_path: Path, image: str, *,
        expected_image: str | None = None, migrate_legacy: bool = True,
    ) -> None:
        """Importa uma vez o volume anterior, preservando seu conteúdo no Docker.

        Lança BackendRuntimeError se os dados existentes conflitarem com a migração
        ou se a origem não puder ser confirmada e pausada com segurança.
        """
        with self.lock:
            if not migrate_legacy:
                return
            self._runtime_path(data_path, "data")
            _, volume, _ = self._names(app_id, release_id)
            marker = self._migration_dir(persistent=True) / (volume + ".json")
            try:
                state = self._read_migration(marker)
                if state is not None:
                    receipt = data_path / VOLUME_RECEIPT
                    if state["complete"]:
                        if self._matches_receipt(receipt, state["stage"]):
                            receipt.unlink()
                        return
                    stage = self._migration_dir(persistent=False) / state["stage"]
                    if stage.exists() or receipt.exists():
                        self._commit_migration(marker, data_path, stage)
                        return
                digest = self._image(image, expected_image)
                self._engine()
                info = self._inspect("volume", volume, INSPECT_VOLUME)
                if info is not None:
                    if not self._owned_volume(volume, info):
                        raise BackendRuntimeError("O volume legado está ocupado por um recurso incompatível.")
                    self._import_volume(volume, digest, data_path, marker)
                else:
                    if self._docker("info", "--format", "{{.OSType}}")[0]:
                        raise BackendRuntimeError("Não foi possível consultar os dados legados no Docker local.")
                    self._save_migration(marker, None, complete=True)
            except (OSError, UnicodeError):
                raise BackendRuntimeError("Não foi possível preparar os dados do backend na instância.") from None

    def _bind_mounts(self, data_path: Path, tmp_path: Path, digest: str, user: str) -> tuple[str, str]:
        mounts = ("--mount", self._bind(data_path, "/data"), "--mount", self._bind(tmp_path, "/tmp"))
        if os.name != "nt" and not self._rootless and os.geteuid() == 0:
            code, _ = self._docker(
                "run", "--rm", *HARDENING, "--cap-add=DAC_OVERRIDE", "--cap-add=CHOWN",
                "--user=0:0", *mounts, "--entrypoint", "python3", digest,
                "-I", "-c", BIND_PERMISSIONS, str(UID), str(UID),
            )
            if code:
                raise BackendRuntimeError("Não foi possível atribuir os diretórios ao usuário do backend.")
        code, _ = self._docker(
            "run", "--rm", *HARDENING, "--user", user, *mounts, "--entrypoint", "python3", digest,
            "-I", "-c", BIND_CHECK,
        )
        if code:
            raise BackendRuntimeError("O usuário isolado não tem acesso aos diretórios de dados do backend.")
        return mounts[1], mounts[3]

    @staticmethod
    def _matching_bind(mount: dict, path: Path, *, writable: bool) -> bool:
        return (
            mount.get("Type") == "bind" and mount.get("RW") is writable
            and _bind_source(mount.get("Source", "")) == _bind_source(str(path))
        )

    def _matches(self, info: dict, digest: str, release: Path, volume: str, specification: str, user: str,
                 data_path: Path | None, tmp_path: Path | None) -> bool:
        host = info.get("host") or {}
        mounts = {item.get("Destination"): item for item in info.get("mounts") or []}
        data, app = mounts.get("/data", {}), mounts.get("/app", {})
        if data_path is None:
            data_matches = data.get("Type") == "volume" and data.get("Name") == volume and data.get("RW") is True
        else:
            data_matches = self._matching_bind(data, data_path, writable=True) and self._matching_bind(
                mounts.get("/tmp", {}), tmp_path, writable=True,
            )
        return (
            info.get("image") == digest and info.get("user") == user
            and (info.get("labels") or {}).get(SPEC_LABEL) == specification
            and host.get("NetworkMode") == "none" and host.get("ReadonlyRootfs") is True
            and host.get("Privileged") is False and not host.get("CapAdd")
            and "ALL" in (host.get("CapDrop") or [])
            and (host.get("SecurityOpt") or []) in (
                ["no-new-privileges"], ["no-new-privileges=true"], ["no-new-privileges:true"],
            )
            and not host.get("PortBindings") and not host.get("Devices")
            and host.get("IpcMode") == "private" and host.get("PidMode") in ("", "private")
            and host.get("Memory") == MEMORY_BYTES and host.get("MemorySwap") == MEMORY_BYTES
            and host.get("NanoCpus") == 1_000_000_000 and host.get("PidsLimit") == 64
            and set(mounts) <= {"/app", "/data", "/tmp"} and set(mounts) >= {"/app", "/data"}
            and self._matching_bind(app, release, writable=False) and data_matches
        )

    def _remove_owned(self, info: dict, owner: str, *, graceful: bool = False) -> None:
        identifier = info.get("id", "")
        if (info.get("labels") or {}).get(APP_LABEL) != owner or not DOCKER_ID.fullmatch(identifier):
            raise BackendRuntimeError("O nome do contêiner do backend está ocupado.")
        if graceful and info.get("running") and self._docker("stop", "--time", "8", identifier, timeout=12)[0]:
            raise BackendRuntimeError("Não foi possível pausar o contêiner do backend.")
        command = ("rm", identifier) if graceful else ("rm", "--force", identifier)
        code, _ = self._docker(*command)
        if code:
            raise BackendRuntimeError("Não foi possível retirar o contêiner do backend.")

    def _ensure(self, app_id: str, release_id: str, directory: Path, image: str, command: Sequence[str],
                expected_image: str | None, data_path: Path | None, tmp_path: Path | None, migrate_legacy: bool) -> str:
        key = (app_id, release_id)
        if self.closed or key in self.retired:
            raise BackendRuntimeError("A versão do backend foi retirada.")
        if app_id in self.frozen:
            raise BackendRuntimeError("Os dados do backend estão em manutenção.")
        digest = self._image(image, expected_image)
        name, volume, owner = self._names(app_id, release_id)
        self._engine()
        specification_fields = [digest, str(directory), list(command), HARDENING, "1"]
        uid, gid = (UID, UID)
        if data_path is not None:
            uid, gid = self._bind_user()
            specification_fields.extend((str(data_path), str(tmp_path), uid, gid))
            self.prepare_data(app_id, release_id, data_path, image, expected_image=expected_image, migrate_legacy=migrate_legacy)
        user = f"{uid}:{gid}"
        specification = sha256(json.dumps(specification_fields).encode("utf-8")).hexdigest()
        info = self._inspect("container", name, INSPECT_CONTAINER)
        if info is not None:
            identifier = info.get("id", "")
            if (info.get("labels") or {}).get(APP_LABEL) != owner or not DOCKER_ID.fullmatch(identifier):
                raise BackendRuntimeError("O nome do contêiner do backend está ocupado.")
            if self._matches(info, digest, directory, volume, specification, user, data_path, tmp_path):
                if not info.get("running") and self._docker("start", identifier)[0]:
                    raise BackendRuntimeError("O contêiner do backend não iniciou.")
                self.running[key] = identifier
                return identifier
            self._remove_owned(info, owner, graceful=data_path is not None)
        self._installed(digest)
        if data_path is None:
            mounts = (
                "--mount", self._prepare_volume(volume, digest),
                "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777",
            )
        else:
            data, scratch = self._bind_mounts(data_path, tmp_path, digest, user)
            mounts = ("--mount", data, "--mount", scratch)
        if self.closed:
            raise BackendRuntimeError("O runtime de backends está encerrando.")
        code, output = self._docker(
            "run", "--detach", "--init", *HARDENING, "--user", user,
            "--name", name, "--label", f"{APP_LABEL}={owner}", "--label", f"{SPEC_LABEL}={specification}",
            "--mount", self._bind(directory, "/app", readonly=True), *mounts,
            "--workdir", "/app", "--env", f"PORT={PORT}", "--env", "HOST=127.0.0.1",
            "--env", "ONMYOJI_APP_DATA=/data", "--entrypoint", command[0], digest, *command[1:],
        )
        identifier = output.strip().decode("ascii", errors="replace")
        if code or not DOCKER_ID.fullmatch(identifier):
            raise BackendRuntimeError("O contêiner do backend não iniciou.")
        self.running[key] = identifier
        if self.closed:
            if not self._docker("rm", "--force", identifier, timeout=3)[0]:
                self.running.pop(key, None)
            raise BackendRuntimeError("O runtime de backends está encerrando.")
        return identifier

    def request(
        self, app_id: str, release_id: str, directory: Path, image: str, command: Sequence[str],
        method: str, target: str, headers: Sequence[Sequence[str]] | Mapping[str, str], body: bytes,
        *, expected_image: str | None = None, data_path: Path | None = None, tmp_path: Path | None = None,
        migrate_legacy: bool = True,
    ) -> BackendResponse:
        """Envia HTTP somente à interface interna do contêiner e limita os dados.

        Lança BackendRuntimeError quando a publicação ou o backend está indisponível,
        ou quando a requisição ou resposta não atende ao contrato HTTP.
        """
        validate_backend(image, command)
        self._directory(directory, "versão")
        if data_path is not None or tmp_path is not None:
            if data_path is None or tmp_path is None or data_path.parent != tmp_path.parent:
                raise BackendRuntimeError("Informe os diretórios de dados e temporários da mesma Mini App.")
            self._runtime_path(data_path, "data")
            self._runtime_path(tmp_path, "tmp")
        if (
            method not in METHODS or not isinstance(target, str) or not target.startswith("/")
            or target.startswith("//") or len(target) > 8192 or not target.isascii() or re.search(r"[\x00-\x20\x7f\\#]", target)
            or not isinstance(body, bytes) or len(body) > MAX_BODY_BYTES
        ):
            raise BackendRuntimeError("Requisição HTTP do backend inválida ou acima do limite.")
        payload = json.dumps({
            "method": method, "target": target, "headers": _headers(headers), "body": base64.b64encode(body).decode("ascii"),
        }, separators=(",", ":")).encode("ascii")
        if len(payload) > MAX_WIRE_BYTES:
            raise BackendRuntimeError("Requisição HTTP do backend acima do limite.")
        if not self.requests.acquire(blocking=False):
            raise BackendRuntimeError("O runtime está atendendo o limite de requisições simultâneas.")
        try:
            with self.lock:
                identifier = self._ensure(
                    app_id, release_id, directory, image, command, expected_image, data_path, tmp_path, migrate_legacy,
                )
            code, output = self._docker("exec", "--interactive", identifier, "python3", "-I", "-c", HTTP_BRIDGE, payload=payload)
        finally:
            self.requests.release()
        if code:
            raise BackendRuntimeError("O backend não respondeu na porta HTTP interna.")
        try:
            result = json.loads(output)
            status = result["status"]
            response = base64.b64decode(result["body"], validate=True)
            response_headers = _headers(result["headers"])
            if type(status) is not int or not 200 <= status <= 599 or len(response) > MAX_BODY_BYTES:
                raise ValueError
        except (binascii.Error, KeyError, TypeError, UnicodeError, ValueError):
            raise BackendRuntimeError("Resposta HTTP do backend inválida ou acima do limite.") from None
        return BackendResponse(status, response_headers, response)

    def _stop_version(self, app_id: str, release_id: str, *, retire: bool) -> None:
        with self.lock:
            name, _, owner = self._names(app_id, release_id)
            key = (app_id, release_id)
            if retire:
                self.retired.add(key)
            info = self._inspect("container", name, INSPECT_CONTAINER)
            if info is not None:
                self._remove_owned(info, owner, graceful=not retire)
            elif self._docker("info", "--format", "{{.OSType}}")[0]:
                raise BackendRuntimeError("Não foi possível consultar o contêiner no Docker local.")
            self.running.pop(key, None)

    def pause(self, app_id: str, release_id: str) -> None:
        """Encerra o backend com prazo de graça e permite reabrir a mesma versão."""
        self._stop_version(app_id, release_id, retire=False)

    def retire(self, app_id: str, release_id: str) -> None:
        """Retira o contêiner de uma versão e conserva os dados persistentes do app."""
        self._stop_version(app_id, release_id, retire=True)

    @contextmanager
    def data_access(
        self, app_id: str, release_id: str, data_path: Path, image: str, *,
        expected_image: str | None = None, migrate_legacy: bool = True,
    ):
        """Mantém a Mini App pausada durante leituras ou substituições no host.

        Lança BackendRuntimeError se o app já estiver em manutenção ou se o
        contêiner não puder ser identificado e pausado.
        """
        with self.lock:
            self._runtime_path(data_path, "data")
            if app_id in self.frozen:
                raise BackendRuntimeError("Os dados do backend já estão em manutenção.")
            self.pause(app_id, release_id)
            self.prepare_data(app_id, release_id, data_path, image, expected_image=expected_image, migrate_legacy=migrate_legacy)
            self.frozen.add(app_id)
        try:
            yield
        finally:
            with self.lock:
                self.frozen.discard(app_id)

    def close(self) -> None:
        """Encerra os contêineres atendidos por este processo, preservando seus volumes."""
        self.closed = True
        if not self.lock.acquire(timeout=1):
            return
        try:
            identifiers = tuple(dict.fromkeys(self.running.values()))
            if identifiers and not self._docker("rm", "--force", *identifiers, timeout=3)[0]:
                self.running.clear()
        except BackendRuntimeError:
            pass
        finally:
            self.lock.release()
