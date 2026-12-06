import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import signal
import sys
import threading

import pytest

from onmyoji_daemon.miniapp_catalog import runtime


IMAGE_ID = "sha256:" + "a" * 64
CONTAINER_ID = "b" * 64


class DockerFixture:
    def __init__(self):
        self.calls = []
        self.container = None
        self.volume = None
        self.extra_volumes = None
        self.engine = b"linux true true true true []\n"
        self.reply = {"status": 201, "headers": [["Content-Type", "text/plain"]], "body": "b2s="}
        self.legacy_content = b"legacy-data"

    def __call__(self, *args, payload=None, timeout=15):
        self.calls.append((args, payload))
        if args[0] == "info":
            return 0, self.engine
        if args[:2] == ("image", "inspect"):
            return 0, json.dumps({"id": IMAGE_ID, "volumes": self.extra_volumes}).encode()
        if args[:2] == ("volume", "inspect"):
            return self.metadata(self.volume)
        if args[:2] == ("volume", "create"):
            label = args[4].split("=", 1)[1]
            self.volume = {"driver": "local", "labels": {runtime.APP_LABEL: label}, "options": None}
            return 0, args[-1].encode()
        if args[:2] == ("container", "inspect"):
            return self.metadata(self.container)
        if args[:2] == ("container", "ls"):
            running = self.container is not None and self.container["running"]
            return 0, CONTAINER_ID.encode() if running else b""
        if args[:2] == ("run", "--rm"):
            if runtime.MIGRATE_DATA in args:
                mount = next(value for value in args if value.startswith("type=bind,") and value.endswith("target=/data"))
                destination = Path(mount.removeprefix("type=bind,source=").removesuffix(",target=/data"))
                (destination / "saved.txt").write_bytes(self.legacy_content)
            return 0, b""
        if args[:2] == ("run", "--detach"):
            self.set_container(args)
            return 0, CONTAINER_ID.encode()
        if args[0] == "start":
            self.container["running"] = True
            return 0, CONTAINER_ID.encode()
        if args[0] == "stop":
            self.container["running"] = False
            return 0, CONTAINER_ID.encode()
        if args[0] == "exec":
            return 0, json.dumps(self.reply).encode()
        if args[0] == "rm":
            self.container = None
            return 0, CONTAINER_ID.encode()
        pytest.fail(f"Operação Docker inesperada {args[:2]}")

    @staticmethod
    def metadata(value):
        return (0, json.dumps(value).encode()) if value is not None else (1, b"")

    def set_container(self, args):
        labels = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--label")
        mounts = []
        for index, word in enumerate(args):
            if word != "--mount":
                continue
            mount_type, source, destination, *options = args[index + 1].split(",")
            mount = {"Type": mount_type.removeprefix("type="), "Destination": destination.removeprefix("target="), "RW": "readonly" not in options}
            mount["Name" if mount["Type"] == "volume" else "Source"] = source.removeprefix("source=")
            mounts.append(mount)
        self.container = {
            "id": CONTAINER_ID, "image": IMAGE_ID, "labels": labels, "running": True,
            "name": "/" + args[args.index("--name") + 1], "user": args[args.index("--user") + 1],
            "host": {
                "NetworkMode": "none", "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges=true"], "IpcMode": "private", "PidMode": "",
                "Memory": 256 * 1024 * 1024, "MemorySwap": 256 * 1024 * 1024, "NanoCpus": 1_000_000_000,
                "PidsLimit": 64,
            },
            "mounts": mounts,
        }


@pytest.fixture
def isolated_backend(tmp_path, monkeypatch):
    data_dir = tmp_path / "shikigami-miniapps/.state"
    data_dir.mkdir(parents=True)
    (data_dir / "backend-images.toml").write_text(f'[images]\npython = "{IMAGE_ID}"\n', encoding="utf-8")
    publication = (tmp_path / "release").resolve()
    publication.mkdir()
    app_runtime = runtime.BackendRuntime(tmp_path, data_dir)
    docker = DockerFixture()
    monkeypatch.setattr(app_runtime, "_docker", docker)
    return app_runtime, publication, docker


