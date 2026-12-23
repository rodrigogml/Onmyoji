"""Verifica a identidade em execução exibida na Visão geral."""

from pathlib import Path
import json
import shutil
import sys
import threading

import pytest

from onmyoji_daemon import management
from onmyoji_daemon.rpc import RpcServer
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from webui.daemon_status import read_runtime


ROOT = Path(__file__).resolve().parents[1]
RUNNING_VERSION = "2026.10.01.3"


@pytest.fixture
def daemon_rpc(tmp_path):
    identity = {
        "pid": 1234, "root": str(tmp_path.resolve()), "instance": "overview-test-daemon",
        "setup_version": RUNNING_VERSION, "configuration_revision": "overview-test-revision",
    }
    calls = []

    def handle(method, params):
        calls.append(method)
        assert params == {}
        if method == "list-services":
            return [{"name": "gateway", "state": "running"}, {"name": "telegram", "state": "running"}]
        assert method == "ping"
        return {"service": "onmyoji-daemon", "state": "running", **identity}

    token = "x" * 43
    rpc = RpcServer("127.0.0.1", 0, token, handle)
    process = management.process_path(tmp_path)
    process.parent.mkdir(parents=True)
    process.write_text(json.dumps(identity), encoding="utf-8")
    (process.parent / "endpoint.json").write_text(
        json.dumps({"host": rpc.host, "port": rpc.port, "token": token}), encoding="utf-8",
    )
    stop = threading.Event()
    server = threading.Thread(target=rpc.serve_forever, args=(stop,), daemon=True)
    server.start()
    try:
        yield identity, calls
    finally:
        stop.set()
        rpc.close()
        server.join(timeout=2)


@pytest.mark.parametrize(("service_pid", "mode"), [(1234, "service"), (0, "process"), (1235, "process"), (None, None)])
def test_daemon_mode_uses_the_service_pid_and_the_live_version(tmp_path, monkeypatch, daemon_rpc, service_pid, mode):
    registration = management.service_path(tmp_path)
    registration.parent.mkdir(parents=True)
    registration.write_text('{"name":"Daemon de teste"}', encoding="utf-8")
    monkeypatch.setattr(management, "_service_main_pid", lambda root: service_pid)

    assert read_runtime(tmp_path) == {"running": True, "mode": mode, "version": RUNNING_VERSION}
    assert daemon_rpc[1] == ["ping"]


@pytest.mark.skipif(sys.platform != "win32", reason="A consulta nativa exige Windows.")
def test_windows_service_mode_uses_scm_under_the_utf8_web_launcher(tmp_path, monkeypatch, daemon_rpc):
    from onmyoji_daemon import windows_update_service

    registration = management.service_path(tmp_path)
    registration.parent.mkdir(parents=True)
    registration.write_text('{"name":"Daemon de teste"}', encoding="utf-8")

    def query_status(name):
        assert name == "Daemon de teste"
        return windows_update_service._ServiceStatus(windows_update_service.SERVICE_RUNNING, 1234)

    monkeypatch.setattr(windows_update_service, "_query_status", query_status)
    assert read_runtime(tmp_path) == {"running": True, "mode": "service", "version": RUNNING_VERSION}


def test_daemon_status_rejects_an_rpc_identity_that_differs_from_the_local_record(tmp_path, daemon_rpc):
    identity, calls = daemon_rpc
    identity["setup_version"] = "2026.10.01.4"

    assert read_runtime(tmp_path) == {"running": False, "mode": None, "version": None}
    assert calls == ["ping"]


@pytest.mark.parametrize("invalid_fields", [{"host": "192.0.2.5"}, {"port": 65536}, {"token": "invalid"}])
def test_daemon_status_skips_an_invalid_runtime_endpoint(tmp_path, monkeypatch, daemon_rpc, invalid_fields):
    endpoint = management.process_path(tmp_path).with_name("endpoint.json")
    fields = json.loads(endpoint.read_text(encoding="utf-8"))
    endpoint.write_text(json.dumps(fields | invalid_fields), encoding="utf-8")

    def unexpected_call(*args, **kwargs):
        pytest.fail("O RPC recebeu um endpoint inválido")

    monkeypatch.setattr(management, "call", unexpected_call)
    assert read_runtime(tmp_path) == {"running": False, "mode": None, "version": None}


def test_overview_renders_live_daemon_and_leaves_service_details_in_daemon_section(tmp_path, monkeypatch, daemon_rpc):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    manifest = management.manifest_path(tmp_path)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("", encoding="utf-8")
    operator, _ = new_browser()

    with panel(php, tmp_path, monkeypatch) as (url, server):
        sign_in(operator, url, server=server)
        with operator.open(url + "/?section=visao-geral", timeout=5) as response:
            overview = response.read().decode("utf-8")
        assert f"Processo · {RUNNING_VERSION}" in overview
        assert "Instância instalada" not in overview
        assert "Skills registradas" not in overview
        assert "Estado atual" not in overview
        assert "Em execução" not in overview

        with operator.open(url + "/?section=daemon", timeout=5) as response:
            daemon = response.read().decode("utf-8")
        assert "Estado atual" in daemon
        assert '<th scope="row">Gateway HTTP</th>' in daemon
        assert '<th scope="row">Gateway de Conversas</th>' in daemon
        assert "Em execução" in daemon

        management.process_path(tmp_path).unlink()
        with operator.open(url + "/?section=visao-geral", timeout=5) as response:
            offline = response.read().decode("utf-8")
        assert "Sem resposta" in offline
        assert RUNNING_VERSION not in offline
