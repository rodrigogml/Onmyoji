"""Executa backends HTTP de Mini Apps em contêineres locais sem rede externa."""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import tomllib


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
    '{"id":{{json .Id}},"image":{{json .Image}},"labels":{{json .Config.Labels}},'
    '"user":{{json .Config.User}},"running":{{json .State.Running}},'
    '"host":{{json .HostConfig}},"mounts":{{json .Mounts}}}'
)
INSPECT_VOLUME = '{"driver":{{json .Driver}},"labels":{{json .Labels}},"options":{{json .Options}}}'
INSPECT_IMAGE = '{"id":{{json .Id}},"volumes":{{json .Config.Volumes}}}'
INIT_DATA = f"import os; os.chmod('/data', 0o700); os.chown('/data', {UID}, {UID})"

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
    recebe somente a versão do app em leitura e seu próprio volume gravável.
    """

    def __init__(self, root: Path, data_dir: Path):
        self.root = root.resolve()
        self.data_dir = data_dir.resolve()
        if not self.data_dir.is_relative_to(self.root / "configs"):
            raise BackendRuntimeError("A configuração do runtime deve ficar em configs/.")
        self.lock = threading.RLock()
        self.requests = threading.BoundedSemaphore(16)
        self.running: dict[tuple[str, str], str] = {}
        self.retired: set[tuple[str, str]] = set()
        self.closed = False
        self._engine_confirmed = False
        self._docker_executable: Path | None = None

    def _settings(self) -> dict:
        path = self.data_dir / "backend-images.toml"
        try:
            if path.resolve() != path or path.stat().st_size > 64 * 1024:
                raise ValueError
            return tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise BackendRuntimeError("Confira a configuração do runtime em backend-images.toml.") from None

    def authorize(self, image: str) -> str:
        """Retorna o ID imutável de um alias aprovado pelo operador da instância."""
        if not isinstance(image, str) or not ALIAS.fullmatch(image):
            raise BackendRuntimeError("Alias de imagem de backend inválido.")
        images = self._settings().get("images")
        if not isinstance(images, dict) or image not in images:
            raise BackendRuntimeError("A imagem de backend precisa de aprovação em backend-images.toml.") from None
        digest = images[image]
        if not isinstance(digest, str) or not IMAGE.fullmatch(digest):
            raise BackendRuntimeError("A imagem aprovada deve ser identificada pelo ID local sha256 completo.")
        return digest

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
        config = self.root / "tmp" / "daemon" / "mini-apps" / "docker-client"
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

    def _prepare_data(self, name: str, image: str) -> str:
        owner = name.removeprefix("onmyoji-miniapp-data-")
        info = self._inspect("volume", name, INSPECT_VOLUME)
        if info is None:
            code, _ = self._docker("volume", "create", "--driver=local", "--label", f"{APP_LABEL}={owner}", name)
            if code:
                raise BackendRuntimeError("Não foi possível criar o volume do backend.")
            info = self._inspect("volume", name, INSPECT_VOLUME)
        if (
            info is None or info.get("driver") != "local" or info.get("options")
            or (info.get("labels") or {}).get(APP_LABEL) != owner
        ):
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
    def _matches(info: dict, digest: str, release: Path, volume: str, specification: str) -> bool:
        host = info.get("host") or {}
        mounts = {item.get("Destination"): item for item in info.get("mounts") or []}
        data, app = mounts.get("/data", {}), mounts.get("/app", {})
        return (
            info.get("image") == digest and info.get("user") == f"{UID}:{UID}"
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
            and app.get("Type") == "bind" and app.get("RW") is False
            and _bind_source(app.get("Source", "")) == _bind_source(str(release))
            and data.get("Type") == "volume" and data.get("Name") == volume and data.get("RW") is True
        )

    def _remove_owned(self, info: dict, owner: str) -> None:
        identifier = info.get("id", "")
        if (info.get("labels") or {}).get(APP_LABEL) != owner or not DOCKER_ID.fullmatch(identifier):
            raise BackendRuntimeError("O nome do contêiner do backend está ocupado.")
        code, _ = self._docker("rm", "--force", identifier)
        if code:
            raise BackendRuntimeError("Não foi possível retirar o contêiner do backend.")

    def _ensure(self, app_id: str, release_id: str, directory: Path, image: str, command: Sequence[str],
                expected_image: str | None) -> str:
        key = (app_id, release_id)
        if self.closed or key in self.retired:
            raise BackendRuntimeError("A versão do backend foi retirada.")
        digest = self.authorize(image)
        if expected_image is not None and digest != expected_image:
            raise BackendRuntimeError("A aprovação da imagem mudou. Publique uma versão com a imagem aprovada atual.")
        name, volume, owner = self._names(app_id, release_id)
        specification = sha256(json.dumps([digest, str(directory), list(command), HARDENING, "1"]).encode("utf-8")).hexdigest()
        if not self._engine_confirmed:
            code, output = self._docker(
                "info", "--format", "{{.OSType}} {{.MemoryLimit}} {{.SwapLimit}} {{.CPUCfsQuota}} {{.PidsLimit}}",
            )
            if code or output.split() != [b"linux", b"true", b"true", b"true", b"true"]:
                raise BackendRuntimeError("Use o Docker local no modo Linux com limites de CPU, memória e processos.")
            self._engine_confirmed = True
        info = self._inspect("container", name, INSPECT_CONTAINER)
        if info is not None:
            identifier = info.get("id", "")
            if (info.get("labels") or {}).get(APP_LABEL) != owner or not DOCKER_ID.fullmatch(identifier):
                raise BackendRuntimeError("O nome do contêiner do backend está ocupado.")
            if self._matches(info, digest, directory, volume, specification):
                if not info.get("running") and self._docker("start", identifier)[0]:
                    raise BackendRuntimeError("O contêiner do backend não iniciou.")
                self.running[key] = identifier
                return identifier
            self._remove_owned(info, owner)
        installed = self._inspect("image", digest, INSPECT_IMAGE)
        if installed is None or installed.get("id") != digest:
            raise BackendRuntimeError("A imagem aprovada não está disponível no Docker local.")
        if set(installed.get("volumes") or {}) - {"/app", "/data", "/tmp"}:
            raise BackendRuntimeError("A imagem aprovada declara volumes incompatíveis com o backend isolado.")
        mount = self._prepare_data(volume, digest)
        if self.closed:
            raise BackendRuntimeError("O runtime de backends está encerrando.")
        source = f"type=bind,source={directory},target=/app,readonly"
        code, output = self._docker(
            "run", "--detach", "--init", *HARDENING, "--user", f"{UID}:{UID}",
            "--name", name, "--label", f"{APP_LABEL}={owner}", "--label", f"{SPEC_LABEL}={specification}",
            "--mount", source, "--mount", mount, "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777",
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
        *, expected_image: str | None = None,
    ) -> BackendResponse:
        """Envia HTTP somente à interface interna do contêiner e limita os dados.

        Lança BackendRuntimeError quando a publicação ou o backend está indisponível,
        ou quando a requisição ou resposta não atende ao contrato HTTP.
        """
        validate_backend(image, command)
        try:
            resolved = directory.resolve(strict=True)
        except OSError:
            raise BackendRuntimeError("Diretório da versão do backend indisponível.") from None
        if resolved != directory or not directory.is_dir() or any(char in str(directory) for char in ',\r\n"'):
            raise BackendRuntimeError("Diretório da versão do backend inválido.")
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
                identifier = self._ensure(app_id, release_id, directory, image, command, expected_image)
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

    def retire(self, app_id: str, release_id: str) -> None:
        """Retira o contêiner de uma versão e conserva os dados persistentes do app."""
        with self.lock:
            name, _, owner = self._names(app_id, release_id)
            key = (app_id, release_id)
            self.retired.add(key)
            info = self._inspect("container", name, INSPECT_CONTAINER)
            if info is not None:
                self._remove_owned(info, owner)
            elif self._docker("info", "--format", "{{.OSType}}")[0]:
                raise BackendRuntimeError("Não foi possível consultar o contêiner no Docker local.")
            self.running.pop(key, None)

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