def canonical_paths(app_runtime):
    root = app_runtime.root / "shikigami-miniapps" / "app"
    data, scratch = root / "data", root / "tmp"
    data.mkdir(parents=True)
    scratch.mkdir()
    return data, scratch


def test_backend_check_lists_aliases_and_verifies_local_image_without_starting(isolated_backend):
    app_runtime, _, docker = isolated_backend

    assert app_runtime.check_backend() == {
        "approved_images": ["python"], "docker_ready": True, "image_ready": None, "message": "",
    }
    assert app_runtime.check_backend("python")["image_ready"] is True
    rejected = app_runtime.check_backend("outra")
    assert rejected["docker_ready"] and not rejected["image_ready"]
    assert "aprovação" in rejected["message"]
    assert app_runtime.publication_image("python") == IMAGE_ID
    assert docker.container is None


def test_backend_transports_http_internally_and_reuses_hardened_container(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    headers = [("Accept", "text/plain"), ("Host", "portal.test"), ("Connection", "X-Hop"), ("X-Hop", "omit")]
    response = app_runtime.request("app", "one", publication, "python", ["python3", "server.py"], "POST", "/create?page=1", headers, b"new")
    assert response == runtime.BackendResponse(201, (("Content-Type", "text/plain"),), b"ok")
    args = next(args for args, _ in docker.calls if args[:2] == ("run", "--detach"))
    assert "--network=none" in args and "--read-only" in args and "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges=true" in args and "--pull=never" in args
    assert "--pids-limit=64" in args and "--memory=256m" in args and "--cpus=1" in args
    assert "65532:65532" in args and f"type=bind,source={publication},target=/app,readonly" in args
    assert args[-3:] == ("python3", IMAGE_ID, "server.py")
    assert not any(flag in args for flag in ("-p", "--publish", "--privileged"))
    exec_args, payload = next((args, payload) for args, payload in docker.calls if args[0] == "exec")
    assert exec_args[:6] == ("exec", "--interactive", CONTAINER_ID, "python3", "-I", "-c")
    assert json.loads(payload) == {"method": "POST", "target": "/create?page=1", "headers": [["Accept", "text/plain"]], "body": "bmV3"}
    app_runtime.request("app", "one", publication, "python", ("python3", "server.py"), "GET", "/", {}, b"")
    assert sum(call[:2] == ("run", "--detach") for call, _ in docker.calls) == 1


def test_retiring_one_generation_cannot_launch_it_and_keeps_app_data(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    app_runtime.retire("app", "never-started")
    calls_at_retirement = docker.calls.copy()
    with pytest.raises(runtime.BackendRuntimeError, match="retirada"):
        app_runtime.request("app", "never-started", publication, "python", ["python3"], "GET", "/", [], b"")
    assert docker.calls == calls_at_retirement
    app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    volume = docker.volume
    app_runtime.retire("app", "one")
    with pytest.raises(runtime.BackendRuntimeError, match="retirada"):
        app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    app_runtime.request("app", "two", publication, "python", ["python3"], "GET", "/", [], b"")
    app_runtime.close()
    assert docker.container is None
    assert docker.volume is volume
    assert all("--volumes" not in args and "-v" not in args for args, _ in docker.calls if args[0] == "rm")


def test_retirement_recovers_owned_container_after_service_restart(isolated_backend, monkeypatch):
    app_runtime, publication, docker = isolated_backend
    app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    restarted = runtime.BackendRuntime(app_runtime.root, app_runtime.data_dir)
    monkeypatch.setattr(restarted, "_docker", docker)
    restarted.retire("app", "one")
    assert docker.container is None
    assert docker.volume is not None
    assert docker.calls[-1][0] == ("rm", "--force", CONTAINER_ID)


def test_backend_denies_unapproved_image_and_unsafe_targets_before_docker(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    with pytest.raises(runtime.BackendRuntimeError, match="aprovação"):
        app_runtime.request("app", "release", publication, "unknown", ["python3"], "GET", "/", [], b"")
    with pytest.raises(runtime.BackendRuntimeError, match="Requisição HTTP"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "//host/", [], b"")
    with pytest.raises(runtime.BackendRuntimeError, match="Requisição HTTP"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "CONNECT", "/", [], b"")
    with pytest.raises(runtime.BackendRuntimeError, match="Cabeçalhos"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [("X-Test", "one\r\ntwo")], b"")
    with pytest.raises(runtime.BackendRuntimeError, match="aprovação da imagem mudou"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [], b"", expected_image="sha256:" + "c" * 64)
    assert docker.calls == []


def test_backend_rejects_extra_image_volumes_and_other_owners(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    docker.extra_volumes = {"/other": {}}
    with pytest.raises(runtime.BackendRuntimeError, match="volumes incompatíveis"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [], b"")
    assert not any(args[0] == "run" for args, _ in docker.calls)
    docker.container = {"id": CONTAINER_ID, "labels": {runtime.APP_LABEL: "outra instância"}}
    with pytest.raises(runtime.BackendRuntimeError, match="ocupado"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [], b"")
    assert not any(args[0] == "rm" for args, _ in docker.calls)


def test_backend_does_not_use_other_volume_driver_or_options(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    _, volume_name, _ = app_runtime._names("app", "release")
    owner = volume_name.removeprefix("onmyoji-miniapp-data-")
    docker.volume = {"driver": "local", "labels": {runtime.APP_LABEL: owner}, "options": {"device": "/srv/shared"}}
    with pytest.raises(runtime.BackendRuntimeError, match="recurso incompatível"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [], b"")
    assert not any(args[0] == "run" for args, _ in docker.calls)


def test_backend_requires_engine_with_resource_limits(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    docker.engine = b"linux true true true false []\n"
    with pytest.raises(runtime.BackendRuntimeError, match="limites"):
        app_runtime.request("app", "release", publication, "python", ["python3"], "GET", "/", [], b"")
    assert [args[0] for args, _ in docker.calls] == ["info"]


def test_canonical_backend_imports_owned_legacy_data_and_mounts_local_storage(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    data, scratch = canonical_paths(app_runtime)
    app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    volume = docker.volume
    app_runtime.request(
        "app", "one", publication, "python", ["python3"], "GET", "/", [], b"",
        data_path=data, tmp_path=scratch, expected_image=IMAGE_ID,
    )
    assert (data / "saved.txt").read_bytes() == b"legacy-data"
    assert tuple(data.iterdir()) == (data / "saved.txt",)
    assert docker.volume is volume
    detach = [args for args, _ in docker.calls if args[:2] == ("run", "--detach")][-1]
    assert f"type=bind,source={data},target=/data" in detach
    assert f"type=bind,source={scratch},target=/tmp" in detach
    assert f"type=bind,source={publication},target=/app,readonly" in detach
    assert not any(value.startswith("volume,source=") for value in detach)
    stops = [index for index, (args, _) in enumerate(docker.calls) if args[0] == "stop"]
    copy = next(index for index, (args, _) in enumerate(docker.calls) if runtime.MIGRATE_DATA in args)
    assert stops and max(stops) < copy
    assert any("target=/legacy,readonly,volume-nocopy" in arg for arg in docker.calls[copy][0])
    docker.calls.clear()
    app_runtime.prepare_data("app", "one", data, "python", expected_image=IMAGE_ID)
    assert docker.calls == []


def test_data_access_pauses_and_then_reopens_same_backend_without_legacy_probe(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    data, scratch = canonical_paths(app_runtime)
    mount = dict(data_path=data, tmp_path=scratch, migrate_legacy=False)
    call = ("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    app_runtime.request(*call, **mount)
    docker.calls.clear()
    with app_runtime.data_access("app", "one", data, "python", migrate_legacy=False):
        assert docker.container is None
        (data / "db").write_bytes(b"new")
        with pytest.raises(runtime.BackendRuntimeError, match="manutenção"):
            app_runtime.request(*call, **mount)
    assert sum(args[0] == "stop" for args, _ in docker.calls) == 1
    assert not any(args[0] == "volume" for args, _ in docker.calls)
    app_runtime.request(*call, **mount)
    assert docker.container["running"] is True
    assert (data / "db").read_bytes() == b"new"


def test_legacy_data_import_preserves_conflicting_destination_and_rejects_foreign_writer(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    data, _ = canonical_paths(app_runtime)
    app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    local = data / "local.txt"
    local.write_bytes(b"local")
    with pytest.raises(runtime.BackendRuntimeError, match="já contém arquivos"):
        app_runtime.prepare_data("app", "one", data, "python")
    assert local.read_bytes() == b"local"
    assert docker.container["running"] is True
    local.unlink()
    docker.container["name"] = "/foreign"
    docker.calls.clear()
    with pytest.raises(runtime.BackendRuntimeError, match="Outro contêiner"):
        app_runtime.prepare_data("app", "one", data, "python")
    assert not any(args[0] in {"rm", "stop"} for args, _ in docker.calls)
    assert list(data.iterdir()) == []


def test_legacy_data_import_recovers_after_install_before_marker_commit(isolated_backend, monkeypatch):
    app_runtime, publication, docker = isolated_backend
    data, _ = canonical_paths(app_runtime)
    app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"")
    save = app_runtime._save_migration

    def interrupt(marker, stage, *, complete):
        if complete:
            raise OSError("simulação")
        save(marker, stage, complete=complete)

    with monkeypatch.context() as context:
        context.setattr(app_runtime, "_save_migration", interrupt)
        with pytest.raises(runtime.BackendRuntimeError, match="preparar os dados"):
            app_runtime.prepare_data("app", "one", data, "python")
    assert (data / "saved.txt").read_bytes() == b"legacy-data"
    assert (data / runtime.VOLUME_RECEIPT).is_file()
    docker.calls.clear()
    app_runtime.prepare_data("app", "one", data, "python")
    assert docker.calls == []
    assert tuple(data.iterdir()) == (data / "saved.txt",)


def test_runtime_rejects_mounts_outside_application_storage(isolated_backend):
    app_runtime, publication, docker = isolated_backend
    data, scratch = canonical_paths(app_runtime)
    with pytest.raises(runtime.BackendRuntimeError, match="mesma Mini App"):
        app_runtime.request("app", "one", publication, "python", ["python3"], "GET", "/", [], b"", data_path=data, tmp_path=publication)
    with pytest.raises(runtime.BackendRuntimeError, match="pertencer à Mini App"):
        app_runtime.prepare_data("app", "one", publication, "python")
    assert scratch.is_dir()
    assert docker.calls == []


def test_backend_bounds_untrusted_transport_output(isolated_backend, monkeypatch):
    app_runtime, _, _ = isolated_backend
    monkeypatch.setattr(app_runtime, "_docker", runtime.BackendRuntime._docker.__get__(app_runtime))
    monkeypatch.setattr(runtime, "MAX_WIRE_BYTES", 1024)
    monkeypatch.setattr(app_runtime, "_process_command", lambda args: [sys.executable, "-B", "-c", "print('x' * 262144)"])
    with pytest.raises(runtime.BackendRuntimeError, match="saída do backend excede"):
        app_runtime._docker("exec", payload=b"payload")


def test_embedded_bridge_exchanges_http_over_container_loopback(monkeypatch):
    class Backend(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.path == "/action?format=raw"
            assert self.headers["Content-Type"] == "application/octet-stream"
            value = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(value[::-1])

    with ThreadingHTTPServer(("127.0.0.1", 0), Backend) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            request = {"method": "POST", "target": "/action?format=raw", "headers": [["Content-Type", "application/octet-stream"]], "body": "YWJj"}
            stdin = io.TextIOWrapper(io.BytesIO(json.dumps(request).encode("utf-8")))
            stdout = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
            monkeypatch.setattr(sys, "stdin", stdin)
            monkeypatch.setattr(sys, "stdout", stdout)
            monkeypatch.setattr(signal, "alarm", lambda _seconds: None, raising=False)
            source = runtime.HTTP_BRIDGE.replace('"127.0.0.1", 8080,', f'"127.0.0.1", {server.server_port},')
            exec(compile(source, "<miniapp-bridge>", "exec"), {})
            result = json.loads(stdout.buffer.getvalue())
            assert result["status"] == 201
            assert base64.b64decode(result["body"]) == b"cba"
        finally:
            server.shutdown()
            worker.join()
