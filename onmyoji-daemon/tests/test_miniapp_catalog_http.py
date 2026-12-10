"""Exercita a publicação gerenciada pelo HTTPS real de Mini Apps."""
from __future__ import annotations

import http.client
import json
import sqlite3
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon.miniapps import MiniAppsGateway
from onmyoji_daemon.miniapp_catalog.data import DataTransferError
from onmyoji_daemon.miniapp_catalog.http_policy import DEDICATED_APP_MOUNT
from onmyoji_daemon.miniapp_catalog.store import CatalogError
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog


def catalog(gateway, action, **params):
    return gateway.rpc("mini-apps.catalog." + action, params)


@pytest.fixture()
def gateway(tmp_path):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    configs = root / "configs"
    configs.mkdir(parents=True)
    (configs / "onmyoji-system.toml").write_text(
        "[codex]\nproject_directory = " + json.dumps(str(workspace)) + "\n", encoding="utf-8",
    )
    value = MiniAppsGateway(root, configs / "daemon/services/mini-apps", "rpc-token", 0)
    value.start_http()
    try:
        yield value, workspace
    finally:
        value.stop_http()
        value.db.close()


def request(gateway, method, path, *, headers=None, body=None):
    context = ssl.create_default_context(cafile=gateway.tls_dir / "ca.pem")
    connection = http.client.HTTPSConnection("127.0.0.1", gateway.http_port, context=context, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def test_private_release_and_external_visibility_are_independent(gateway):
    """A pasta ativa mantém o conteúdo publicado até uma nova publicação pelo MCP."""
    service, workspace = gateway
    source = workspace / "report"
    output = source / "public"
    output.mkdir(parents=True)
    (output / "index.html").write_text("<h1>Versão inicial</h1>", encoding="utf-8")
    (output / "script.js").write_text("void 0;", encoding="utf-8")
    catalog(service, "create", slug="relatorio", title="Relatório", root_path=str(source), confirm=True)
    published = catalog(service, "publish", slug="relatorio", confirm=True)
    assert published["private_path"] == "/apps/relatorio"
    assert published["external_url"] is None
    assert "root_path" not in catalog(service, "list")["apps"][0]
    assert service.diagnose()["catalog"] == {"total": 1, "published": 1, "drafts": 0}

    ticket = catalog(service, "open", slug="relatorio")["path"]
    status, headers, html = request(service, "GET", ticket)
    assert status == 200
    assert "sandbox allow-scripts allow-forms" in headers["Content-Security-Policy"]
    assert "allow-same-origin" not in headers["Content-Security-Policy"]
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "Versão inicial" in html.decode()
    assert request(service, "GET", ticket.replace("/_/", "/_/" + "0"))[0] == 404
    status, headers, _ = request(service, "GET", ticket + "script.js", headers={"Origin": "null"})
    assert status == 200
    assert headers["Content-Type"] == "text/javascript"
    assert headers["Access-Control-Allow-Origin"] == "null"

    host = {"Host": "apps.example.test"}
    public_path = "/a/catalog/relatorio/"
    service.rpc("mini-apps.publication.update", {
        "public_origin": "https://apps.example.test", "public_ready": True,
        "listeners": [{"path_prefix": "a", "enabled": True, "ready": True}],
    })
    assert request(service, "GET", public_path, headers=host)[0] == 404
    live = catalog(service, "set-external", slug="relatorio", enabled=True, confirm=True)
    assert live["external_available"]
    assert urlsplit(live["external_url"]).path == public_path
    assert request(service, "GET", public_path, headers={"Host": "other.example.test"})[0] == 404
    assert request(service, "GET", public_path, headers=host)[0] == 200
    catalog(service, "set-external", slug="relatorio", enabled=False, confirm=True)
    assert request(service, "GET", public_path, headers=host)[0] == 404
    assert request(service, "GET", ticket)[0] == 200

    (output / "index.html").write_text("<h1>Segunda versão</h1>", encoding="utf-8")
    assert "Versão inicial" in request(service, "GET", ticket)[2].decode()
    second = catalog(service, "publish", slug="relatorio", confirm=True, root_path=str(source), expected_revision=published["revision"])
    assert request(service, "GET", ticket)[0] == 404
    current = catalog(service, "open", slug="relatorio")["path"]
    assert "Segunda versão" in request(service, "GET", current)[2].decode()
    (output / "index.html").write_text("<h1>Versão inicial</h1>", encoding="utf-8")
    catalog(service, "publish", slug="relatorio", confirm=True, root_path=str(source), expected_revision=second["revision"])
    assert request(service, "GET", ticket)[0] == 404
    assert request(service, "GET", current)[0] == 404
    restored = catalog(service, "open", slug="relatorio")["path"]
    assert "Versão inicial" in request(service, "GET", restored)[2].decode()


def test_backend_publication_refuses_configured_image_when_docker_is_unavailable(gateway):
    service, workspace = gateway
    source = workspace / "backend"
    source.mkdir()
    (source / "server.py").write_text("# Código do backend\n", encoding="utf-8")
    config = service.state_dir / "backend-images.toml"
    docker = json.dumps(str(service.root / "docker-inexistente.exe"))
    digest = "sha256:" + "a" * 64
    config.write_text(f'docker_executable = {docker}\n[images]\npython = "{digest}"\n', encoding="utf-8")

    preflight = catalog(service, "check-backend", image="python")
    assert preflight["approved_images"] == ["python"]
    assert not preflight["docker_ready"] and not preflight["image_ready"]
    catalog(service, "create", slug="backend", title="Backend", kind="backend", image="python",
            command=["python3", "server.py"], root_path=str(source), confirm=True)
    with pytest.raises(CatalogError, match="Instale o cliente Docker") as error:
        catalog(service, "publish", slug="backend", confirm=True)
    assert error.value.code == "backend_unavailable"
    assert catalog(service, "inspect", slug="backend")["state"] == "draft"


def test_backend_requests_are_scoped_and_do_not_inherit_webui_credentials(gateway, monkeypatch):
    """Formulários e APIs recebem só o caminho do app e cabeçalhos aprovados."""
    service, workspace = gateway
    source = workspace / "form"
    source.mkdir()
    (source / "server.py").write_text("# Backend da fixture.\n", encoding="utf-8")
    image_id = "sha256:" + "a" * 64
    monkeypatch.setattr(service.catalog.store, "authorize_image", lambda alias: image_id)
    catalog(service, "create", slug="form", title="Form", kind="backend", image="python",
            command=["python3", "server.py"], root_path=str(source), confirm=True)
    published = catalog(service, "publish", slug="form", confirm=True)
    assert published["backend_status"] == {"state": "awaiting_request"}
    ticket = catalog(service, "open", slug="form")["path"]
    captured = []

    def backend(app_id, revision, directory, image, command, method, target, headers, body,
                *, expected_image, data_path, tmp_path, migrate_legacy):
        captured.append((directory, image, method, target, headers, body, expected_image, data_path, tmp_path, migrate_legacy))
        return SimpleNamespace(status=303, body=b"", headers=[
            ("Location", "/saved?success=yes"), ("Set-Cookie", "backend=private; Path=/"),
            ("Set-Cookie", "leak=no; Domain=example.test; Path=/"),
            ("Access-Control-Allow-Credentials", "true"),
        ])

    monkeypatch.setattr(service.catalog.runtime, "request", backend)
    preflight, preflight_headers, _ = request(service, "OPTIONS", ticket + "entries", headers={"Origin": "null"})
    assert preflight == 204
    assert preflight_headers["Access-Control-Allow-Origin"] == "null"
    assert "POST" in preflight_headers["Access-Control-Allow-Methods"]
    assert not captured

    status, headers, _ = request(service, "POST", ticket + "entries?sort=name", body=b'{"item":1}', headers={
        "Cookie": "webui=private", "Authorization": "Bearer admin-secret",
        "X-Onmyoji-Token": "private", "Origin": "null", "Content-Type": "application/json",
    })
    assert status == 303
    assert catalog(service, "inspect", slug="form")["backend_status"] == {"state": "responding", "http_status": 303}
    assert headers["Location"] == ticket + "saved?success=yes"
    assert "Set-Cookie" not in headers
    assert "Access-Control-Allow-Credentials" not in headers
    directory, image, method, target, forwarded, body, expected_image, data_path, tmp_path, migrate_legacy = captured.pop()
    assert (image, method, target, body) == ("python", "POST", "/entries?sort=name", b'{"item":1}')
    assert (directory / "server.py").is_file()
    assert expected_image == image_id
    assert directory.parent == data_path.parent == tmp_path.parent
    assert (directory.name, data_path.name, tmp_path.name) == ("app", "data", "tmp")
    assert migrate_legacy is False
    assert {key.lower() for key in forwarded} == {"content-type", "x-forwarded-prefix"}

    host = "form.example.test"
    PublicHostCatalog(service.root).save("form", 0, origin="https://" + host, mini_app="form")
    assert catalog(service, "list")["apps"][0]["dedicated_urls"] == ["https://" + host]
    direct = DEDICATED_APP_MOUNT + "/entries?sort=name"
    assert request(service, "GET", direct, headers={"Host": "other.example.test"})[0] == 404
    status, headers, _ = request(service, "POST", direct, headers={
        "Host": host, "Cookie": "backend=private", "Authorization": "Bearer app-token",
        "X-Onmyoji-Token": "private", "X-Forwarded-Host": "untrusted.example.test",
    })
    assert status == 303 and headers["Location"] == "/saved?success=yes"
    assert headers.get_all("Set-Cookie") == ["backend=private; Path=/"]
    forwarded = captured.pop()[4]
    assert forwarded["Cookie"] == "backend=private" and forwarded["Authorization"] == "Bearer app-token"
    assert forwarded["X-Forwarded-Host"] == host and "X-Onmyoji-Token" not in forwarded


def test_code_publication_and_sqlite_restore_have_separate_contracts(gateway, monkeypatch):
    """Publica só o código e rejeita restauração após uma gravação concorrente."""
    service, workspace = gateway
    source = workspace / "form"
    source.mkdir()
    (source / "server.py").write_text("# Código inicial\n", encoding="utf-8")
    image_id = "sha256:" + "a" * 64
    monkeypatch.setattr(service.catalog.store, "authorize_image", lambda alias: image_id)
    monkeypatch.setattr(service.catalog.runtime, "pause", lambda *args: None)
    monkeypatch.setattr(service.catalog.runtime, "data_access", lambda *args, **kwargs: nullcontext())
    catalog(service, "create", slug="form", title="Form", kind="backend", image="python",
            command=["python3", "server.py"], root_path=str(source), confirm=True)
    catalog(service, "publish", slug="form", confirm=True)
    data_path = service.root / "shikigami-miniapps/form/data"
    db_path = data_path / "app.sqlite3"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("CREATE TABLE messages (text TEXT)")
        connection.execute("INSERT INTO messages VALUES ('first')")

    target = workspace / "edit"
    sources = catalog(service, "copy-source", slug="form", target_path=str(target), confirm=True)
    assert not (target / "data").exists()
    copy = catalog(service, "copy-data", slug="form", target_path=str(target / "data"), confirm=True)
    with closing(sqlite3.connect(target / "data/app.sqlite3")) as connection, connection:
        connection.execute("INSERT INTO messages VALUES ('edited')")
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("INSERT INTO messages VALUES ('live')")

    (target / "app/server.py").write_text("# Código editado\n", encoding="utf-8")
    catalog(service, "publish", slug="form", root_path=str(target), expected_revision=sources["revision"], confirm=True)
    assert (data_path.parent / "app/server.py").read_text(encoding="utf-8") == "# Código editado\n"
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT text FROM messages").fetchall() == [("first",), ("live",)]
    with pytest.raises(DataTransferError) as error:
        catalog(service, "restore-data", slug="form", source_path=str(target / "data"),
                expected_revision=copy["data_revision"], confirm=True)
    assert error.value.code == "data_changed"

    current = workspace / "current-data"
    copy = catalog(service, "copy-data", slug="form", target_path=str(current), confirm=True)
    with closing(sqlite3.connect(current / "app.sqlite3")) as connection, connection:
        connection.execute("INSERT INTO messages VALUES ('approved')")
    restored = catalog(service, "restore-data", slug="form", source_path=str(current),
                       expected_revision=copy["data_revision"], confirm=True)
    assert restored["backup_id"]
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT text FROM messages").fetchall() == [("first",), ("live",), ("approved",)]


def test_copy_data_waits_for_an_admitted_backend_request(gateway, monkeypatch):
    """A pausa para copiar dados só começa após terminar a gravação em trânsito."""
    service, workspace = gateway
    source = workspace / "backend"
    source.mkdir()
    (source / "server.py").write_text("# Backend da fixture.\n", encoding="utf-8")
    monkeypatch.setattr(service.catalog.store, "authorize_image", lambda alias: "sha256:" + "a" * 64)
    catalog(service, "create", slug="backend", title="Backend", kind="backend", image="python",
            command=["python3", "server.py"], root_path=str(source), confirm=True)
    catalog(service, "publish", slug="backend", confirm=True)
    ticket = catalog(service, "open", slug="backend")["path"]
    admitted, finish = Event(), Event()

    def backend(*args, data_path, **kwargs):
        admitted.set()
        if not finish.wait(4):
            raise RuntimeError("A fixture não liberou a requisição do backend.")
        (data_path / "last-write").write_bytes(b"confirmed")
        return SimpleNamespace(status=200, body=b"ok", headers=[])

    def data_access(*args, **kwargs):
        assert (service.catalog.store.data_root("backend") / "last-write").is_file()
        return nullcontext()

    monkeypatch.setattr(service.catalog.runtime, "request", backend)
    monkeypatch.setattr(service.catalog.runtime, "data_access", data_access)
    target = workspace / "backup"
    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(request, service, "GET", ticket)
        assert admitted.wait(3)
        copying = pool.submit(catalog, service, "copy-data", slug="backend", target_path=str(target), confirm=True)
        try:
            deadline = monotonic() + 2
            while "backend" not in service.catalog.paused and monotonic() < deadline:
                sleep(0.01)
            assert not copying.done()
            assert request(service, "GET", ticket)[0] == 503
        finally:
            finish.set()
        assert writing.result(timeout=3)[0] == 200
        copying.result(timeout=3)
    assert (target / "last-write").read_bytes() == b"confirmed"
